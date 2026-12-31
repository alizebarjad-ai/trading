"""Build MetaLearner inputs only from persisted, independently verified evidence."""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict
from typing import Any

from sqlalchemy import Engine, text

from aat_core.contracts.agent import AgentMessage
from aat_ml.meta_features import MetaMarketContext, assemble_meta_feature_row
from aat_ml.meta_model import MetaFeatureRow, OOFRowEvidence
from aat_ml.meta_training_data import (
    MetaTrainingDataError,
    _canonical_json,
    validate_meta_source_refs,
)
from aat_ml.oof_persistence import load_oof_predictions


class MetaEvidenceError(ValueError):
    """Raised when persisted MetaLearner inputs cannot be independently verified."""


def _json_value(value: Any, field: str) -> Any:
    if isinstance(value, str):
        try:
            return json.loads(value)
        except json.JSONDecodeError as exc:
            raise MetaEvidenceError(f"{field} is not valid JSON") from exc
    return value


def _json_object(value: Any, field: str) -> dict[str, Any]:
    value = _json_value(value, field)
    if not isinstance(value, dict):
        raise MetaEvidenceError(f"{field} must be a JSON object")
    return value


def assemble_persisted_meta_evidence(
    engine: Engine,
    *,
    row_id: str,
) -> tuple[MetaFeatureRow, OOFRowEvidence]:
    """Resolve one stored meta row and its Direction/Regime OOF artifacts.

    The technical signal is deterministic, so its immutable AgentMessage envelope
    hash is used as source evidence rather than pretending it has a trained model
    artifact. Direction and Regime must resolve to persisted fold artifacts.
    This function performs no inference, training, data collection, or DB writes.
    """
    with engine.connect() as conn:
        row = (
            conn.execute(
                text(
                    """
                    SELECT r.*, g.status AS graph_status, g.instrument_id AS graph_instrument_id,
                           g.timeframe AS graph_timeframe, g.as_of AS graph_as_of
                    FROM ml.meta_training_rows AS r
                    JOIN intel.graph_runs AS g ON g.graph_run_id = r.graph_run_id
                    WHERE r.row_id = :row_id
                    """
                ),
                {"row_id": row_id},
            )
            .mappings()
            .first()
        )
        if row is None:
            raise MetaEvidenceError(f"unknown meta training row: {row_id}")
        if (
            row["graph_status"] != "ok"
            or str(row["graph_instrument_id"]) != str(row["instrument_id"])
            or row["graph_timeframe"] != row["timeframe"]
            or row["graph_as_of"] != row["as_of"]
        ):
            raise MetaEvidenceError("meta row does not match a successful point-in-time graph run")

        agent_rows = (
            conn.execute(
                text(
                    """
                    SELECT agent, message_envelope
                    FROM intel.agent_runs
                    WHERE graph_run_id = :graph_run_id AND status = 'ok'
                    ORDER BY agent
                    """
                ),
                {"graph_run_id": row["graph_run_id"]},
            )
            .mappings()
            .all()
        )

    stored_messages = _json_value(row["agent_messages"], "agent_messages")
    # JSONB array values are returned as lists by PostgreSQL drivers.
    if not isinstance(stored_messages, list):
        raise MetaEvidenceError("agent_messages must be a JSON array")
    expected_by_agent: dict[str, dict[str, Any]] = {}
    for item in stored_messages:
        if not isinstance(item, dict) or not isinstance(item.get("agent"), str):
            raise MetaEvidenceError("stored agent message envelope is malformed")
        if item["agent"] in expected_by_agent:
            raise MetaEvidenceError("duplicate agent envelope in immutable meta snapshot")
        expected_by_agent[item["agent"]] = item

    persisted_by_agent: dict[str, dict[str, Any]] = {}
    for item in agent_rows:
        envelope = item["message_envelope"]
        if envelope is None:
            continue
        envelope = _json_object(envelope, "message_envelope")
        name = str(item["agent"])
        if name in persisted_by_agent:
            raise MetaEvidenceError(f"duplicate persisted agent message: {name}")
        persisted_by_agent[name] = envelope

    required = ("technical_agent", "market_regime_agent", "direction_model_agent")
    messages: list[AgentMessage] = []
    for name in required:
        expected = expected_by_agent.get(name)
        persisted = persisted_by_agent.get(name)
        if expected is None or persisted is None or _canonical_json(expected) != _canonical_json(persisted):
            raise MetaEvidenceError(f"{name} snapshot does not match its persisted AgentMessage envelope")
        try:
            message = AgentMessage.model_validate(persisted)
        except Exception as exc:
            raise MetaEvidenceError(f"{name} AgentMessage contract is invalid") from exc
        if (
            str(message.graph_run_id) != str(row["graph_run_id"])
            or message.as_of != row["as_of"]
            or message.status.value != "ok"
        ):
            raise MetaEvidenceError(f"{name} AgentMessage is not aligned to the meta decision snapshot")
        messages.append(message)

    market_raw = _json_object(row["market_context"], "market_context")
    source_refs = _json_object(row["source_refs"], "source_refs")
    try:
        market = MetaMarketContext(**market_raw)
        validate_meta_source_refs(source_refs, market=market, as_of=row["as_of"])
        snapshot_feature = assemble_meta_feature_row(messages, market=market)
    except (TypeError, ValueError, MetaTrainingDataError) as exc:
        raise MetaEvidenceError(f"persisted market/agent evidence failed validation: {exc}") from exc

    feature_payload = _json_object(row["feature_row"], "feature_row")
    if _canonical_json(asdict(snapshot_feature)) != _canonical_json(feature_payload):
        raise MetaEvidenceError("reassembled feature row differs from immutable snapshot feature payload")

    snapshot = {
        "graph_run_id": str(row["graph_run_id"]),
        "instrument_id": str(row["instrument_id"]),
        "timeframe": row["timeframe"],
        "messages": stored_messages,
        "market": market_raw,
        "features": feature_payload,
        "source_refs": source_refs,
    }
    snapshot_hash = hashlib.sha256(_canonical_json(snapshot).encode("utf-8")).hexdigest()
    if snapshot_hash != row["snapshot_sha256"]:
        raise MetaEvidenceError("meta training snapshot SHA-256 verification failed")

    predictions = load_oof_predictions(engine, row_id=row_id)
    by_model = {prediction.model_name: prediction for prediction in predictions}
    if set(by_model) != {"direction", "regime"}:
        raise MetaEvidenceError("exactly one verified Direction and Regime OOF prediction is required")
    direction = by_model["direction"]
    regime = by_model["regime"]
    if (
        direction.fold_id != regime.fold_id
        or direction.source_run_id != regime.source_run_id
        or direction.prediction_as_of != row["as_of"]
        or regime.prediction_as_of != row["as_of"]
        or direction.trained_until != regime.trained_until
    ):
        raise MetaEvidenceError("Direction and Regime OOF predictions do not share the same fold/time boundary")

    expected_direction = direction.predictions["up"] - direction.predictions["down"]
    expected_regime = regime.predictions["bull"] - regime.predictions["bear"]
    if abs(feature.base_predictions["direction"] - expected_direction) > 1e-5:
        raise MetaEvidenceError("Direction OOF probabilities do not match the stored meta feature row")
    if abs(feature.base_predictions["regime"] - expected_regime) > 1e-5:
        raise MetaEvidenceError("Regime OOF probabilities do not match the stored meta feature row")
    if abs(feature.base_confidences["direction"] - max(direction.predictions.values())) > 1e-5:
        raise MetaEvidenceError("Direction OOF confidence does not match the stored meta feature row")
    if abs(feature.base_confidences["regime"] - max(regime.predictions.values())) > 1e-5:
        raise MetaEvidenceError("Regime OOF confidence does not match the stored meta feature row")

    technical = messages[0]
    if technical.model_ref != "technical_v1":
        raise MetaEvidenceError("technical message is not from the pinned deterministic technical_v1 contract")
    if not technical.evidence or any(
        item.kind != "bar" or item.published_at is None or item.published_at > row["as_of"]
        for item in technical.evidence
    ):
        raise MetaEvidenceError("technical message lacks closed-bar point-in-time evidence")
    technical_hash = hashlib.sha256(_canonical_json(technical.model_dump(mode="json")).encode("utf-8")).hexdigest()
    technical_trained_until = max(item.published_at for item in technical.evidence if item.published_at is not None)
    if technical_trained_until >= row["as_of"]:
        raise MetaEvidenceError("technical bar evidence does not precede the decision timestamp")

    # Rebuild the meta row from the fold predictions, not the in-sample/current
    # Direction and Regime messages stored in the analysis snapshot.
    regime_payload = {
        "regime": max(regime.predictions, key=regime.predictions.get),
        "regime_probabilities": regime.predictions,
        "model_ref": regime.model_ref,
    }
    direction_name = max(direction.predictions, key=direction.predictions.get)
    direction_payload = {
        "direction": direction_name,
        "probability_up": direction.predictions["up"],
        "probability_down": direction.predictions["down"],
        "probability_flat": direction.predictions["flat"],
        "confidence": direction.predictions[direction_name],
    }
    oof_messages = [
        messages[0],
        messages[1].model_copy(update={"payload": regime_payload, "model_ref": regime.model_ref}),
        messages[2].model_copy(update={"payload": direction_payload, "model_ref": direction.model_ref}),
    ]
    try:
        feature = assemble_meta_feature_row(oof_messages, market=market)
    except ValueError as exc:
        raise MetaEvidenceError(f"OOF-derived feature row is invalid: {exc}") from exc

    evidence = OOFRowEvidence(
        fold_id=direction.fold_id,
        source_run_id=direction.source_run_id,
        model_refs={
            "technical": technical.model_ref,
            "direction": direction.model_ref,
            "regime": regime.model_ref,
        },
        model_artifact_sha256={
            "direction": direction.model_artifact_sha256,
            "regime": regime.model_artifact_sha256,
        },
        agent_message_sha256={"technical": technical_hash},
        trained_until={
            "technical": technical_trained_until,
            "direction": direction.trained_until,
            "regime": regime.trained_until,
        },
        prediction_as_of={
            "technical": row["as_of"],
            "direction": direction.prediction_as_of,
            "regime": regime.prediction_as_of,
        },
        prediction_generated_at={
            "technical": technical.created_at,
            "direction": direction.prediction_generated_at,
            "regime": regime.prediction_generated_at,
        },
    )
    return feature, evidence
