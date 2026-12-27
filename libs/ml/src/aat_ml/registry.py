"""Versioned model registry and evaluation store in PostgreSQL (`ml.models`, `ml.evaluations`)."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from sqlalchemy import Engine, text


@dataclass(frozen=True)
class ModelRecord:
    model_id: str
    name: str
    version: int
    purpose: str
    model_ref: str
    trained_at: datetime
    instrument_id: str | None
    timeframe: str | None
    params: dict[str, Any]
    active: bool


def _record(row: Any) -> ModelRecord:
    return ModelRecord(
        model_id=str(row["model_id"]),
        name=str(row["name"]),
        version=int(row["version"]),
        purpose=str(row["purpose"]),
        model_ref=str(row["model_ref"]),
        trained_at=row["trained_at"].astimezone(UTC),
        instrument_id=str(row["instrument_id"]) if row["instrument_id"] is not None else None,
        timeframe=str(row["timeframe"]) if row["timeframe"] is not None else None,
        params=dict(row["params"] or {}),
        active=bool(row["active"]),
    )


def save_model(
    engine: Engine,
    *,
    name: str,
    purpose: str,
    model_ref: str,
    artifact: bytes,
    params: dict[str, Any] | None = None,
    instrument_id: str | None = None,
    timeframe: str | None = None,
    activate: bool = False,
) -> ModelRecord:
    """Store a new version of `name` (versions are global per name) and optionally activate it.

    Activation is scoped to (name, instrument, timeframe): only the previous
    active model of the same scope is deactivated.
    """
    params = dict(params or {})
    params.setdefault("_artifact_sha256", hashlib.sha256(artifact).hexdigest())
    model_id = str(uuid4())
    with engine.begin() as conn:
        # The version sequence is global per model name: ml.models is UNIQUE(name, version).
        version = (
            int(
                conn.execute(
                    text("SELECT coalesce(max(version), 0) FROM ml.models WHERE name = :n"),
                    {"n": name},
                ).scalar_one()
            )
            + 1
        )
        if activate:
            conn.execute(
                text(
                    "UPDATE ml.models SET active = FALSE "
                    "WHERE name = :n AND instrument_id IS NOT DISTINCT FROM :i "
                    "AND timeframe IS NOT DISTINCT FROM :tf"
                ),
                {"n": name, "i": instrument_id, "tf": timeframe},
            )
        conn.execute(
            text(
                "INSERT INTO ml.models "
                "(model_id, name, version, purpose, model_ref, instrument_id, timeframe, params, artifact, active) "
                "VALUES (:id, :n, :v, :p, :ref, :i, :tf, CAST(:params AS jsonb), :artifact, :active)"
            ),
            {
                "id": model_id,
                "n": name,
                "v": version,
                "p": purpose,
                "ref": model_ref,
                "i": instrument_id,
                "tf": timeframe,
                "params": json.dumps(params or {}),
                "artifact": artifact,
                "active": activate,
            },
        )
        row = (
            conn.execute(
                text(
                    "SELECT model_id, name, version, purpose, model_ref, trained_at, instrument_id, "
                    "timeframe, params, active FROM ml.models WHERE model_id = :id"
                ),
                {"id": model_id},
            )
            .mappings()
            .one()
        )
    return _record(row)


def load_active_model(
    engine: Engine,
    *,
    name: str,
    instrument_id: str | None = None,
    timeframe: str | None = None,
) -> tuple[ModelRecord, bytes] | None:
    """Active model for this scope; an instrument-specific model wins over a global (NULL) one."""
    with engine.connect() as conn:
        row = (
            conn.execute(
                text(
                    "SELECT model_id, name, version, purpose, model_ref, trained_at, instrument_id, "
                    "timeframe, params, active, artifact FROM ml.models "
                    "WHERE name = :n AND active AND timeframe IS NOT DISTINCT FROM :tf "
                    "AND (instrument_id = :i OR instrument_id IS NULL) "
                    "ORDER BY (instrument_id IS NOT NULL) DESC, version DESC LIMIT 1"
                ),
                {"n": name, "i": instrument_id, "tf": timeframe},
            )
            .mappings()
            .first()
        )
    if row is None:
        return None
    artifact = bytes(row["artifact"])
    record = _record(row)
    expected = record.params.get("_artifact_sha256")
    if expected is not None and hashlib.sha256(artifact).hexdigest() != expected:
        raise ValueError("ml artifact hash mismatch")
    return record, artifact


def save_evaluation(
    engine: Engine,
    *,
    model_id: str,
    metrics: dict[str, Any],
    report: dict[str, Any],
    n_train: int | None = None,
    n_calibration: int | None = None,
    n_test: int | None = None,
) -> str:
    evaluation_id = str(uuid4())
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO ml.evaluations "
                "(evaluation_id, model_id, n_train, n_calibration, n_test, metrics, report) "
                "VALUES (:id, :model, :tr, :cal, :te, CAST(:m AS jsonb), CAST(:r AS jsonb))"
            ),
            {
                "id": evaluation_id,
                "model": model_id,
                "tr": n_train,
                "cal": n_calibration,
                "te": n_test,
                "m": json.dumps(metrics),
                "r": json.dumps(report),
            },
        )
    return evaluation_id


def latest_evaluation(engine: Engine, *, model_id: str) -> dict[str, Any] | None:
    with engine.connect() as conn:
        row = (
            conn.execute(
                text(
                    "SELECT metrics, report, evaluated_at FROM ml.evaluations "
                    "WHERE model_id = :m ORDER BY evaluated_at DESC LIMIT 1"
                ),
                {"m": model_id},
            )
            .mappings()
            .first()
        )
    if row is None:
        return None
    return {
        "metrics": dict(row["metrics"]),
        "report": dict(row["report"]),
        "evaluated_at": row["evaluated_at"].astimezone(UTC).isoformat(),
    }


class ModelStore:
    """Thin adapter passed to agents so they can load active models without touching SQL."""

    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def get_active(
        self, name: str, instrument_id: str | None = None, timeframe: str | None = None
    ) -> tuple[ModelRecord, bytes] | None:
        return load_active_model(self._engine, name=name, instrument_id=instrument_id, timeframe=timeframe)


def passes_acceptance_gate(metrics: dict[str, Any] | None) -> bool:
    """Conservative acceptance gate for candidate models."""
    if not metrics:
        return True
    bss = metrics.get("brier_skill_score")
    if bss is not None and float(bss) <= 0.0:
        return False
    brier_cal = metrics.get("brier_calibrated")
    brier_raw = metrics.get("brier_raw")
    if brier_cal is not None and brier_raw is not None and float(brier_cal) > float(brier_raw) + 1e-9:
        return False
    acc = metrics.get("accuracy_calibrated")
    return not (acc is not None and float(acc) <= 1.0 / 3.0)


def activate_model(
    engine: Engine,
    *,
    model_id: str,
    metrics: dict[str, Any] | None = None,
    force: bool = False,
) -> ModelRecord:
    """Activate a candidate model after (optionally) checking the acceptance gate."""
    with engine.connect() as conn:
        row = (
            conn.execute(
                text(
                    "SELECT model_id, name, version, purpose, model_ref, trained_at, instrument_id, "
                    "timeframe, params, active FROM ml.models WHERE model_id = :id"
                ),
                {"id": model_id},
            )
            .mappings()
            .first()
        )
    if row is None:
        raise ValueError(f"unknown model_id: {model_id}")
    record = _record(row)
    if metrics is None:
        ev = latest_evaluation(engine, model_id=model_id)
        if ev is not None:
            metrics = ev.get("metrics")
    if not force and not passes_acceptance_gate(metrics):
        raise ValueError("model failed acceptance gate")
    with engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE ml.models SET active = FALSE "
                "WHERE name = :n AND instrument_id IS NOT DISTINCT FROM :i "
                "AND timeframe IS NOT DISTINCT FROM :tf"
            ),
            {"n": record.name, "i": record.instrument_id, "tf": record.timeframe},
        )
        conn.execute(
            text("UPDATE ml.models SET active = TRUE WHERE model_id = :id"),
            {"id": model_id},
        )
        row = (
            conn.execute(
                text(
                    "SELECT model_id, name, version, purpose, model_ref, trained_at, instrument_id, "
                    "timeframe, params, active FROM ml.models WHERE model_id = :id"
                ),
                {"id": model_id},
            )
            .mappings()
            .one()
        )
    return _record(row)
