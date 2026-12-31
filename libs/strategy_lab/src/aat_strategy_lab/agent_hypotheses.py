"""Point-in-time bridge from specialist agent messages to strategy hypotheses.

This module only creates deterministic, traceable hypotheses. It does not generate
strategy code, run experiments, access market data, or invoke the backtest engine.
"""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Any

from aat_core.config.constants import AgentName, AgentStatus
from aat_core.contracts.agent import AgentMessage

from aat_strategy_lab.alpha_discovery import AlphaHypothesis
from aat_strategy_lab.blocks import ALLOWED_ASSET_CLASSES


_DIRECTIONAL_THRESHOLD = 0.60
_MIN_SESSION_ADR_SAMPLES = 5
_CONTEXT_AGENTS = {
    AgentName.MACRO.value,
    AgentName.NEWS.value,
    AgentName.SENTIMENT.value,
    AgentName.EVENT_RISK.value,
    AgentName.CORRELATION.value,
    AgentName.FUNDAMENTAL.value,
}


def _utc(value: datetime, field: str) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{field} must be timezone-aware")
    return value.astimezone(UTC)


def _lineage_record(message: AgentMessage) -> dict[str, Any]:
    return {
        "message_id": str(message.message_id),
        "agent": message.agent.value,
        "agent_version": message.agent_version,
        "as_of": _utc(message.as_of, "message.as_of").isoformat(),
        "model_ref": message.model_ref,
        "input_release_ids": sorted(str(item) for item in message.input_refs.release_ids),
        "input_data_versions": sorted(message.input_refs.data_versions),
        "evidence_refs": [
            {
                "kind": item.kind,
                "ref": item.ref,
                "published_at": (
                    _utc(item.published_at, "evidence.published_at").isoformat()
                    if item.published_at is not None
                    else None
                ),
            }
            for item in message.evidence
        ],
    }


def _probability(payload: dict[str, Any], key: str) -> float | None:
    value = payload.get(key)
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    result = float(value)
    return result if math.isfinite(result) and 0.0 <= result <= 1.0 else None


def _direction_model(payload: dict[str, Any]) -> str | None:
    probability_keys = ("probability_up", "probability_down", "probability_flat")
    values = {key: _probability(payload, key) for key in probability_keys}
    if any(value is None for value in values.values()):
        return None
    if abs(sum(value for value in values.values() if value is not None) - 1.0) > 1e-5:
        return None
    direction = str(payload.get("direction", ""))
    expected_key = {
        "up": "probability_up",
        "down": "probability_down",
        "flat": "probability_flat",
    }.get(direction)
    if expected_key is None:
        return None
    confidence = _probability(payload, "confidence")
    selected = values[expected_key]
    if confidence is None or selected is None or selected < _DIRECTIONAL_THRESHOLD:
        return None
    if abs(confidence - selected) > 1e-5:
        return None
    return direction


def generate_agent_hypotheses(
    messages: Iterable[AgentMessage],
    *,
    instrument: str,
    asset_class: str,
    timeframe: str,
    decision_as_of: datetime,
) -> list[AlphaHypothesis]:
    """Create deterministic hypotheses from one graph run, preserving PIT lineage.

    Only successful messages from one graph run are eligible. News, macro,
    sentiment, event-risk and correlation remain contextual evidence; they
    never independently create a directional hypothesis.
    """
    if not instrument.strip():
        raise ValueError("instrument must be non-empty")
    if asset_class not in ALLOWED_ASSET_CLASSES:
        raise ValueError(f"unsupported asset_class: {asset_class}")
    if not timeframe.strip():
        raise ValueError("timeframe must be non-empty")
    cutoff = _utc(decision_as_of, "decision_as_of")
    supplied = list(messages)
    if not supplied:
        return []

    graph_ids = {message.graph_run_id for message in supplied}
    if len(graph_ids) != 1:
        raise ValueError("all agent messages must belong to one graph_run_id")

    by_agent: dict[str, AgentMessage] = {}
    for message in supplied:
        agent_name = message.agent.value
        if agent_name in by_agent:
            raise ValueError(f"duplicate agent message for {agent_name}")
        by_agent[agent_name] = message
        message_as_of = _utc(message.as_of, "message.as_of")
        refs_as_of = _utc(message.input_refs.as_of, "input_refs.as_of")
        if message_as_of != refs_as_of:
            raise ValueError(f"inconsistent as_of for {agent_name}")
        if message_as_of > cutoff:
            raise ValueError(f"future agent message is not eligible: {agent_name}")
        for evidence in message.evidence:
            if evidence.published_at is not None:
                published_at = _utc(evidence.published_at, "evidence.published_at")
                if published_at > message_as_of or published_at > cutoff:
                    raise ValueError(f"future evidence is not eligible: {agent_name}")

    message_times = {_utc(message.as_of, "message.as_of") for message in supplied}
    if len(message_times) != 1:
        raise ValueError("all agent messages must share one as_of timestamp")

    eligible = {
        name: message for name, message in by_agent.items() if message.status is AgentStatus.OK
    }
    if not eligible:
        return []

    run_id = str(next(iter(graph_ids)))
    graph_as_of = min(_utc(message.as_of, "message.as_of") for message in eligible.values())
    context_sources = [
        _lineage_record(eligible[name]) for name in sorted(_CONTEXT_AGENTS.intersection(eligible))
    ]

    def build(
        family: str,
        rationale: str,
        score: float,
        source_names: list[str],
        signals: dict[str, Any],
    ) -> AlphaHypothesis:
        records = [_lineage_record(eligible[name]) for name in sorted(set(source_names)) if name in eligible]
        evidence = {
            "instrument": instrument,
            "asset_class": asset_class,
            "timeframe": timeframe,
            "graph_run_id": run_id,
            "as_of": graph_as_of.isoformat(),
            "decision_sources": records,
            "context_sources": context_sources,
            "signals": signals,
            "directional_context_only_agents": sorted(_CONTEXT_AGENTS),
        }
        identity = {
            "family": family,
            "instrument": instrument,
            "asset_class": asset_class,
            "timeframe": timeframe,
            "as_of": graph_as_of.isoformat(),
            "source_message_ids": [item["message_id"] for item in records],
        }
        hypothesis_id = hashlib.sha256(
            json.dumps(identity, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()[:16]
        return AlphaHypothesis(
            hypothesis_id=f"agent_{hypothesis_id}",
            family=family,
            rationale=rationale,
            evidence=evidence,
            score=round(min(1.0, max(0.0, score)), 6),
        )

    hypotheses: list[AlphaHypothesis] = []
    technical = eligible.get(AgentName.TECHNICAL.value)
    regime = eligible.get(AgentName.MARKET_REGIME.value)
    direction_model = eligible.get(AgentName.DIRECTION_MODEL.value)

    technical_direction = (
        str(technical.payload.get("trend_direction", "")) if technical is not None else ""
    )
    if technical_direction not in {"up", "down"}:
        technical_direction = ""
    regime_name = str(regime.payload.get("regime", "")) if regime is not None else ""
    regime_direction = {"bull": "up", "bear": "down"}.get(regime_name)
    model_direction = (
        _direction_model(direction_model.payload) if direction_model is not None else None
    )

    directional_support: list[str] = []
    directions = [value for value in (technical_direction, regime_direction, model_direction) if value]
    if directions and len(set(directions)) == 1:
        direction = directions[0]
        if technical_direction == direction:
            directional_support.append(AgentName.TECHNICAL.value)
        if regime_direction == direction:
            directional_support.append(AgentName.MARKET_REGIME.value)
        if model_direction == direction:
            directional_support.append(AgentName.DIRECTION_MODEL.value)
        if len(directional_support) >= 2:
            confidences = [eligible[name].confidence for name in directional_support]
            hypotheses.append(
                build(
                    "trend_following",
                    f"Independent technical, regime and/or calibrated model evidence agrees on {direction}.",
                    sum(confidences) / len(confidences),
                    directional_support,
                    {"direction": direction, "supporting_agents": directional_support},
                )
            )

    price_action = eligible.get(AgentName.PRICE_ACTION.value)
    if price_action is not None:
        payload = price_action.payload
        structure = payload.get("structure")
        structure = structure if isinstance(structure, dict) else {}
        structure_direction = {"bullish": "up", "bearish": "down"}.get(
            str(structure.get("trend", ""))
        )
        higher_alignment = payload.get("higher_timeframe_alignment")
        latest_break = payload.get("latest_break")
        latest_break = latest_break if isinstance(latest_break, dict) else {}
        break_direction = {"bullish": "up", "bearish": "down"}.get(
            str(latest_break.get("direction", ""))
        )
        corroborating = [
            name
            for name, candidate_direction in (
                (AgentName.TECHNICAL.value, technical_direction),
                (AgentName.MARKET_REGIME.value, regime_direction),
                (AgentName.DIRECTION_MODEL.value, model_direction),
            )
            if candidate_direction and candidate_direction == (break_direction or structure_direction)
        ]
        confirmed_structure = bool(structure.get("structure_confirmed")) and structure_direction is not None
        confirmed_break = bool(latest_break) and break_direction is not None
        if (confirmed_structure or confirmed_break) and corroborating:
            family = "price_action_structure"
            signals = {
                "structure_trend": structure.get("trend"),
                "latest_break_type": latest_break.get("type"),
                "latest_break_direction": latest_break.get("direction"),
                "higher_timeframe_alignment": higher_alignment,
                "corroborating_agents": corroborating,
            }
            score = 0.55 + (0.1 if higher_alignment == "aligned" else 0.0)
            hypotheses.append(
                build(
                    family,
                    "Causally confirmed price structure is corroborated by an independent directional agent.",
                    score,
                    [AgentName.PRICE_ACTION.value, *corroborating],
                    signals,
                )
            )

    session = eligible.get(AgentName.SESSION.value)
    if session is not None:
        payload = session.payload
        active_sessions = payload.get("active_sessions")
        active_sessions = active_sessions if isinstance(active_sessions, list) else []
        adr_samples = payload.get("adr_samples")
        adr_fraction = payload.get("adr_consumed_fraction")
        if (
            active_sessions
            and isinstance(adr_samples, int)
            and not isinstance(adr_samples, bool)
            and adr_samples >= _MIN_SESSION_ADR_SAMPLES
            and isinstance(adr_fraction, int | float)
            and not isinstance(adr_fraction, bool)
            and math.isfinite(float(adr_fraction))
            and 0.0 <= float(adr_fraction) <= 0.85
        ):
            hypotheses.append(
                build(
                    "session_adr",
                    "An active trading session has sufficient completed-day ADR history and remaining range.",
                    0.5,
                    [AgentName.SESSION.value],
                    {
                        "active_sessions": sorted(str(item) for item in active_sessions),
                        "adr_samples": adr_samples,
                        "adr_consumed_fraction": float(adr_fraction),
                    },
                )
            )

    return sorted(hypotheses, key=lambda item: (-item.score, item.hypothesis_id))
