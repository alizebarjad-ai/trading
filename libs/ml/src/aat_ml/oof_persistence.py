"""Immutable persistence and verification for fold-scoped OOF predictions."""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import Engine, text

from aat_ml.registry import load_oof_fold_model

_DIRECTION_CLASSES = ("down", "flat", "up")
_REGIME_CLASSES = ("bull", "bear", "sideways", "high_volatility", "low_volatility")


class OOFPersistenceError(ValueError):
    """Raised when an OOF prediction cannot be tied to its source row and artifact."""


@dataclass(frozen=True)
class PersistedOOFPrediction:
    prediction_id: str
    row_id: str
    model_id: str
    model_name: str
    fold_id: str
    source_run_id: str
    model_ref: str
    model_artifact_sha256: str
    source_data_version: str
    trained_until: datetime
    prediction_as_of: datetime
    prediction_generated_at: datetime
    predictions: dict[str, float]
    prediction_sha256: str


def _canonical_json(value: dict[str, float]) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _validated_probabilities(model_name: str, predictions: dict[str, Any]) -> dict[str, float]:
    expected = _DIRECTION_CLASSES if model_name == "direction" else _REGIME_CLASSES
    if set(predictions) != set(expected):
        raise OOFPersistenceError(f"{model_name} predictions must contain exactly: " + ", ".join(expected))
    values: dict[str, float] = {}
    for name in expected:
        value = predictions[name]
        if isinstance(value, bool) or not isinstance(value, int | float):
            raise OOFPersistenceError(f"{model_name}.{name} must be numeric")
        numeric = float(value)
        if not math.isfinite(numeric) or not 0.0 <= numeric <= 1.0:
            raise OOFPersistenceError(f"{model_name}.{name} must be finite and in [0, 1]")
        values[name] = numeric
    if not math.isclose(sum(values.values()), 1.0, rel_tol=0.0, abs_tol=1e-5):
        raise OOFPersistenceError(f"{model_name} probabilities must sum to 1")
    return values


def save_oof_prediction(
    engine: Engine,
    *,
    row_id: str,
    model_id: str,
    model_name: str,
    predictions: dict[str, Any],
    prediction_generated_at: datetime | None = None,
) -> PersistedOOFPrediction:
    """Persist one prediction after resolving its exact fold artifact and decision row.

    The decision timestamp is read from the immutable MetaTrainingRow. The physical
    generation timestamp may be later for retrospective walk-forward generation.
    """
    if model_name not in ("direction", "regime"):
        raise OOFPersistenceError("only direction and regime fold predictions are supported")
    generated_at = prediction_generated_at or datetime.now(UTC)
    if generated_at.tzinfo is None or generated_at.utcoffset() is None:
        raise OOFPersistenceError("prediction_generated_at must be timezone-aware")

    record, artifact, metadata = load_oof_fold_model(engine, model_id=model_id)
    if record.name != f"{model_name}__oof_fold":
        raise OOFPersistenceError("model_id does not identify the requested OOF model")
    if record.training_label_end is None:
        raise OOFPersistenceError("OOF model registry record has no training label boundary")
    data_version = record.params.get("data_version")
    artifact_hash = record.params.get("_artifact_sha256")
    if not isinstance(data_version, str) or not data_version:
        raise OOFPersistenceError("OOF model has no source data version")
    actual_hash = hashlib.sha256(artifact).hexdigest()
    if not isinstance(artifact_hash, str) or artifact_hash != actual_hash:
        raise OOFPersistenceError("OOF model artifact hash is invalid")
    trained_until = record.training_label_end
    fold_id = metadata["fold_id"]
    source_run_id = metadata["source_run_id"]
    values = _validated_probabilities(model_name, predictions)
    payload = _canonical_json(values)
    prediction_hash = hashlib.sha256(payload.encode("utf-8")).hexdigest()

    with engine.begin() as conn:
        target = (
            conn.execute(
                text(
                    "SELECT row_id, instrument_id, timeframe, as_of "
                    "FROM ml.meta_training_rows WHERE row_id = :row_id"
                ),
                {"row_id": row_id},
            )
            .mappings()
            .first()
        )
        if target is None:
            raise OOFPersistenceError(f"unknown meta training row: {row_id}")
        prediction_as_of = target["as_of"]
        if prediction_as_of.tzinfo is None or prediction_as_of.utcoffset() is None:
            raise OOFPersistenceError("meta training row as_of must be timezone-aware")
        if trained_until >= prediction_as_of:
            raise OOFPersistenceError("OOF model training labels overlap the prediction decision time")
        if generated_at < prediction_as_of:
            raise OOFPersistenceError("prediction generation time precedes its decision timestamp")
        if record.instrument_id != str(target["instrument_id"]) or record.timeframe != target["timeframe"]:
            raise OOFPersistenceError("OOF model instrument/timeframe does not match the meta row")

        inserted = conn.execute(
            text(
                """
                INSERT INTO ml.oof_predictions (
                  row_id, model_id, model_name, fold_id, source_run_id, model_ref,
                  model_artifact_sha256, source_data_version, trained_until,
                  prediction_as_of, prediction_generated_at, predictions, prediction_sha256
                ) VALUES (
                  :row_id, :model_id, :model_name, :fold_id, :source_run_id, :model_ref,
                  :artifact_hash, :data_version, :trained_until,
                  :prediction_as_of, :generated_at, CAST(:predictions AS jsonb), :prediction_hash
                )
                ON CONFLICT (row_id, model_name) DO NOTHING
                RETURNING prediction_id
                """
            ),
            {
                "row_id": row_id,
                "model_id": str(model_id),
                "model_name": model_name,
                "fold_id": fold_id,
                "source_run_id": str(source_run_id),
                "model_ref": record.model_ref,
                "artifact_hash": actual_hash,
                "data_version": data_version,
                "trained_until": trained_until,
                "prediction_as_of": prediction_as_of,
                "generated_at": generated_at,
                "predictions": payload,
                "prediction_hash": prediction_hash,
            },
        ).scalar_one_or_none()
        if inserted is None:
            existing = (
                conn.execute(
                    text(
                        "SELECT prediction_id, prediction_sha256, model_id, fold_id, source_run_id, "
                        "model_ref, model_artifact_sha256, source_data_version, trained_until, "
                        "prediction_as_of, prediction_generated_at FROM ml.oof_predictions "
                        "WHERE row_id = :row_id AND model_name = :model_name"
                    ),
                    {"row_id": row_id, "model_name": model_name},
                )
                .mappings()
                .one()
            )
            expected_existing = {
                "prediction_sha256": prediction_hash,
                "model_id": str(model_id),
                "fold_id": fold_id,
                "source_run_id": str(source_run_id),
                "model_ref": record.model_ref,
                "model_artifact_sha256": actual_hash,
                "source_data_version": data_version,
                "trained_until": trained_until,
                "prediction_as_of": prediction_as_of,
            }
            mismatches = {
                key: {"stored": str(existing[key]), "requested": str(value)}
                for key, value in expected_existing.items()
                if str(existing[key]) != str(value)
            }
            if mismatches:
                raise OOFPersistenceError(
                    "immutable OOF prediction already exists with different content or lineage: "
                    + json.dumps(mismatches, sort_keys=True)
                )
            prediction_id = str(existing["prediction_id"])
            generated_at = existing["prediction_generated_at"]
        else:
            prediction_id = str(inserted)

    return PersistedOOFPrediction(
        prediction_id=prediction_id,
        row_id=row_id,
        model_id=model_id,
        model_name=model_name,
        fold_id=fold_id,
        source_run_id=source_run_id,
        model_ref=record.model_ref,
        model_artifact_sha256=actual_hash,
        source_data_version=data_version,
        trained_until=trained_until,
        prediction_as_of=prediction_as_of,
        prediction_generated_at=generated_at,
        predictions=values,
        prediction_sha256=prediction_hash,
    )


def load_oof_predictions(engine: Engine, *, row_id: str) -> list[PersistedOOFPrediction]:
    """Load OOF predictions and re-verify registry artifacts, lineage and payload hashes."""
    with engine.connect() as conn:
        rows = (
            conn.execute(
                text(
                    """
                    SELECT p.*, r.as_of AS row_as_of, r.instrument_id AS row_instrument_id,
                           r.timeframe AS row_timeframe
                    FROM ml.oof_predictions AS p
                    JOIN ml.meta_training_rows AS r ON r.row_id = p.row_id
                    WHERE p.row_id = :row_id
                    ORDER BY p.model_name
                    """
                ),
                {"row_id": row_id},
            )
            .mappings()
            .all()
        )
    results: list[PersistedOOFPrediction] = []
    for row in rows:
        record, artifact, metadata = load_oof_fold_model(engine, model_id=str(row["model_id"]))
        actual_hash = hashlib.sha256(artifact).hexdigest()
        predictions_raw = row["predictions"]
        if not isinstance(predictions_raw, dict):
            raise OOFPersistenceError("persisted OOF prediction payload is not an object")
        predictions = _validated_probabilities(str(row["model_name"]), predictions_raw)
        digest = hashlib.sha256(_canonical_json(predictions).encode("utf-8")).hexdigest()
        if digest != row["prediction_sha256"]:
            raise OOFPersistenceError("persisted OOF prediction payload hash mismatch")
        if (
            actual_hash != row["model_artifact_sha256"]
            or record.model_ref != row["model_ref"]
            or record.params.get("data_version") != row["source_data_version"]
            or metadata["fold_id"] != row["fold_id"]
            or metadata["source_run_id"] != str(row["source_run_id"])
            or record.training_label_end != row["trained_until"]
            or row["prediction_as_of"] != row["row_as_of"]
            or row["prediction_generated_at"] < row["prediction_as_of"]
            or record.instrument_id != str(row["row_instrument_id"])
            or record.timeframe != row["row_timeframe"]
        ):
            raise OOFPersistenceError("persisted OOF prediction lineage does not match its model or meta row")
        results.append(
            PersistedOOFPrediction(
                prediction_id=str(row["prediction_id"]),
                row_id=str(row["row_id"]),
                model_id=str(row["model_id"]),
                model_name=str(row["model_name"]),
                fold_id=str(row["fold_id"]),
                source_run_id=str(row["source_run_id"]),
                model_ref=str(row["model_ref"]),
                model_artifact_sha256=str(row["model_artifact_sha256"]),
                source_data_version=str(row["source_data_version"]),
                trained_until=row["trained_until"],
                prediction_as_of=row["prediction_as_of"],
                prediction_generated_at=row["prediction_generated_at"],
                predictions=predictions,
                prediction_sha256=digest,
            )
        )
    return results
