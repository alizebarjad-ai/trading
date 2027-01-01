"""Build auditable, non-tradable strategy candidates from analysis-agent evidence.

This is deliberately upstream of StrategySignal aggregation: session patterns do
not carry a calibrated strategy win probability, net expected value or expiry
policy. The candidate layer must preserve that uncertainty rather than invent
economics or grant execution authority.
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

EXECUTION_BLOCKERS = (
    "strategy_probability_not_validated",
    "net_expected_value_not_calibrated",
    "signal_expiry_policy_not_defined",
    "backtest_validation_deferred",
)


@dataclass(frozen=True)
class StrategyCandidate:
    candidate_id: str
    strategy_family: str
    instrument_id: str
    symbol: str
    venue: str
    asset_class: str
    timeframe: str
    direction: str
    signal_ts: datetime
    data_ts: datetime
    reference_price: Decimal
    reference_level: Decimal
    stop_price: Decimal
    take_profit_price: Decimal
    stop_distance: Decimal
    take_profit_distance: Decimal
    adr_consumed_fraction: float | None
    rationale: str
    supporting_evidence: tuple[str, ...]
    conflicting_evidence: tuple[str, ...]
    execution_blockers: tuple[str, ...] = EXECUTION_BLOCKERS

    def as_dict(self) -> dict[str, Any]:
        return {
            "candidate_id": self.candidate_id,
            "strategy_family": self.strategy_family,
            "instrument_id": self.instrument_id,
            "symbol": self.symbol,
            "venue": self.venue,
            "asset_class": self.asset_class,
            "timeframe": self.timeframe,
            "direction": self.direction,
            "signal_ts": self.signal_ts.isoformat(),
            "data_ts": self.data_ts.isoformat(),
            "reference_price": str(self.reference_price),
            "reference_level": str(self.reference_level),
            "stop_price": str(self.stop_price),
            "take_profit_price": str(self.take_profit_price),
            "stop_distance": str(self.stop_distance),
            "take_profit_distance": str(self.take_profit_distance),
            "adr_consumed_fraction": self.adr_consumed_fraction,
            "rationale": self.rationale,
            "supporting_evidence": list(self.supporting_evidence),
            "conflicting_evidence": list(self.conflicting_evidence),
            "execution_allowed": False,
            "execution_blockers": list(self.execution_blockers),
            "economics_status": "uncalibrated",
            "probability": None,
            "expected_value": None,
            "expires_at": None,
        }


@dataclass(frozen=True)
class CandidateRejection:
    strategy_family: str
    reason: str

    def as_dict(self) -> dict[str, str]:
        return {"strategy_family": self.strategy_family, "reason": self.reason}


@dataclass(frozen=True)
class StrategyCandidateBatch:
    status: str
    candidates: tuple[StrategyCandidate, ...]
    rejected: tuple[CandidateRejection, ...]
    reason: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "candidate_count": len(self.candidates),
            "candidates": [candidate.as_dict() for candidate in self.candidates],
            "rejected": [item.as_dict() for item in self.rejected],
            "execution_allowed": False,
            "reason": self.reason,
        }


def _utc(value: Any, field: str) -> datetime:
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError(f"{field} must be ISO-8601") from exc
    else:
        raise ValueError(f"{field} must be a timezone-aware datetime")
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError(f"{field} must be timezone-aware")
    return parsed.astimezone(UTC)


def _decimal(value: Any, field: str) -> Decimal:
    if isinstance(value, bool):
        raise ValueError(f"{field} must be a finite positive decimal")
    try:
        result = value if isinstance(value, Decimal) else Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValueError(f"{field} must be a finite positive decimal") from exc
    if not result.is_finite() or result <= 0:
        raise ValueError(f"{field} must be a finite positive decimal")
    return result


def _price_action_evidence(message: Any, direction: str) -> tuple[tuple[str, ...], tuple[str, ...]]:
    if message is None or getattr(getattr(message, "status", None), "value", None) != "ok":
        return (), ()
    payload = getattr(message, "payload", {})
    supporting: list[str] = []
    conflicting: list[str] = []
    latest_break = payload.get("latest_break")
    if isinstance(latest_break, dict):
        break_direction = latest_break.get("direction")
        expected = "bullish" if direction == "long" else "bearish"
        code = str(latest_break.get("type") or "structure_break")
        if break_direction == expected:
            supporting.append(f"price_action:{code}")
        elif break_direction in {"bullish", "bearish"}:
            conflicting.append(f"price_action_opposes:{code}")
    if payload.get("multi_timeframe_alignment") == "conflict":
        conflicting.append("price_action:multi_timeframe_conflict")
    return tuple(sorted(set(supporting))), tuple(sorted(set(conflicting)))


def build_session_candidates(
    *,
    session_message: Any,
    price_action_message: Any,
    instrument_id: str,
    symbol: str,
    venue: str | None,
    asset_class: str | None,
    timeframe: str,
    as_of: datetime,
) -> StrategyCandidateBatch:
    """Convert session research candidates into auditable, non-executable records."""
    if (
        not instrument_id.strip()
        or not symbol.strip()
        or venue is None
        or not venue.strip()
        or asset_class is None
        or not asset_class.strip()
        or not timeframe.strip()
    ):
        return StrategyCandidateBatch(
            status="blocked",
            candidates=(),
            rejected=(),
            reason="explicit instrument_id, symbol, venue, asset_class and timeframe are required",
        )
    as_of_utc = _utc(as_of, "as_of")
    if session_message is None or getattr(getattr(session_message, "status", None), "value", None) != "ok":
        return StrategyCandidateBatch(
            status="blocked",
            candidates=(),
            rejected=(),
            reason="session agent is not OK; no strategy candidate may be inferred",
        )

    payload = getattr(session_message, "payload", {})
    session = payload.get("strategy_candidates")
    if not isinstance(session, dict) or session.get("available") is not True:
        return StrategyCandidateBatch(
            status="blocked",
            candidates=(),
            rejected=(),
            reason=str(session.get("reason", "session strategy evaluation unavailable"))
            if isinstance(session, dict)
            else "session strategy payload is missing",
        )
    provenance = session.get("provenance")
    if not isinstance(provenance, dict) or provenance.get("closed_bars_only") is not True:
        return StrategyCandidateBatch(
            status="blocked",
            candidates=(),
            rejected=(),
            reason="session candidate provenance does not prove closed-bar-only analysis",
        )
    if (
        provenance.get("future_bars_excluded") is not True
        or provenance.get("execution_authority") is not False
    ):
        return StrategyCandidateBatch(
            status="blocked",
            candidates=(),
            rejected=(),
            reason="session candidate provenance is incomplete or grants unexpected authority",
        )

    if session.get("reference_price_semantics") != "latest_closed_bar_close":
        return StrategyCandidateBatch(
            status="blocked",
            candidates=(),
            rejected=(),
            reason="session reference price is not identified as the latest closed-bar close",
        )
    try:
        reference_price = _decimal(session.get("reference_price"), "reference_price")
        data_ts = _utc(session.get("last_bar_at"), "last_bar_at")
    except ValueError as exc:
        return StrategyCandidateBatch(
            status="blocked",
            candidates=(),
            rejected=(),
            reason=f"session market snapshot is invalid: {exc}",
        )
    if data_ts > as_of_utc:
        return StrategyCandidateBatch(
            status="blocked",
            candidates=(),
            rejected=(),
            reason="session market snapshot is from the future",
        )

    raw_signals = session.get("signals")
    if not isinstance(raw_signals, list):
        return StrategyCandidateBatch(
            status="blocked",
            candidates=(),
            rejected=(),
            reason="session signals must be a list",
        )
    if not raw_signals:
        return StrategyCandidateBatch(
            status="empty", candidates=(), rejected=(), reason="no session pattern matched"
        )

    candidates: list[StrategyCandidate] = []
    rejected: list[CandidateRejection] = []
    pa_message = price_action_message
    for raw in raw_signals:
        family = str(raw.get("pattern", "unknown")) if isinstance(raw, dict) else "unknown"
        try:
            if not isinstance(raw, dict):
                raise ValueError("candidate must be an object")
            direction = raw.get("direction")
            if direction not in {"long", "short"}:
                raise ValueError("direction must be long or short")
            signal_ts = _utc(raw.get("signal_at"), "signal_at")
            if signal_ts > as_of_utc or signal_ts > data_ts:
                raise ValueError("candidate signal timestamp is later than visible market data")
            if signal_ts != data_ts:
                raise ValueError("session candidate timestamp does not match its source bar")
            reference_level = _decimal(raw.get("reference_level"), "reference_level")
            stop_distance = _decimal(raw.get("stop_distance"), "stop_distance")
            take_profit_distance = _decimal(raw.get("take_profit_distance"), "take_profit_distance")
            rationale = raw.get("rationale")
            if not isinstance(rationale, str) or not rationale.strip():
                raise ValueError("rationale is required")
            adr_raw = raw.get("adr_consumed_fraction")
            adr_consumed = None if adr_raw is None else float(adr_raw)
            if adr_consumed is not None and (not math.isfinite(adr_consumed) or adr_consumed < 0):
                raise ValueError("adr_consumed_fraction must be finite and non-negative")
            stop_price = (
                reference_price - stop_distance if direction == "long" else reference_price + stop_distance
            )
            take_profit_price = (
                reference_price + take_profit_distance
                if direction == "long"
                else reference_price - take_profit_distance
            )
            if stop_price <= 0 or take_profit_price <= 0:
                raise ValueError("candidate protective levels must be positive")

            supporting, conflicting = _price_action_evidence(pa_message, direction)
            evidence_refs = []
            for evidence in getattr(session_message, "evidence", ()):
                kind = getattr(evidence, "kind", None)
                ref = getattr(evidence, "ref", None)
                if kind and ref:
                    evidence_refs.append(f"{kind}:{ref}")
            supporting = tuple(sorted(set(supporting) | set(evidence_refs)))
            identity_material = {
                "instrument_id": instrument_id,
                "symbol": symbol,
                "venue": venue.lower(),
                "asset_class": asset_class.lower(),
                "timeframe": timeframe,
                "family": family,
                "direction": direction,
                "signal_ts": signal_ts.isoformat(),
                "data_ts": data_ts.isoformat(),
                "reference_price": str(reference_price),
                "reference_level": str(reference_level),
                "stop_distance": str(stop_distance),
                "take_profit_distance": str(take_profit_distance),
            }
            candidate_id = hashlib.sha256(
                json.dumps(identity_material, sort_keys=True, separators=(",", ":")).encode("utf-8")
            ).hexdigest()
            candidates.append(
                StrategyCandidate(
                    candidate_id=candidate_id,
                    strategy_family=family,
                    instrument_id=instrument_id,
                    symbol=symbol,
                    venue=venue.lower(),
                    asset_class=asset_class.lower(),
                    timeframe=timeframe,
                    direction=direction,
                    signal_ts=signal_ts,
                    data_ts=data_ts,
                    reference_price=reference_price,
                    reference_level=reference_level,
                    stop_price=stop_price,
                    take_profit_price=take_profit_price,
                    stop_distance=stop_distance,
                    take_profit_distance=take_profit_distance,
                    adr_consumed_fraction=adr_consumed,
                    rationale=rationale,
                    supporting_evidence=supporting,
                    conflicting_evidence=conflicting,
                )
            )
        except (ValueError, TypeError, InvalidOperation) as exc:
            rejected.append(CandidateRejection(strategy_family=family, reason=str(exc)))

    status = "ready" if candidates else "empty"
    reason = None if candidates else "all session candidates were rejected"
    return StrategyCandidateBatch(
        status=status,
        candidates=tuple(sorted(candidates, key=lambda item: (item.strategy_family, item.candidate_id))),
        rejected=tuple(rejected),
        reason=reason,
    )
