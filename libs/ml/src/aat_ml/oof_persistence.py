"""Immutable persistence and verification for fold-scoped OOF predictions."""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import Engine, text

from aat_ml.features import FEATURE_COLUMNS, REGIME_FEATURES
from aat_ml.oof import WalkForwardFold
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


def _canonical_json(value: Any) -> str:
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




@dataclass(frozen=True)
class PersistedOOFPredictionBatch:
    batch_id: str
    fold_id: str
    source_run_id: str
    source_data_version: str
    direction_model_id: str
    regime_model_id: str
    prediction_generated_at: datetime
    prediction_timestamps: tuple[datetime, ...]
    direction_features: list[list[float]]
    regime_train_features: list[list[float]]
    regime_filter_context_features: list[list[float]]
    regime_prediction_features: list[list[float]]
    batch_sha256: str


def _validated_feature_matrix(
    values: Any,
    *,
    field: str,
    columns: int,
    allow_empty: bool = False,
) -> list[list[float]]:
    if not isinstance(values, (list, tuple)) or (not values and not allow_empty):
        raise OOFPersistenceError(f"{field} must be a non-empty feature matrix")
    result: list[list[float]] = []
    for row_index, row in enumerate(values):
        if not isinstance(row, (list, tuple)) or len(row) != columns:
            raise OOFPersistenceError(f"{field}[{row_index}] must contain exactly {columns} features")
        converted: list[float] = []
        for column_index, value in enumerate(row):
            if isinstance(value, bool) or not isinstance(value, int | float):
                raise OOFPersistenceError(f"{field}[{row_index}][{column_index}] must be numeric")
            numeric = float(value)
            if not math.isfinite(numeric):
                raise OOFPersistenceError(f"{field}[{row_index}][{column_index}] must be finite")
            converted.append(numeric)
        result.append(converted)
    return result


def save_oof_prediction_batch(
    engine: Engine,
    *,
    fold: WalkForwardFold,
    source_run_id: str,
    source_data_version: str,
    direction_model_id: str,
    regime_model_id: str,
    prediction_generated_at: datetime,
    prediction_timestamps: tuple[datetime, ...],
    direction_features: Any,
    regime_train_features: Any,
    regime_filter_context_features: Any,
    regime_prediction_features: Any,
) -> PersistedOOFPredictionBatch:
    """Persist exact feature inputs so OOF outputs can be recomputed from model artifacts."""
    if not isinstance(fold, WalkForwardFold):
        raise OOFPersistenceError("fold must be a WalkForwardFold")
    if not source_data_version.strip():
        raise OOFPersistenceError("source_data_version must not be empty")
    if prediction_generated_at.tzinfo is None or prediction_generated_at.utcoffset() is None:
        raise OOFPersistenceError("prediction_generated_at must be timezone-aware")
    if prediction_generated_at < fold.prediction_end:
        raise OOFPersistenceError("OOF batch generation must occur after the prediction window")
    if (
        not prediction_timestamps
        or any(value.tzinfo is None or value.utcoffset() is None for value in prediction_timestamps)
        or tuple(sorted(set(prediction_timestamps))) != prediction_timestamps
        or prediction_timestamps[0] != fold.prediction_start
        or prediction_timestamps[-1] != fold.prediction_end
    ):
        raise OOFPersistenceError("batch prediction timestamps must exactly span the fold prediction window")

    direction_matrix = _validated_feature_matrix(
        direction_features, field="direction_features", columns=len(FEATURE_COLUMNS)
    )

    regime_train_matrix = _validated_feature_matrix(
        regime_train_features, field="regime_train_features", columns=len(REGIME_FEATURES)
    )
    regime_context_matrix = _validated_feature_matrix(
        regime_filter_context_features,
        field="regime_filter_context_features",
        columns=len(REGIME_FEATURES),
        allow_empty=True,
    )
    regime_prediction_matrix = _validated_feature_matrix(
        regime_prediction_features, field="regime_prediction_features", columns=len(REGIME_FEATURES)
    )
    if len(direction_matrix) != len(prediction_timestamps) or len(regime_prediction_matrix) != len(
        prediction_timestamps
    ):
        raise OOFPersistenceError("batch prediction feature rows do not match prediction timestamps")

    direction_record, _direction_artifact, direction_metadata = load_oof_fold_model(
        engine, model_id=direction_model_id
    )
    regime_record, _regime_artifact, regime_metadata = load_oof_fold_model(engine, model_id=regime_model_id)
    for record, metadata, expected_name in (
        (direction_record, direction_metadata, "direction__oof_fold"),
        (regime_record, regime_metadata, "regime__oof_fold"),
    ):
        if (
            record.name != expected_name
            or record.instrument_id != direction_record.instrument_id
            or record.timeframe != direction_record.timeframe
            or metadata["fold_id"] != fold.fold_id
            or metadata["source_run_id"] != source_run_id
            or record.params.get("data_version") != source_data_version
            or record.training_data_start != fold.training_data_start
            or record.training_data_end != fold.training_data_end
            or record.training_label_end != fold.training_label_end
        ):
            raise OOFPersistenceError("batch model artifacts do not share the supplied fold lineage")
    if direction_record.instrument_id is None or direction_record.timeframe is None:
        raise OOFPersistenceError("batch models require an instrument/timeframe scope")

    payload = {
        "fold_id": fold.fold_id,
        "source_run_id": source_run_id,
        "source_data_version": source_data_version,
        "direction_model_id": direction_model_id,
        "regime_model_id": regime_model_id,
        "training_label_end": fold.training_label_end.isoformat(),
        "prediction_start": fold.prediction_start.isoformat(),
        "prediction_end": fold.prediction_end.isoformat(),
        "prediction_generated_at": prediction_generated_at.isoformat(),
        "prediction_timestamps": [value.isoformat() for value in prediction_timestamps],
        "direction_features": direction_matrix,
        "regime_train_features": regime_train_matrix,
        "regime_filter_context_features": regime_context_matrix,
        "regime_prediction_features": regime_prediction_matrix,
    }
    encoded = _canonical_json(payload)
    digest = hashlib.sha256(encoded.encode("utf-8")).hexdigest()
    stored_generated_at = prediction_generated_at
    stored_digest = digest
    with engine.begin() as conn:
        inserted = conn.execute(
            text(
                """
                INSERT INTO ml.oof_prediction_batches (
                  fold_id, source_run_id, source_data_version, direction_model_id,
                  regime_model_id, prediction_generated_at, batch_payload, batch_sha256
                ) VALUES (
                  :fold_id, :source_run_id, :data_version, :direction_model_id,
                  :regime_model_id, :generated_at, CAST(:payload AS jsonb), :digest
                )
                ON CONFLICT (fold_id, source_run_id, source_data_version) DO NOTHING
                RETURNING batch_id
                """
            ),
            {
                "fold_id": fold.fold_id,
                "source_run_id": source_run_id,
                "data_version": source_data_version,
                "direction_model_id": direction_model_id,
                "regime_model_id": regime_model_id,
                "generated_at": prediction_generated_at,
                "payload": encoded,
                "digest": digest,
            },
        ).scalar_one_or_none()
        if inserted is None:
            existing = (
                conn.execute(
                    text(
                        "SELECT batch_id, batch_sha256, prediction_generated_at, batch_payload "
                        "FROM ml.oof_prediction_batches "
                        "WHERE fold_id = :fold_id AND source_run_id = :source_run_id "
                        "AND source_data_version = :data_version"
                    ),
                    {
                        "fold_id": fold.fold_id,
                        "source_run_id": source_run_id,
                        "data_version": source_data_version,
                    },
                )
                .mappings()
                .one()
            )
            existing_payload = existing["batch_payload"]
            requested_content = {
                key: value for key, value in payload.items() if key != "prediction_generated_at"
            }
            existing_content = (
                {key: value for key, value in existing_payload.items() if key != "prediction_generated_at"}
                if isinstance(existing_payload, dict)
                else None
            )
            existing_digest = hashlib.sha256(_canonical_json(existing_payload).encode("utf-8")).hexdigest()
            if existing_content != requested_content or existing_digest != existing["batch_sha256"]:
                raise OOFPersistenceError(
                    "immutable OOF prediction batch already exists with different inputs"
                )
            batch_id = str(existing["batch_id"])
            stored_generated_at = existing["prediction_generated_at"]
            stored_digest = str(existing["batch_sha256"])
        else:
            batch_id = str(inserted)

    return PersistedOOFPredictionBatch(
        batch_id=batch_id,
        fold_id=fold.fold_id,
        source_run_id=source_run_id,
        source_data_version=source_data_version,
        direction_model_id=direction_model_id,
        regime_model_id=regime_model_id,
        prediction_generated_at=stored_generated_at,
        prediction_timestamps=prediction_timestamps,
        direction_features=direction_matrix,
        regime_train_features=regime_train_matrix,
        regime_filter_context_features=regime_context_matrix,
        regime_prediction_features=regime_prediction_matrix,
        batch_sha256=stored_digest,
    )


def load_oof_prediction_batch(
    engine: Engine,
    *,
    fold_id: str,
    source_run_id: str,
    source_data_version: str,
    direction_model_id: str,
    regime_model_id: str,
    prediction_generated_at: datetime,
) -> PersistedOOFPredictionBatch:
    """Load an immutable prediction batch and re-verify both model artifacts and input hash."""
    with engine.connect() as conn:
        row = (
            conn.execute(
                text(
                    """
                    SELECT batch_id, fold_id, source_run_id, source_data_version,
                           direction_model_id, regime_model_id, prediction_generated_at,
                           batch_payload, batch_sha256
                    FROM ml.oof_prediction_batches
                    WHERE fold_id = :fold_id AND source_run_id = :source_run_id
                      AND source_data_version = :data_version
                    """
                ),
                {
                    "fold_id": fold_id,
                    "source_run_id": source_run_id,
                    "data_version": source_data_version,
                },
            )
            .mappings()
            .first()
        )
    if row is None:
        raise OOFPersistenceError("persisted OOF prediction input batch is missing")
    payload = row["batch_payload"]
    if (
        not isinstance(payload, dict)
        or hashlib.sha256(_canonical_json(payload).encode("utf-8")).hexdigest() != row["batch_sha256"]
    ):
        raise OOFPersistenceError("persisted OOF prediction batch payload hash mismatch")
    expected = {
        "fold_id": fold_id,
        "source_run_id": source_run_id,
        "source_data_version": source_data_version,
        "direction_model_id": direction_model_id,
        "regime_model_id": regime_model_id,
        "prediction_generated_at": prediction_generated_at.isoformat(),
    }
    if any(payload.get(key) != value for key, value in expected.items()):
        raise OOFPersistenceError("persisted OOF prediction batch payload lineage mismatch")
    if (
        str(row["fold_id"]) != fold_id
        or str(row["source_run_id"]) != source_run_id
        or str(row["source_data_version"]) != source_data_version
        or str(row["direction_model_id"]) != direction_model_id
        or str(row["regime_model_id"]) != regime_model_id
        or row["prediction_generated_at"] != prediction_generated_at
    ):
        raise OOFPersistenceError("persisted OOF prediction batch database lineage mismatch")
    timestamps_raw = payload.get("prediction_timestamps")
    if not isinstance(timestamps_raw, list):
        raise OOFPersistenceError("persisted OOF batch timestamps are malformed")
    try:
        timestamps = tuple(datetime.fromisoformat(value) for value in timestamps_raw)
    except (TypeError, ValueError) as exc:
        raise OOFPersistenceError("persisted OOF batch timestamps are malformed") from exc
    if (
        not timestamps
        or any(value.tzinfo is None or value.utcoffset() is None for value in timestamps)
        or tuple(sorted(set(timestamps))) != timestamps
        or prediction_generated_at < timestamps[-1]
        or payload.get("prediction_start") != timestamps[0].isoformat()
        or payload.get("prediction_end") != timestamps[-1].isoformat()
    ):
        raise OOFPersistenceError("persisted OOF batch timestamps are not ordered or match its fold window")

    direction_record, _direction_artifact, direction_metadata = load_oof_fold_model(
        engine, model_id=direction_model_id
    )
    regime_record, _regime_artifact, regime_metadata = load_oof_fold_model(engine, model_id=regime_model_id)
    if (
        direction_record.name != "direction__oof_fold"
        or regime_record.name != "regime__oof_fold"
        or direction_metadata["fold_id"] != fold_id
        or regime_metadata["fold_id"] != fold_id
        or direction_metadata["source_run_id"] != source_run_id
        or regime_metadata["source_run_id"] != source_run_id
        or direction_record.params.get("data_version") != source_data_version
        or regime_record.params.get("data_version") != source_data_version
        or direction_record.training_label_end is None
        or regime_record.training_label_end != direction_record.training_label_end
        or payload.get("training_label_end") != direction_record.training_label_end.isoformat()
        or direction_metadata.get("prediction_start") != payload.get("prediction_start")
        or direction_metadata.get("prediction_end") != payload.get("prediction_end")
        or regime_metadata.get("prediction_start") != payload.get("prediction_start")
        or regime_metadata.get("prediction_end") != payload.get("prediction_end")
    ):
        raise OOFPersistenceError("persisted OOF batch model lineage mismatch")

    direction_matrix = _validated_feature_matrix(
        payload.get("direction_features"),
        field="direction_features",
        columns=len(FEATURE_COLUMNS),
    )
    regime_train_matrix = _validated_feature_matrix(
        payload.get("regime_train_features"),
        field="regime_train_features",
        columns=len(REGIME_FEATURES),
    )
    regime_context_matrix = _validated_feature_matrix(
        payload.get("regime_filter_context_features"),
        field="regime_filter_context_features",
        columns=len(REGIME_FEATURES),
        allow_empty=True,
    )
    regime_prediction_matrix = _validated_feature_matrix(
        payload.get("regime_prediction_features"),
        field="regime_prediction_features",
        columns=len(REGIME_FEATURES),
    )
    if len(direction_matrix) != len(timestamps) or len(regime_prediction_matrix) != len(timestamps):
        raise OOFPersistenceError("persisted OOF batch features do not match its timestamps")

    return PersistedOOFPredictionBatch(
        batch_id=str(row["batch_id"]),
        fold_id=fold_id,
        source_run_id=source_run_id,
        source_data_version=source_data_version,
        direction_model_id=direction_model_id,
        regime_model_id=regime_model_id,
        prediction_generated_at=prediction_generated_at,
        prediction_timestamps=timestamps,
        direction_features=direction_matrix,
        regime_train_features=regime_train_matrix,
        regime_filter_context_features=regime_context_matrix,
        regime_prediction_features=regime_prediction_matrix,
        batch_sha256=str(row["batch_sha256"]),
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
