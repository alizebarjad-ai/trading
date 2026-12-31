"""Orchestrate fold-scoped technical OOF artifacts and immutable predictions.

The runner consumes caller-provided, already available bars and persisted graph/meta
rows. It never downloads data, creates analysis runs, activates models, evaluates
strategies, or submits orders.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from aat_data.canonical import Bar
from sqlalchemy import Engine, text

from aat_ml.direction import predict_direction_fold, train_direction_fold_model
from aat_ml.fold_data import prepare_direction_fold_data, prepare_regime_fold_data
from aat_ml.oof import WalkForwardFoldPlan
from aat_ml.oof_persistence import (
    PersistedOOFPrediction,
    save_oof_prediction,
    save_oof_prediction_batch,
)
from aat_ml.regime import predict_regime_fold, train_regime_fold_model
from aat_ml.registry import ModelRecord, load_oof_fold_model, save_oof_fold_model


class OOFRunnerError(ValueError):
    """Raised when a fold cannot be safely bound to its persisted source rows."""


@dataclass(frozen=True)
class OOFFoldRunResult:
    fold_id: str
    direction_model_id: str
    regime_model_id: str
    prediction_count: int
    direction_predictions: tuple[PersistedOOFPrediction, ...]
    regime_predictions: tuple[PersistedOOFPrediction, ...]


@dataclass(frozen=True)
class OOFRunResult:
    instrument_id: str
    timeframe: str
    data_version: str
    generated_at: datetime
    folds: tuple[OOFFoldRunResult, ...]

    @property
    def prediction_count(self) -> int:
        return sum(fold.prediction_count for fold in self.folds)


def _source_run(
    engine: Engine,
    *,
    source_run_id: str,
    instrument_id: str,
    timeframe: str,
    prediction_end: datetime,
) -> None:
    with engine.connect() as conn:
        row = (
            conn.execute(
                text(
                    "SELECT instrument_id, timeframe, as_of, status "
                    "FROM intel.graph_runs WHERE graph_run_id = :run_id"
                ),
                {"run_id": source_run_id},
            )
            .mappings()
            .first()
        )
    if row is None:
        raise OOFRunnerError("fold source_run_id does not identify a persisted graph run")
    if str(row["instrument_id"]) != instrument_id or row["timeframe"] != timeframe:
        raise OOFRunnerError("fold source graph run instrument/timeframe mismatch")
    if row["status"] != "ok":
        raise OOFRunnerError("fold source graph run must have status=ok")
    if row["as_of"] < prediction_end:
        raise OOFRunnerError("fold source graph run must be available no earlier than prediction_end")


def _meta_rows_by_timestamp(
    engine: Engine,
    *,
    instrument_id: str,
    timeframe: str,
    timestamps: tuple[datetime, ...],
) -> dict[datetime, str]:
    result: dict[datetime, str] = {}
    with engine.connect() as conn:
        for timestamp in timestamps:
            rows = (
                conn.execute(
                    text(
                        "SELECT row_id, as_of FROM ml.meta_training_rows "
                        "WHERE instrument_id = :instrument_id AND timeframe = :timeframe AND as_of = :as_of"
                    ),
                    {"instrument_id": instrument_id, "timeframe": timeframe, "as_of": timestamp},
                )
                .mappings()
                .all()
            )
            if len(rows) != 1:
                raise OOFRunnerError(
                    f"expected exactly one persisted MetaTrainingRow at {timestamp.isoformat()}, found {len(rows)}"
                )
            result[timestamp] = str(rows[0]["row_id"])
    return result


def _load_or_save_fold_model(
    engine: Engine,
    *,
    fold: Any,
    source_run_id: str,
    model_name: str,
    model_ref: str,
    artifact: bytes,
    instrument_id: str,
    timeframe: str,
    params: dict[str, Any],
) -> ModelRecord:
    with engine.connect() as conn:
        row = (
            conn.execute(
                text(
                    "SELECT model_id FROM ml.models "
                    "WHERE name = :name AND purpose = 'oof_fold_base_model' "
                    "AND instrument_id = :instrument_id AND timeframe = :timeframe "
                    "AND active = FALSE AND params->'oof_fold'->>'fold_id' = :fold_id "
                    "AND params->'oof_fold'->>'source_run_id' = :source_run_id"
                ),
                {
                    "name": f"{model_name}__oof_fold",
                    "instrument_id": instrument_id,
                    "timeframe": timeframe,
                    "fold_id": fold.fold_id,
                    "source_run_id": source_run_id,
                },
            )
            .mappings()
            .first()
        )
    if row is not None:
        record, stored_artifact, metadata = load_oof_fold_model(engine, model_id=str(row["model_id"]))
        if (
            stored_artifact != artifact
            or record.model_ref != model_ref
            or record.params.get("data_version") != params.get("data_version")
            or metadata["fold_id"] != fold.fold_id
            or metadata["source_run_id"] != source_run_id
        ):
            raise OOFRunnerError("an immutable OOF fold model already exists with different content")
        return record
    return save_oof_fold_model(
        engine,
        fold=fold,
        source_run_id=source_run_id,
        model_name=model_name,
        model_ref=model_ref,
        artifact=artifact,
        instrument_id=instrument_id,
        timeframe=timeframe,
        params=params,
    )


def run_technical_oof(
    engine: Engine,
    *,
    bars: list[Bar],
    fold_plan: WalkForwardFoldPlan,
    instrument_id: str,
    timeframe: str,
    source_run_ids: dict[str, str],
    generated_at: datetime | None = None,
) -> OOFRunResult:
    """Train, persist and predict Direction/Regime for each planned OOF fold.

    This is an explicit orchestration API. It is not invoked by imports or by the
    analysis service. Callers must provide existing bars, an immutable fold plan,
    one persisted successful graph run per fold, and matching persisted meta rows.
    """
    if not bars:
        raise OOFRunnerError("bars cannot be empty")
    if not isinstance(fold_plan, WalkForwardFoldPlan) or not fold_plan.folds:
        raise OOFRunnerError("a non-empty WalkForwardFoldPlan is required")
    if not instrument_id.strip() or not timeframe.strip():
        raise OOFRunnerError("instrument_id and timeframe are required")
    if len({bar.ts for bar in bars}) != len(bars):
        raise OOFRunnerError("input bars contain duplicate timestamps")
    if list(bar.ts for bar in bars) != sorted(bar.ts for bar in bars):
        raise OOFRunnerError("input bars must be strictly chronological")
    fold_ids = {fold.fold_id for fold in fold_plan.folds}
    if len(fold_ids) != len(fold_plan.folds) or set(source_run_ids) != fold_ids:
        raise OOFRunnerError("source_run_ids must contain exactly one entry for every unique fold_id")
    timestamp = generated_at or datetime.now(UTC)
    if timestamp.tzinfo is None or timestamp.utcoffset() is None:
        raise OOFRunnerError("generated_at must be timezone-aware")

    results: list[OOFFoldRunResult] = []
    data_version: str | None = None
    for fold in fold_plan.folds:
        source_run_id = source_run_ids[fold.fold_id]
        _source_run(
            engine,
            source_run_id=source_run_id,
            instrument_id=instrument_id,
            timeframe=timeframe,
            prediction_end=fold.prediction_end,
        )
        direction_data = prepare_direction_fold_data(bars, fold)
        regime_data = prepare_regime_fold_data(bars, fold)
        if direction_data.data_version != regime_data.data_version:
            raise OOFRunnerError("Direction and Regime prepared data versions differ")
        if data_version is None:
            data_version = direction_data.data_version
        elif data_version != direction_data.data_version:
            raise OOFRunnerError("folds were not prepared from one immutable input data version")

        target_rows = _meta_rows_by_timestamp(
            engine,
            instrument_id=instrument_id,
            timeframe=timeframe,
            timestamps=direction_data.prediction_timestamps,
        )
        direction_trained = train_direction_fold_model(bars, fold)
        regime_trained = train_regime_fold_model(bars, fold)
        if (
            direction_trained.fold_id != fold.fold_id
            or regime_trained.fold_id != fold.fold_id
            or direction_trained.data_version != data_version
            or regime_trained.data_version != data_version
        ):
            raise OOFRunnerError("trained fold artifacts do not match the planned fold/data version")

        direction_record = _load_or_save_fold_model(
            engine,
            fold=fold,
            source_run_id=source_run_id,
            model_name="direction",
            model_ref=direction_trained.model_ref,
            artifact=direction_trained.model_bytes,
            instrument_id=instrument_id,
            timeframe=timeframe,
            params=direction_trained.params,
        )
        regime_record = _load_or_save_fold_model(
            engine,
            fold=fold,
            source_run_id=source_run_id,
            model_name="regime",
            model_ref=regime_trained.model_ref,
            artifact=regime_trained.model_bytes,
            instrument_id=instrument_id,
            timeframe=timeframe,
            params=regime_trained.params,
        )

        prediction_batch = save_oof_prediction_batch(
            engine,
            fold=fold,
            source_run_id=source_run_id,
            source_data_version=data_version,
            direction_model_id=direction_record.model_id,
            regime_model_id=regime_record.model_id,
            prediction_generated_at=timestamp,
            prediction_timestamps=direction_data.prediction_timestamps,
            direction_features=direction_data.prediction_features.tolist(),
            regime_train_features=regime_data.train_features.tolist(),
            regime_filter_context_features=regime_data.filter_context_features.tolist(),
            regime_prediction_features=regime_data.prediction_features.tolist(),
        )

        direction_values = predict_direction_fold(direction_trained.model_bytes, direction_data)
        regime_values = predict_regime_fold(regime_trained.model_bytes, regime_data)
        if (
            tuple(item[0] for item in direction_values) != direction_data.prediction_timestamps
            or tuple(item[0] for item in regime_values) != regime_data.prediction_timestamps
            or tuple(item[0] for item in direction_values) != tuple(item[0] for item in regime_values)
        ):
            raise OOFRunnerError("Direction/Regime prediction timestamps are missing or misaligned")

        direction_saved: list[PersistedOOFPrediction] = []
        regime_saved: list[PersistedOOFPrediction] = []
        for (direction_at, direction_probs), (regime_at, regime_probs) in zip(
            direction_values, regime_values, strict=True
        ):
            if direction_at != regime_at:
                raise OOFRunnerError(
                    "Direction and Regime predictions refer to different decision timestamps"
                )
            row_id = target_rows[direction_at]
            direction_saved.append(
                save_oof_prediction(
                    engine,
                    row_id=row_id,
                    model_id=direction_record.model_id,
                    model_name="direction",
                    predictions=direction_probs,
                    prediction_generated_at=prediction_batch.prediction_generated_at,
                )
            )
            regime_saved.append(
                save_oof_prediction(
                    engine,
                    row_id=row_id,
                    model_id=regime_record.model_id,
                    model_name="regime",
                    predictions=regime_probs,
                    prediction_generated_at=prediction_batch.prediction_generated_at,
                )
            )
        results.append(
            OOFFoldRunResult(
                fold_id=fold.fold_id,
                direction_model_id=direction_record.model_id,
                regime_model_id=regime_record.model_id,
                prediction_count=len(direction_saved) + len(regime_saved),
                direction_predictions=tuple(direction_saved),
                regime_predictions=tuple(regime_saved),
            )
        )

    assert data_version is not None
    return OOFRunResult(
        instrument_id=instrument_id,
        timeframe=timeframe,
        data_version=data_version,
        generated_at=timestamp,
        folds=tuple(results),
    )
