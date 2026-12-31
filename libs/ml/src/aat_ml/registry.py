"""Versioned model registry and evaluation store in PostgreSQL (`ml.models`, `ml.evaluations`)."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import Engine, text

from aat_ml.oof import WalkForwardFold


@dataclass(frozen=True)
class ModelRecord:
    model_id: str
    name: str
    version: int
    purpose: str
    model_ref: str
    trained_at: datetime
    training_data_start: datetime | None
    training_data_end: datetime | None
    training_label_end: datetime | None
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
        training_data_start=row["training_data_start"].astimezone(UTC)
        if row["training_data_start"]
        else None,
        training_data_end=row["training_data_end"].astimezone(UTC) if row["training_data_end"] else None,
        training_label_end=row["training_label_end"].astimezone(UTC) if row["training_label_end"] else None,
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
    training_data_start: datetime | None = None,
    training_data_end: datetime | None = None,
    training_label_end: datetime | None = None,
    activate: bool = False,
) -> ModelRecord:
    """Store a new version of `name` (versions are global per name) and optionally activate it.

    Activation is scoped to (name, instrument, timeframe): only the previous
    active model of the same scope is deactivated.
    """
    params = dict(params or {})
    boundaries = (training_data_start, training_data_end, training_label_end)
    if any(value is not None for value in boundaries):
        if any(value is None for value in boundaries):
            raise ValueError("all model training time boundaries must be provided together")
        if any(
            value.tzinfo is None or value.utcoffset() is None for value in boundaries if value is not None
        ):
            raise ValueError("model training time boundaries must be timezone-aware")
        assert training_data_start is not None
        assert training_data_end is not None
        assert training_label_end is not None
        if not (training_data_start <= training_data_end <= training_label_end):
            raise ValueError("model training time boundaries are not ordered")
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
                "(model_id, name, version, purpose, model_ref, instrument_id, timeframe, "
                "training_data_start, training_data_end, training_label_end, params, artifact, active) "
                "VALUES (:id, :n, :v, :p, :ref, :i, :tf, :data_start, :data_end, :label_end, "
                "CAST(:params AS jsonb), :artifact, :active)"
            ),
            {
                "id": model_id,
                "n": name,
                "v": version,
                "p": purpose,
                "ref": model_ref,
                "i": instrument_id,
                "tf": timeframe,
                "data_start": training_data_start,
                "data_end": training_data_end,
                "label_end": training_label_end,
                "params": json.dumps(params or {}),
                "artifact": artifact,
                "active": activate,
            },
        )
        row = (
            conn.execute(
                text(
                    "SELECT model_id, name, version, purpose, model_ref, trained_at, "
                    "training_data_start, training_data_end, training_label_end, instrument_id, "
                    "timeframe, params, active FROM ml.models WHERE model_id = :id"
                ),
                {"id": model_id},
            )
            .mappings()
            .one()
        )
    return _record(row)


def save_oof_fold_model(
    engine: Engine,
    *,
    fold: WalkForwardFold,
    source_run_id: str,
    model_name: str,
    model_ref: str,
    artifact: bytes,
    instrument_id: str,
    timeframe: str,
    params: dict[str, Any] | None = None,
) -> ModelRecord:
    """Persist one inactive fold-scoped base-model artifact with run lineage.

    Temporal boundaries are taken from the immutable fold plan, never supplied
    independently by the caller. The source run must already exist in
    intel.graph_runs. Fold artifacts are stored in the normal model registry
    with a dedicated purpose and can never be activated through this helper.
    """
    if not isinstance(fold, WalkForwardFold):
        raise ValueError("fold must be a WalkForwardFold")
    if (
        not isinstance(fold.fold_id, str)
        or len(fold.fold_id) != 23
        or not fold.fold_id.startswith("wf-")
        or any(char not in "0123456789abcdef" for char in fold.fold_id[3:])
    ):
        raise ValueError("fold_id is not a canonical walk-forward fold identifier")
    boundaries = (
        fold.training_data_start,
        fold.training_data_end,
        fold.training_label_end,
        fold.prediction_start,
        fold.prediction_end,
    )
    if any(value.tzinfo is None or value.utcoffset() is None for value in boundaries):
        raise ValueError("OOF fold boundaries must be timezone-aware")
    if not (
        fold.training_data_start
        <= fold.training_data_end
        <= fold.training_label_end
        < fold.prediction_start
        <= fold.prediction_end
    ):
        raise ValueError("OOF fold temporal boundaries are not strictly ordered")
    if (
        not fold.train_indices
        or not fold.prediction_indices
        or max(fold.train_indices) >= min(fold.prediction_indices)
    ):
        raise ValueError("OOF fold train and prediction indices overlap or are empty")
    if not isinstance(model_name, str) or not model_name.strip():
        raise ValueError("model_name is required")
    if not isinstance(model_ref, str) or not model_ref.strip():
        raise ValueError("model_ref is required")
    if not artifact:
        raise ValueError("fold model artifact cannot be empty")
    try:
        run_uuid = UUID(source_run_id)
    except (TypeError, ValueError, AttributeError) as exc:
        raise ValueError("source_run_id must be an existing graph_run UUID") from exc

    with engine.connect() as conn:
        exists = conn.execute(
            text("SELECT 1 FROM intel.graph_runs WHERE graph_run_id = :run_id"),
            {"run_id": run_uuid},
        ).scalar_one_or_none()
    if exists is None:
        raise ValueError("source_run_id does not identify a persisted intelligence graph run")

    metadata = {
        "fold_id": fold.fold_id,
        "source_run_id": str(run_uuid),
        "training_data_start": fold.training_data_start.isoformat(),
        "training_data_end": fold.training_data_end.isoformat(),
        "training_label_end": fold.training_label_end.isoformat(),
        "prediction_start": fold.prediction_start.isoformat(),
        "prediction_end": fold.prediction_end.isoformat(),
    }
    stored_params = dict(params or {})
    if "oof_fold" in stored_params:
        raise ValueError("caller cannot override reserved oof_fold metadata")
    stored_params["oof_fold"] = metadata
    return save_model(
        engine,
        name=f"{model_name.strip()}__oof_fold",
        purpose="oof_fold_base_model",
        model_ref=model_ref,
        artifact=artifact,
        params=stored_params,
        instrument_id=instrument_id,
        timeframe=timeframe,
        training_data_start=fold.training_data_start,
        training_data_end=fold.training_data_end,
        training_label_end=fold.training_label_end,
        activate=False,
    )


def load_oof_fold_model(
    engine: Engine,
    *,
    model_id: str,
) -> tuple[ModelRecord, bytes, dict[str, str]]:
    """Load an exact inactive OOF fold artifact and verify its persisted lineage."""
    with engine.connect() as conn:
        row = (
            conn.execute(
                text(
                    "SELECT model_id, name, version, purpose, model_ref, trained_at, "
                    "training_data_start, training_data_end, training_label_end, instrument_id, "
                    "timeframe, params, active, artifact FROM ml.models WHERE model_id = :id"
                ),
                {"id": model_id},
            )
            .mappings()
            .first()
        )
    if row is None:
        raise ValueError(f"unknown model_id: {model_id}")
    record = _record(row)
    if record.purpose != "oof_fold_base_model" or not record.name.endswith("__oof_fold"):
        raise ValueError("registry record is not an OOF fold model")
    if record.active:
        raise ValueError("OOF fold model artifacts must remain inactive")
    metadata = record.params.get("oof_fold")
    if not isinstance(metadata, dict):
        raise ValueError("OOF fold model is missing persisted fold metadata")
    required = {
        "fold_id",
        "source_run_id",
        "training_data_start",
        "training_data_end",
        "training_label_end",
        "prediction_start",
        "prediction_end",
    }
    if set(metadata) != required:
        raise ValueError("OOF fold metadata is incomplete")
    artifact = bytes(row["artifact"])
    expected = record.params.get("_artifact_sha256")
    actual = hashlib.sha256(artifact).hexdigest()
    if not isinstance(expected, str) or actual != expected:
        raise ValueError("OOF fold model artifact hash mismatch")
    try:
        run_uuid = UUID(metadata["source_run_id"])
    except (TypeError, ValueError, AttributeError) as exc:
        raise ValueError("OOF fold source run identifier is invalid") from exc
    with engine.connect() as conn:
        exists = conn.execute(
            text("SELECT 1 FROM intel.graph_runs WHERE graph_run_id = :run_id"),
            {"run_id": run_uuid},
        ).scalar_one_or_none()
    if exists is None:
        raise ValueError("OOF fold source graph run is no longer available")
    if (
        record.training_data_start is None
        or record.training_data_end is None
        or record.training_label_end is None
        or metadata["training_data_start"] != record.training_data_start.isoformat()
        or metadata["training_data_end"] != record.training_data_end.isoformat()
        or metadata["training_label_end"] != record.training_label_end.isoformat()
    ):
        raise ValueError("OOF fold metadata does not match registry training boundaries")
    return record, artifact, {key: str(value) for key, value in metadata.items()}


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
                    "SELECT model_id, name, version, purpose, model_ref, trained_at, "
                    "training_data_start, training_data_end, training_label_end, instrument_id, "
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


def save_meta_learner_candidate(
    engine: Engine,
    *,
    learner: Any,
    instrument_id: str,
    timeframe: str,
) -> tuple[ModelRecord, str]:
    """Persist a trained MetaLearner as an inactive candidate with its evaluation.

    This helper deliberately has no activation option. MetaLearner's current
    chronological holdout metrics are not a substitute for the full promotion
    gate (walk-forward stability, economic performance after costs and
    instrument-specific evidence).
    """
    if not getattr(learner, "is_trained", False):
        raise ValueError("only a trained MetaLearner can be registered")
    artifact = learner.to_bytes()
    metrics = learner.training_metrics
    try:
        training_data_start = datetime.fromisoformat(metrics["training_data_start"])
        training_data_end = datetime.fromisoformat(metrics["training_data_end"])
        training_label_end = datetime.fromisoformat(metrics["training_label_end"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("trained MetaLearner is missing valid temporal training boundaries") from exc
    boundaries = (training_data_start, training_data_end, training_label_end)
    if any(value.tzinfo is None or value.utcoffset() is None for value in boundaries):
        raise ValueError("MetaLearner training boundaries must be timezone-aware")
    record = save_model(
        engine,
        name="meta_learner",
        purpose="meta_prediction",
        model_ref=learner.model_ref,
        artifact=artifact,
        params={"training_metrics": metrics},
        instrument_id=instrument_id,
        timeframe=timeframe,
        training_data_start=training_data_start,
        training_data_end=training_data_end,
        training_label_end=training_label_end,
        activate=False,
    )
    evaluation_id = save_evaluation(
        engine,
        model_id=record.model_id,
        metrics=metrics,
        report={
            "model_ref": learner.model_ref,
            "feature_names": list(learner.config.feature_names),
            "artifact_format": "aat-meta-learner",
            "artifact_version": 1,
            "promotion_status": "candidate_pending_walk_forward_and_economic_validation",
        },
        n_train=metrics.get("n_train"),
        n_calibration=metrics.get("n_calibration"),
        n_test=metrics.get("n_test"),
    )
    return record, evaluation_id


def load_meta_learner_candidate(
    engine: Engine,
    *,
    model_id: str,
) -> tuple[ModelRecord, Any]:
    """Load one exact MetaLearner registry version, active or inactive, with integrity checks."""
    with engine.connect() as conn:
        row = (
            conn.execute(
                text(
                    "SELECT model_id, name, version, purpose, model_ref, trained_at, "
                    "training_data_start, training_data_end, training_label_end, instrument_id, "
                    "timeframe, params, active, artifact FROM ml.models WHERE model_id = :id"
                ),
                {"id": model_id},
            )
            .mappings()
            .first()
        )
    if row is None:
        raise ValueError(f"unknown model_id: {model_id}")
    record = _record(row)
    if record.name != "meta_learner" or record.purpose != "meta_prediction":
        raise ValueError("registry record is not a MetaLearner candidate")
    artifact = bytes(row["artifact"])
    expected = record.params.get("_artifact_sha256")
    if expected is not None and hashlib.sha256(artifact).hexdigest() != expected:
        raise ValueError("ml artifact hash mismatch")
    from aat_ml.meta_model import MetaLearner

    learner = MetaLearner.from_bytes(artifact)
    if learner.model_ref != record.model_ref:
        raise ValueError("MetaLearner artifact model_ref does not match registry record")
    return record, learner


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
    """Conservative acceptance gate for candidate models.

    Returns False when metrics are missing, incomplete, or contain non-finite
    values. No incomplete or NaN/Infinity metric is treated as success.
    """
    import math

    if not isinstance(metrics, dict) or not metrics:
        return False
    # HMM / regime models are evaluated on coverage and support, not Brier.
    if not all(
        k in metrics for k in ("brier_skill_score", "brier_calibrated", "brier_raw", "accuracy_calibrated")
    ):
        if "n_obs" not in metrics and "state_to_regime" not in metrics and "n_regimes" not in metrics:
            return False
        n_obs_raw: Any = metrics.get("n_obs")
        n_obs: int
        if isinstance(n_obs_raw, bool) or not isinstance(n_obs_raw, int):
            try:
                n_obs = int(n_obs_raw)
            except (TypeError, ValueError):
                return False
        else:
            n_obs = n_obs_raw
        if n_obs < 100:
            return False
        regimes = metrics.get("state_to_regime")
        if isinstance(regimes, dict):
            distinct = {str(v) for v in regimes.values()}
        else:
            n_regimes_raw: Any = metrics.get("n_regimes")
            try:
                distinct_count = int(n_regimes_raw)
            except (TypeError, ValueError):
                return False
            distinct = {str(i) for i in range(distinct_count)}
        if len(distinct) < 5:
            return False

        # Finiteness check across scalar and nested dict values.
        def _finite_hmm(value: Any) -> bool:
            if isinstance(value, bool):
                return True
            if isinstance(value, (int, float)):
                import math as _m

                return _m.isfinite(float(value))
            if isinstance(value, dict):
                return all(_finite_hmm(v) for v in value.values())
            if isinstance(value, (list, tuple)):
                return all(_finite_hmm(v) for v in value)
            return True

        return _finite_hmm(metrics)

    required = ("brier_skill_score", "brier_calibrated", "brier_raw", "accuracy_calibrated")
    for key in required:
        if key not in metrics or metrics.get(key) is None:
            return False

    # Finiteness check across scalar and nested dict values.
    def _finite(value: Any) -> bool:
        if isinstance(value, bool):
            return True
        if isinstance(value, (int, float)):
            return math.isfinite(float(value))
        if isinstance(value, dict):
            return all(_finite(v) for v in value.values())
        if isinstance(value, (list, tuple)):
            return all(_finite(v) for v in value)
        return True

    if not _finite(metrics):
        return False
    bss = metrics.get("brier_skill_score")
    if float(bss) <= 0.0:  # type: ignore[arg-type]
        return False
    brier_cal = metrics.get("brier_calibrated")
    brier_raw = metrics.get("brier_raw")
    if float(brier_cal) > float(brier_raw) + 1e-9:  # type: ignore[arg-type]
        return False
    acc = metrics.get("accuracy_calibrated")
    if float(acc) <= 1.0 / 3.0:  # type: ignore[arg-type]
        return False
    # Minimum sample size, when reported.
    for key in ("n_samples", "n_obs", "sample_count"):
        if key in metrics and metrics.get(key) is not None:
            try:
                if int(metrics.get(key)) < 100:  # type: ignore[arg-type]
                    return False
            except (TypeError, ValueError):
                return False
            break
    # Confidence interval lower bound, when reported, must be positive.
    for key in ("ci_lower", "ci_lower_bound", "confidence_interval_lower"):
        if key in metrics and metrics.get(key) is not None:
            try:
                ci_val = metrics.get(key)
                if float(ci_val) <= 0.0:  # type: ignore[arg-type]
                    return False
            except (TypeError, ValueError):
                return False
    # Comparison with previous/baseline model, when reported.
    for key in ("baseline_brier_skill_score", "previous_brier_skill_score"):
        if key in metrics and metrics.get(key) is not None:
            try:
                base_val = metrics.get(key)
                if float(bss) <= float(base_val):  # type: ignore[arg-type]
                    return False
            except (TypeError, ValueError):
                return False
    # Economic performance after costs, when reported, must be positive.
    econ = None
    for key in ("economic_performance_after_costs", "net_return", "expected_value"):
        if key in metrics and metrics.get(key) is not None:
            econ = metrics.get(key)
            break
    return not (econ is not None and float(econ) <= 0.0)


def _is_hmm(record: ModelRecord) -> bool:
    name = (record.name or "").lower()
    purpose = (record.purpose or "").lower()
    ref = (record.model_ref or "").lower()
    return "hmm" in name or "regime" in purpose or "hmm" in ref


def activate_model(
    engine: Engine,
    *,
    model_id: str,
    metrics: dict[str, Any] | None = None,
    force: bool = False,
) -> ModelRecord:
    """Activate a candidate model after (optionally) checking the acceptance gate.

    HMM models can never bypass the gate via ``force=True``. Activation is atomic
    and concurrency-safe: the previous active model is kept until the new one is
    successfully activated within a single transaction.
    """
    # Concurrency guard: advisory lock scoped to this model's identity.
    with engine.connect() as conn:
        row = (
            conn.execute(
                text(
                    "SELECT model_id, name, version, purpose, model_ref, trained_at, "
                    "training_data_start, training_data_end, training_label_end, instrument_id, "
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
    # MetaLearner promotion remains disabled until its dedicated walk-forward,
    # calibration, baseline-relative and after-cost economic evidence gate exists.
    # This restriction cannot be bypassed with force=True or caller-supplied metrics.
    if record.name == "meta_learner" or record.purpose == "meta_prediction":
        raise ValueError(
            "MetaLearner activation is disabled until dedicated promotion evidence is implemented"
        )
    # HMM must never bypass the gate, even when force=True is requested.
    if _is_hmm(record):
        force = False
    if metrics is None:
        ev = latest_evaluation(engine, model_id=model_id)
        if ev is not None:
            metrics = ev.get("metrics")
    if not force and not passes_acceptance_gate(metrics):
        raise ValueError("model failed acceptance gate")
    # Advisory lock + atomic activation in one transaction.
    import hashlib as _hashlib

    # Stable, cross-process advisory lock key derived from a namespaced SHA-256
    # digest. Python's built-in hash() is randomized per process and must not be
    # used for lock keys.
    namespace = "aat_ml.activate_model"
    payload = f"{namespace}|{record.name}|{record.instrument_id}|{record.timeframe}"
    lock_key = int(_hashlib.sha256(payload.encode("utf-8")).hexdigest(), 16) % (2**63)
    with engine.begin() as conn:
        conn.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": lock_key})
        # Re-read under lock.
        row = (
            conn.execute(
                text(
                    "SELECT model_id, name, version, purpose, model_ref, trained_at, "
                    "training_data_start, training_data_end, training_label_end, instrument_id, "
                    "timeframe, params, active FROM ml.models WHERE model_id = :id FOR UPDATE"
                ),
                {"id": model_id},
            )
            .mappings()
            .first()
        )
        if row is None:
            raise ValueError(f"unknown model_id: {model_id}")
        record = _record(row)
        # Keep previous active until new is activated: deactivate scope then activate new atomically.
        conn.execute(
            text(
                "UPDATE ml.models SET active = FALSE "
                "WHERE name = :n AND instrument_id IS NOT DISTINCT FROM :i "
                "AND timeframe IS NOT DISTINCT FROM :tf AND model_id <> :id"
            ),
            {"n": record.name, "i": record.instrument_id, "tf": record.timeframe, "id": model_id},
        )
        conn.execute(
            text("UPDATE ml.models SET active = TRUE WHERE model_id = :id"),
            {"id": model_id},
        )
        row = (
            conn.execute(
                text(
                    "SELECT model_id, name, version, purpose, model_ref, trained_at, "
                    "training_data_start, training_data_end, training_label_end, instrument_id, "
                    "timeframe, params, active FROM ml.models WHERE model_id = :id"
                ),
                {"id": model_id},
            )
            .mappings()
            .one()
        )
    return _record(row)
