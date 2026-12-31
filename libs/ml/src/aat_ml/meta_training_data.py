"""Append-only persistence for point-in-time MetaLearner training snapshots.

Rows are assembled from persisted specialist AgentMessages and explicit,
timestamped source references. Labels are intentionally nullable until a
separate, leakage-safe outcome-labeling process can establish their horizon.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from aat_core.config.constants import AgentName, AgentStatus
from aat_core.contracts.agent import AgentMessage
from sqlalchemy import Engine, text

from aat_ml.meta_features import MetaMarketContext, assemble_meta_feature_row

_REQUIRED_SOURCE_KEYS = ("volatility", "liquidity", "spread", "transaction_cost")


class MetaTrainingDataError(ValueError):
    """Raised when a training snapshot lacks valid point-in-time provenance."""


@dataclass(frozen=True)
class PersistedMetaTrainingRow:
    row_id: str
    graph_run_id: str
    instrument_id: str
    instrument: str
    asset_class: str
    timeframe: str
    as_of: datetime
    snapshot_sha256: str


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


def load_persisted_meta_agent_messages(
    engine: Engine,
    *,
    graph_run_id: str,
    instrument_id: str,
    timeframe: str,
    as_of: datetime,
) -> list[AgentMessage]:
    """Load complete, successful, point-in-time base-agent envelopes for one graph run.

    Legacy intel.agent_runs rows have no complete envelope and are deliberately
    excluded. The query requires an exact graph/instrument/timeframe/timestamp
    match and never reconstructs missing fields from partial columns.
    """
    required = (
        AgentName.TECHNICAL.value,
        AgentName.MARKET_REGIME.value,
        AgentName.DIRECTION_MODEL.value,
    )
    try:
        UUID(graph_run_id)
        UUID(instrument_id)
    except ValueError as exc:
        raise MetaTrainingDataError("graph_run_id and instrument_id must be UUIDs") from exc
    if as_of.tzinfo is None or as_of.utcoffset() is None:
        raise MetaTrainingDataError("as_of must be timezone-aware")

    with engine.connect() as conn:
        rows = (
            conn.execute(
                text(
                    """
                    SELECT a.agent, a.message_envelope
                    FROM intel.agent_runs AS a
                    JOIN intel.graph_runs AS g ON g.graph_run_id = a.graph_run_id
                    WHERE a.graph_run_id = :graph_run_id
                      AND g.instrument_id = :instrument_id
                      AND g.timeframe = :timeframe
                      AND g.as_of = :as_of
                      AND g.status = 'ok'
                      AND a.as_of = :as_of
                      AND a.status = 'ok'
                      AND a.agent IN (:technical, :regime, :direction)
                    ORDER BY a.agent
                    """
                ),
                {
                    "graph_run_id": graph_run_id,
                    "instrument_id": instrument_id,
                    "timeframe": timeframe,
                    "as_of": as_of,
                    "technical": required[0],
                    "regime": required[1],
                    "direction": required[2],
                },
            )
            .mappings()
            .all()
        )

    by_agent: dict[str, AgentMessage] = {}
    for row in rows:
        agent_name = str(row["agent"])
        envelope = row["message_envelope"]
        if envelope is None:
            continue
        if agent_name in by_agent:
            raise MetaTrainingDataError(f"duplicate persisted message for {agent_name}")
        try:
            message = AgentMessage.model_validate(envelope)
        except Exception as exc:
            raise MetaTrainingDataError(f"invalid persisted AgentMessage envelope for {agent_name}") from exc
        if message.agent.value != agent_name:
            raise MetaTrainingDataError("persisted AgentMessage agent does not match its database row")
        if message.graph_run_id != UUID(graph_run_id) or message.as_of != as_of:
            raise MetaTrainingDataError("persisted AgentMessage does not match requested graph snapshot")
        if message.status is not AgentStatus.OK:
            raise MetaTrainingDataError("persisted base-agent message is not successful")
        by_agent[agent_name] = message

    missing = [name for name in required if name not in by_agent]
    if missing:
        raise MetaTrainingDataError(
            "complete point-in-time AgentMessage envelopes unavailable for: " + ", ".join(missing)
        )
    return [by_agent[name] for name in required]


def persist_meta_training_snapshot(
    engine: Engine,
    *,
    messages: list[AgentMessage],
    market: MetaMarketContext,
    source_refs: dict[str, str],
) -> PersistedMetaTrainingRow:
    """Persist one immutable graph snapshot; identical retries are idempotent.

    Every feature input must point to a source observation or version. This
    function does not infer liquidity from bar volume and never supplies costs.
    """
    missing = [key for key in _REQUIRED_SOURCE_KEYS if not str(source_refs.get(key, "")).strip()]
    if missing:
        raise MetaTrainingDataError("missing point-in-time source references: " + ", ".join(missing))

    feature = assemble_meta_feature_row(messages, market=market)
    if feature.timestamp is None:
        raise MetaTrainingDataError("assembled feature row has no decision timestamp")
    graph_ids = {str(message.graph_run_id) for message in messages}
    if len(graph_ids) != 1:
        raise MetaTrainingDataError("messages must belong to exactly one graph run")
    graph_run_id = next(iter(graph_ids))
    try:
        UUID(graph_run_id)
        instrument_id = str(UUID(market.instrument_id))
    except ValueError as exc:
        raise MetaTrainingDataError("graph_run_id and instrument_id must be UUIDs") from exc

    message_payloads = [message.model_dump(mode="json") for message in messages]
    feature_payload = asdict(feature)
    market_payload = asdict(market)
    snapshot = {
        "graph_run_id": graph_run_id,
        "instrument_id": instrument_id,
        "timeframe": market.timeframe,
        "messages": message_payloads,
        "market": market_payload,
        "features": feature_payload,
        "source_refs": source_refs,
    }
    snapshot_json = _canonical_json(snapshot)
    digest = hashlib.sha256(snapshot_json.encode("utf-8")).hexdigest()

    params = {
        "graph_run_id": graph_run_id,
        "instrument_id": instrument_id,
        "instrument": market.instrument,
        "asset_class": market.asset_class,
        "timeframe": market.timeframe,
        "as_of": feature.timestamp,
        "agent_messages": _canonical_json(message_payloads),
        "market_context": _canonical_json(market_payload),
        "feature_row": _canonical_json(feature_payload),
        "source_refs": _canonical_json(source_refs),
        "snapshot_sha256": digest,
    }
    with engine.begin() as conn:
        inserted = conn.execute(
            text(
                """
                INSERT INTO ml.meta_training_rows (
                  graph_run_id, instrument_id, instrument, asset_class, timeframe, as_of,
                  agent_messages, market_context, feature_row, source_refs, snapshot_sha256
                ) VALUES (
                  :graph_run_id, :instrument_id, :instrument, :asset_class, :timeframe, :as_of,
                  CAST(:agent_messages AS jsonb), CAST(:market_context AS jsonb),
                  CAST(:feature_row AS jsonb), CAST(:source_refs AS jsonb), :snapshot_sha256
                )
                ON CONFLICT (graph_run_id, instrument_id, timeframe) DO NOTHING
                RETURNING row_id
                """
            ),
            params,
        ).scalar_one_or_none()
        if inserted is None:
            existing = (
                conn.execute(
                    text(
                        """
                        SELECT row_id, snapshot_sha256 FROM ml.meta_training_rows
                        WHERE graph_run_id = :graph_run_id AND instrument_id = :instrument_id
                          AND timeframe = :timeframe
                        """
                    ),
                    params,
                )
                .mappings()
                .one()
            )
            if existing["snapshot_sha256"] != digest:
                raise MetaTrainingDataError(
                    "graph snapshot already exists with different content; immutable row was not overwritten"
                )
            row_id = str(existing["row_id"])
        else:
            row_id = str(inserted)

    return PersistedMetaTrainingRow(
        row_id=row_id,
        graph_run_id=graph_run_id,
        instrument_id=instrument_id,
        instrument=market.instrument,
        asset_class=market.asset_class,
        timeframe=market.timeframe,
        as_of=feature.timestamp,
        snapshot_sha256=digest,
    )
