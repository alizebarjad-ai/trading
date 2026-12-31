"""Resolve trusted MetaLearner features and OOF evidence from persisted records.

This module is read-only. It never trusts caller-supplied hashes, timestamps,
fold metadata, model references or AgentMessage objects as evidence.
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import asdict, dataclass, replace
from datetime import datetime
from types import SimpleNamespace
from typing import Any
from uuid import UUID

import numpy as np
from aat_core.config.constants import AgentName
from aat_core.contracts.agent import AgentMessage
from sqlalchemy import Engine, text

from aat_ml.direction import predict_direction_fold
from aat_ml.features import REGIME_FEATURES
from aat_ml.meta_features import MetaMarketContext, assemble_meta_feature_row
from aat_ml.meta_model import MetaFeatureRow, OOFRowEvidence
from aat_ml.meta_training_data import (
    MetaTrainingDataError,
    load_persisted_meta_agent_messages,
    validate_meta_source_refs,
)
from aat_ml.oof_persistence import load_oof_prediction_batch, load_oof_predictions
from aat_ml.regime import predict_regime_fold
from aat_ml.registry import load_oof_fold_model


class TrustedMetaEvidenceError(ValueError):
    """Raised when persisted MetaLearner evidence cannot be fully verified."""


@dataclass(frozen=True)
class TrustedMetaTrainingExample:
    row_id: str
    graph_run_id: str
    instrument_id: str
    timeframe: str
    as_of: datetime
    feature_row: MetaFeatureRow
    oof_evidence: OOFRowEvidence
    fold_id: str
    source_run_id: str
    source_data_version: str


def _json_value(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, dict):
        return {str(key): _json_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_value(item) for item in value]
    return value


def _canonical_json(value: Any) -> str:
    return json.dumps(_json_value(value), sort_keys=True, separators=(",", ":"), allow_nan=False)


def _sha256_json(value: Any) -> str:
    return hashlib.sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def _message_payload(message: AgentMessage) -> dict[str, Any]:
    return message.model_dump(mode="json")


def _validate_snapshot(row: Any, messages: list[AgentMessage], market: MetaMarketContext) -> None:
    stored_messages = row["agent_messages"]
    if not isinstance(stored_messages, list):
        raise TrustedMetaEvidenceError("persisted agent_messages must be a JSON array")
    stored_by_agent: dict[str, dict[str, Any]] = {}
    for item in stored_messages:
        if not isinstance(item, dict) or not isinstance(item.get("agent"), str):
            raise TrustedMetaEvidenceError("persisted agent message envelope is malformed")
        if item["agent"] in stored_by_agent:
            raise TrustedMetaEvidenceError("persisted agent message envelopes contain duplicate agents")
        stored_by_agent[item["agent"]] = item
    resolved_by_agent = {message.agent.value: _message_payload(message) for message in messages}
    if stored_by_agent != resolved_by_agent:
        raise TrustedMetaEvidenceError(
            "snapshot AgentMessage envelopes differ from immutable intel.agent_runs"
        )

    snapshot = {
        "graph_run_id": str(row["graph_run_id"]),
        "instrument_id": str(row["instrument_id"]),
        "timeframe": str(row["timeframe"]),
        "messages": stored_messages,
        "market": row["market_context"],
        "features": row["feature_row"],
        "source_refs": row["source_refs"],
    }
    if _sha256_json(snapshot) != row["snapshot_sha256"]:
        raise TrustedMetaEvidenceError("MetaTrainingRow snapshot SHA-256 does not match persisted content")

    try:
        validate_meta_source_refs(row["source_refs"], market=market, as_of=row["as_of"])
    except MetaTrainingDataError as exc:
        raise TrustedMetaEvidenceError(str(exc)) from exc


def _validate_source_graph_run(
    engine: Engine,
    *,
    source_run_id: str,
    instrument_id: str,
    timeframe: str,
    prediction_end: datetime,
) -> None:
    with engine.connect() as conn:
        run = (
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
    if run is None:
        raise TrustedMetaEvidenceError("OOF source graph run is missing")
    if str(run["instrument_id"]) != instrument_id or run["timeframe"] != timeframe:
        raise TrustedMetaEvidenceError("OOF source graph run instrument/timeframe mismatch")
    if run["status"] != "ok" or run["as_of"] < prediction_end:
        raise TrustedMetaEvidenceError(
            "OOF source graph run is unsuccessful or predates its prediction window"
        )


def assemble_trusted_meta_training_example(
    engine: Engine,
    *,
    row_id: str,
) -> TrustedMetaTrainingExample:
    """Resolve one MetaTrainingRow, its deterministic technical message and two OOF models."""
    with engine.connect() as conn:
        row = (
            conn.execute(
                text(
                    """
                    SELECT row_id, graph_run_id, instrument_id, instrument, asset_class, timeframe,
                           as_of, agent_messages, market_context, feature_row, source_refs, snapshot_sha256
                    FROM ml.meta_training_rows
                    WHERE row_id = :row_id
                    """
                ),
                {"row_id": row_id},
            )
            .mappings()
            .first()
        )
    if row is None:
        raise TrustedMetaEvidenceError("unknown MetaTrainingRow")
    as_of = row["as_of"]
    if as_of.tzinfo is None or as_of.utcoffset() is None:
        raise TrustedMetaEvidenceError("MetaTrainingRow as_of must be timezone-aware")

    with engine.connect() as conn:
        graph = (
            conn.execute(
                text(
                    "SELECT instrument_id, timeframe, as_of, status "
                    "FROM intel.graph_runs WHERE graph_run_id = :graph_run_id"
                ),
                {"graph_run_id": str(row["graph_run_id"])},
            )
            .mappings()
            .first()
        )
    if (
        graph is None
        or str(graph["instrument_id"]) != str(row["instrument_id"])
        or graph["timeframe"] != row["timeframe"]
        or graph["as_of"] != as_of
        or graph["status"] != "ok"
    ):
        raise TrustedMetaEvidenceError("MetaTrainingRow does not match its successful source graph run")

    try:
        messages = load_persisted_meta_agent_messages(
            engine,
            graph_run_id=str(row["graph_run_id"]),
            instrument_id=str(row["instrument_id"]),
            timeframe=str(row["timeframe"]),
            as_of=as_of,
        )
        market = MetaMarketContext(**row["market_context"])
        canonical_feature = assemble_meta_feature_row(messages, market=market)
    except (MetaTrainingDataError, TypeError, ValueError) as exc:
        raise TrustedMetaEvidenceError(f"cannot resolve canonical MetaTrainingRow inputs: {exc}") from exc

    _validate_snapshot(row, messages, market)
    stored_feature = row["feature_row"]
    if not isinstance(stored_feature, dict) or _canonical_json(stored_feature) != _canonical_json(
        asdict(canonical_feature)
    ):
        raise TrustedMetaEvidenceError("stored feature row does not match its persisted AgentMessage inputs")

    by_agent = {message.agent.value: message for message in messages}
    technical = by_agent.get(AgentName.TECHNICAL.value)
    if technical is None:
        raise TrustedMetaEvidenceError("technical agent message is missing")
    if technical.created_at.tzinfo is None or technical.created_at.utcoffset() is None:
        raise TrustedMetaEvidenceError("technical AgentMessage created_at must be timezone-aware")
    if technical.created_at < as_of:
        raise TrustedMetaEvidenceError("technical AgentMessage was created before its decision timestamp")
    if any(
        evidence.published_at is not None and evidence.published_at > as_of for evidence in technical.evidence
    ):
        raise TrustedMetaEvidenceError(
            "technical AgentMessage cites evidence published after its decision time"
        )

    predictions = load_oof_predictions(engine, row_id=str(row["row_id"]))
    by_model = {prediction.model_name: prediction for prediction in predictions}
    if len(predictions) != 2 or set(by_model) != {"direction", "regime"}:
        raise TrustedMetaEvidenceError(
            "exactly one persisted Direction and Regime OOF prediction is required"
        )
    direction = by_model["direction"]
    regime = by_model["regime"]
    shared_lineage = (
        direction.fold_id == regime.fold_id
        and direction.source_run_id == regime.source_run_id
        and direction.source_data_version == regime.source_data_version
        and direction.prediction_as_of == as_of
        and regime.prediction_as_of == as_of
    )
    if not shared_lineage:
        raise TrustedMetaEvidenceError(
            "Direction and Regime OOF predictions do not share one point-in-time fold"
        )
    if direction.prediction_generated_at != regime.prediction_generated_at:
        raise TrustedMetaEvidenceError("Direction and Regime OOF predictions were not generated in one run")

    batch = load_oof_prediction_batch(
        engine,
        fold_id=direction.fold_id,
        source_run_id=direction.source_run_id,
        source_data_version=direction.source_data_version,
        direction_model_id=direction.model_id,
        regime_model_id=regime.model_id,
        prediction_generated_at=direction.prediction_generated_at,
    )
    if (
        as_of not in batch.prediction_timestamps
        or batch.prediction_timestamps[0] != fold_prediction_start
        or batch.prediction_timestamps[-1] != fold_prediction_end
    ):
        raise TrustedMetaEvidenceError("MetaTrainingRow timestamp or fold window does not match its immutable OOF batch")

    resolved_records: dict[str, Any] = {}
    resolved_artifacts: dict[str, bytes] = {}
    fold_prediction_start: datetime | None = None
    fold_prediction_end: datetime | None = None
    for prediction in (direction, regime):
        record, artifact, metadata = load_oof_fold_model(engine, model_id=prediction.model_id)
        if (
            record.model_ref != prediction.model_ref
            or hashlib.sha256(artifact).hexdigest() != prediction.model_artifact_sha256
        ):
            raise TrustedMetaEvidenceError(
                "OOF registry artifact does not match persisted prediction lineage"
            )
        if record.name != f"{prediction.model_name}__oof_fold":
            raise TrustedMetaEvidenceError("OOF registry model name does not match prediction type")
        if record.instrument_id != str(row["instrument_id"]) or record.timeframe != row["timeframe"]:
            raise TrustedMetaEvidenceError("OOF registry model scope does not match MetaTrainingRow")
        try:
            prediction_start = datetime.fromisoformat(metadata["prediction_start"])
            prediction_end = datetime.fromisoformat(metadata["prediction_end"])
        except (KeyError, ValueError) as exc:
            raise TrustedMetaEvidenceError("OOF model has an invalid prediction window") from exc
        if (
            prediction_start.tzinfo is None
            or prediction_start.utcoffset() is None
            or prediction_end.tzinfo is None
            or prediction_end.utcoffset() is None
            or not prediction_start <= as_of <= prediction_end
        ):
            raise TrustedMetaEvidenceError("OOF prediction timestamp falls outside its persisted fold window")
        if fold_prediction_start is None:
            fold_prediction_start = prediction_start
            fold_prediction_end = prediction_end
        elif fold_prediction_start != prediction_start or fold_prediction_end != prediction_end:
            raise TrustedMetaEvidenceError("Direction and Regime model prediction windows do not match")
        _validate_source_graph_run(
            engine,
            source_run_id=prediction.source_run_id,
            instrument_id=str(row["instrument_id"]),
            timeframe=str(row["timeframe"]),
            prediction_end=prediction_end,
        )
        resolved_records[prediction.model_name] = record
        resolved_artifacts[prediction.model_name] = artifact

    direction_prepared = SimpleNamespace(
        fold_id=batch.fold_id,
        data_version=batch.source_data_version,
        prediction_features=np.asarray(batch.direction_features, dtype=float),
        prediction_timestamps=batch.prediction_timestamps,
    )
    regime_prepared = SimpleNamespace(
        fold_id=batch.fold_id,
        data_version=batch.source_data_version,
        train_features=np.asarray(batch.regime_train_features, dtype=float),
        filter_context_features=np.asarray(batch.regime_filter_context_features, dtype=float).reshape(
            -1, len(REGIME_FEATURES)
        ),
        prediction_features=np.asarray(batch.regime_prediction_features, dtype=float),
        prediction_timestamps=batch.prediction_timestamps,
    )
    direction_recomputed = predict_direction_fold(resolved_artifacts["direction"], direction_prepared)
    regime_recomputed = predict_regime_fold(resolved_artifacts["regime"], regime_prepared)
    if (
        tuple(item[0] for item in direction_recomputed) != batch.prediction_timestamps
        or tuple(item[0] for item in regime_recomputed) != batch.prediction_timestamps
    ):
        raise TrustedMetaEvidenceError("recomputed OOF predictions do not match the persisted batch timestamps")

    for (timestamp, direction_output), (regime_timestamp, regime_output) in zip(
        direction_recomputed, regime_recomputed, strict=True
    ):
        if timestamp != regime_timestamp:
            raise TrustedMetaEvidenceError("recomputed Direction and Regime outputs are misaligned")
        with engine.connect() as conn:
            target = (
                conn.execute(
                    text(
                        "SELECT row_id FROM ml.meta_training_rows "
                        "WHERE instrument_id = :instrument_id AND timeframe = :timeframe AND as_of = :as_of"
                    ),
                    {
                        "instrument_id": str(row["instrument_id"]),
                        "timeframe": str(row["timeframe"]),
                        "as_of": timestamp,
                    },
                )
                .mappings()
                .all()
            )
        if len(target) != 1:
            raise TrustedMetaEvidenceError("each OOF batch timestamp must resolve to exactly one MetaTrainingRow")
        persisted = {
            prediction.model_name: prediction
            for prediction in load_oof_predictions(engine, row_id=str(target[0]["row_id"]))
        }
        if set(persisted) != {"direction", "regime"}:
            raise TrustedMetaEvidenceError("OOF batch row is missing a persisted Direction or Regime prediction")
        if (
            persisted["direction"].model_id != batch.direction_model_id
            or persisted["regime"].model_id != batch.regime_model_id
            or any(
                prediction.fold_id != batch.fold_id
                or prediction.source_run_id != batch.source_run_id
                or prediction.source_data_version != batch.source_data_version
                or prediction.prediction_generated_at != batch.prediction_generated_at
                for prediction in persisted.values()
            )
        ):
            raise TrustedMetaEvidenceError("persisted OOF row does not belong to its immutable input batch")
        for model_name, expected_output in (
            ("direction", direction_output),
            ("regime", regime_output),
        ):
            actual = persisted[model_name].predictions
            if set(actual) != set(expected_output) or any(
                not math.isclose(actual[key], expected_output[key], rel_tol=0.0, abs_tol=1e-8)
                for key in expected_output
            ):
                raise TrustedMetaEvidenceError(
                    f"persisted {model_name} OOF probabilities do not match recomputed model output"
                )

    direction_probs = direction.predictions
    regime_probs = regime.predictions
    base_predictions = {
        "technical": canonical_feature.base_predictions["technical"],
        "direction": direction_probs["up"] - direction_probs["down"],
        "regime": regime_probs["bull"] - regime_probs["bear"],
    }
    base_confidences = {
        "technical": canonical_feature.base_confidences["technical"],
        "direction": max(direction_probs.values()),
        "regime": max(regime_probs.values()),
    }
    mean_prediction = sum(base_predictions.values()) / len(base_predictions)
    prediction_uncertainty = math.sqrt(
        sum((value - mean_prediction) ** 2 for value in base_predictions.values()) / len(base_predictions)
    )
    regime_label = max(regime_probs, key=lambda name: regime_probs[name])
    feature_row = replace(
        canonical_feature,
        base_predictions=base_predictions,
        base_confidences=base_confidences,
        regime=regime_label,
        prediction_uncertainty=prediction_uncertainty,
    )

    evidence = OOFRowEvidence(
        fold_id=direction.fold_id,
        source_run_id=direction.source_run_id,
        model_refs={
            "direction": resolved_records["direction"].model_ref,
            "regime": resolved_records["regime"].model_ref,
        },
        model_artifact_sha256={
            "direction": direction.model_artifact_sha256,
            "regime": regime.model_artifact_sha256,
        },
        agent_message_sha256={"technical": _sha256_json(_message_payload(technical))},
        trained_until={
            "direction": direction.trained_until,
            "regime": regime.trained_until,
        },
        prediction_as_of={
            "technical": technical.as_of,
            "direction": direction.prediction_as_of,
            "regime": regime.prediction_as_of,
        },
        prediction_generated_at={
            "technical": technical.created_at,
            "direction": direction.prediction_generated_at,
            "regime": regime.prediction_generated_at,
        },
    )
    return TrustedMetaTrainingExample(
        row_id=str(row["row_id"]),
        graph_run_id=str(row["graph_run_id"]),
        instrument_id=str(row["instrument_id"]),
        timeframe=str(row["timeframe"]),
        as_of=as_of,
        feature_row=feature_row,
        oof_evidence=evidence,
        fold_id=direction.fold_id,
        source_run_id=direction.source_run_id,
        source_data_version=direction.source_data_version,
    )
