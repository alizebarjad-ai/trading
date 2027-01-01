"""Online analytical invocation of registered strategy families; never simulates trades."""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Literal

from aat_data.canonical import Bar

from aat_strategy_runtime.blocks import SESSION_CONTEXT_FAMILIES
from aat_strategy_runtime.generator import StrategySpec, generate_strategy_code
from aat_strategy_runtime.registry import StrategyMarketProfile, discover_strategy_families
from aat_strategy_runtime.sandbox import SandboxError, run_strategy_sequence

GENERATOR_VERSION = "strategy_generator:v1"
RUNTIME_VERSION = "strategy_runtime:v1"
MAX_HISTORY_BARS = 5000
EXECUTION_BLOCKERS = (
    "strategy_probability_not_validated",
    "net_expected_value_not_calibrated",
    "cost_liquidity_context_not_verified",
    "signal_expiry_policy_not_defined",
    "backtest_validation_deferred",
)


@dataclass(frozen=True)
class StrategyRuntimeCandidate:
    candidate_id: str
    strategy_family: str
    strategy_version: str
    template: str
    parameters: dict[str, int | float]
    parameters_sha256: str
    instrument_id: str
    symbol: str
    venue: str
    asset_class: str
    timeframe: str
    direction: str
    signal_ts: datetime
    data_ts: datetime
    as_of: datetime
    reference_price: Decimal
    stop_price: Decimal
    take_profit_price: Decimal
    stop_distance: Decimal
    take_profit_distance: Decimal
    rationale_code: str
    data_snapshot_hash: str
    source_refs: tuple[dict[str, Any], ...]
    execution_blockers: tuple[str, ...] = EXECUTION_BLOCKERS

    def as_dict(self) -> dict[str, Any]:
        return {
            "candidate_id": self.candidate_id,
            "strategy_family": self.strategy_family,
            "strategy_version": self.strategy_version,
            "template": self.template,
            "parameters": self.parameters,
            "parameters_sha256": self.parameters_sha256,
            "instrument_id": self.instrument_id,
            "symbol": self.symbol,
            "venue": self.venue,
            "asset_class": self.asset_class,
            "timeframe": self.timeframe,
            "direction": self.direction,
            "signal_ts": self.signal_ts.isoformat(),
            "data_ts": self.data_ts.isoformat(),
            "as_of": self.as_of.isoformat(),
            "reference_price": str(self.reference_price),
            "stop_price": str(self.stop_price),
            "take_profit_price": str(self.take_profit_price),
            "stop_distance": str(self.stop_distance),
            "take_profit_distance": str(self.take_profit_distance),
            "rationale_code": self.rationale_code,
            "data_snapshot_hash": self.data_snapshot_hash,
            "source_refs": [
                {
                    key: value.isoformat() if isinstance(value, datetime) else value
                    for key, value in item.items()
                }
                for item in self.source_refs
            ],
            "execution_allowed": False,
            "execution_blockers": list(self.execution_blockers),
            "probability": None,
            "expected_value": None,
            "expires_at": None,
        }


@dataclass(frozen=True)
class StrategyFamilyResult:
    family: str
    status: Literal["candidate", "no_signal", "not_applicable", "unavailable_context", "error"]
    candidate_id: str | None = None
    reason: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "family": self.family,
            "status": self.status,
            "candidate_id": self.candidate_id,
            "reason": self.reason,
        }


@dataclass(frozen=True)
class StrategyRuntimeBatch:
    status: Literal["ready", "degraded", "blocked"]
    runtime_version: str
    instrument_id: str
    symbol: str
    venue: str
    asset_class: str
    timeframe: str
    as_of: datetime
    data_ts: datetime | None
    data_snapshot_hash: str | None
    discovered_count: int
    candidates: tuple[StrategyRuntimeCandidate, ...]
    family_results: tuple[StrategyFamilyResult, ...]
    excluded_families: tuple[str, ...] = ()
    reason: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "runtime_version": self.runtime_version,
            "instrument_id": self.instrument_id,
            "symbol": self.symbol,
            "venue": self.venue,
            "asset_class": self.asset_class,
            "timeframe": self.timeframe,
            "as_of": self.as_of.isoformat(),
            "data_ts": self.data_ts.isoformat() if self.data_ts is not None else None,
            "data_snapshot_hash": self.data_snapshot_hash,
            "discovered_count": self.discovered_count,
            "candidate_count": len(self.candidates),
            "candidates": [item.as_dict() for item in self.candidates],
            "family_results": [item.as_dict() for item in self.family_results],
            "excluded_families": list(self.excluded_families),
            "execution_allowed": False,
            "reason": self.reason,
        }


def _utc(value: datetime, field: str) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{field} must be timezone-aware")
    return value.astimezone(UTC)


def _decimal(value: Any, field: str) -> Decimal:
    if isinstance(value, bool):
        raise ValueError(f"{field} must be a positive finite number")
    try:
        result = value if isinstance(value, Decimal) else Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValueError(f"{field} must be a positive finite number") from exc
    if not result.is_finite() or result <= 0:
        raise ValueError(f"{field} must be a positive finite number")
    return result


def _parse_aware(value: Any, field: str) -> datetime:
    if isinstance(value, datetime):
        return _utc(value, field)
    if isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError(f"{field} must be ISO-8601") from exc
        return _utc(parsed, field)
    raise ValueError(f"{field} must be timezone-aware")


def _source_refs_valid(source_refs: tuple[dict[str, Any], ...], as_of: datetime) -> bool:
    if not source_refs:
        return False
    total_rows = 0
    for item in source_refs:
        if not isinstance(item, dict):
            return False
        if not all(
            item.get(key) for key in ("source", "ingest_run_id", "first_ts", "last_ts", "received_at")
        ):
            return False
        try:
            first = _parse_aware(item["first_ts"], "source.first_ts")
            last = _parse_aware(item["last_ts"], "source.last_ts")
            received = _parse_aware(item["received_at"], "source.received_at")
        except (TypeError, ValueError):
            return False
        row_count = item.get("row_count")
        if type(row_count) is not int or row_count < 1:
            return False
        total_rows += row_count
        if first > last or last > as_of or received > as_of:
            return False
    return total_rows > 0


def _session_context_valid(
    context: dict[str, Any] | None,
    *,
    as_of: datetime,
    data_ts: datetime,
) -> bool:
    if not isinstance(context, dict):
        return False
    provenance = context.get("provenance")
    if not isinstance(provenance, dict) or provenance.get("future_bars_excluded") is not True:
        return False
    if provenance.get("bar_timestamp_semantics") != "candle_close_time":
        return False
    try:
        context_as_of = _parse_aware(context["as_of"], "session.as_of")
        context_data_ts = _parse_aware(context["last_bar_at"], "session.last_bar_at")
    except (KeyError, TypeError, ValueError):
        return False
    return context_as_of == as_of and context_data_ts == data_ts and context_data_ts <= context_as_of


def _session_family_context_status(
    family: str,
    context: dict[str, Any],
) -> Literal["ready", "not_applicable", "unavailable_context"]:
    active = context.get("active_sessions")
    levels = context.get("session_levels")
    previous = context.get("previous_day")
    if not isinstance(active, list) or not isinstance(levels, dict):
        return "unavailable_context"

    def has_level(session: str, key: str) -> bool:
        section = levels.get(session)
        value = section.get(key) if isinstance(section, dict) else None
        return (
            isinstance(value, int | float)
            and not isinstance(value, bool)
            and math.isfinite(float(value))
        )

    def valid_number(key: str, *, positive: bool = False) -> bool:
        value = context.get(key)
        return (
            isinstance(value, int | float)
            and not isinstance(value, bool)
            and math.isfinite(float(value))
            and (not positive or float(value) > 0)
        )

    if family == "asia_range_breakout":
        if "london" not in active or "new_york" in active:
            return "not_applicable"
        if not (
            has_level("asia", "high")
            and has_level("asia", "low")
            and valid_number("adr", positive=True)
        ):
            return "unavailable_context"
        return "ready"
    if family == "session_adr":
        london_active = "london" in active and "new_york" not in active
        new_york_active = "new_york" in active
        if not london_active and not new_york_active:
            return "not_applicable"
        if not (
            valid_number("adr", positive=True)
            and valid_number("adr_consumed_fraction")
        ):
            return "unavailable_context"
        if london_active and not (has_level("asia", "high") and has_level("asia", "low")):
            return "unavailable_context"
        if new_york_active and not (has_level("london", "high") and has_level("london", "low")):
            return "unavailable_context"
        return "ready"
    if family == "london_momentum":
        if "london" not in active or "new_york" in active:
            return "not_applicable"
        if not (
            has_level("asia", "high")
            and has_level("asia", "low")
            and has_level("london", "high")
            and has_level("london", "low")
            and valid_number("adr_consumed_fraction")
        ):
            return "unavailable_context"
        return "ready"
    if family == "new_york_continuation":
        if "new_york" not in active or "london" in active:
            return "not_applicable"
        if not (
            has_level("london", "high")
            and has_level("london", "low")
            and valid_number("adr_consumed_fraction")
        ):
            return "unavailable_context"
        return "ready"
    if family == "session_reversal":
        if "new_york" not in active:
            return "not_applicable"
        if not isinstance(previous, dict):
            return "unavailable_context"
        values = (previous.get("high"), previous.get("low"))
        if any(
            not isinstance(value, int | float)
            or isinstance(value, bool)
            or not math.isfinite(float(value))
            for value in values
        ):
            return "unavailable_context"
        return "ready"
    return "ready"


def _bar_payload(bars: tuple[Bar, ...]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    previous_ts: datetime | None = None
    for bar in bars:
        ts = _utc(bar.ts, "bar.ts")
        if previous_ts is not None and ts <= previous_ts:
            raise ValueError("visible bars must be strictly ordered with unique timestamps")
        open_price = float(bar.open)
        high_price = float(bar.high)
        low_price = float(bar.low)
        close_price = float(bar.close)
        volume = float(bar.volume) if bar.volume is not None else None
        if any(not math.isfinite(value) for value in (open_price, high_price, low_price, close_price)):
            raise ValueError("bar contains a non-finite OHLC value")
        if volume is not None and (not math.isfinite(volume) or volume < 0):
            raise ValueError("bar contains an invalid volume observation")
        if (
            min(open_price, close_price) < low_price
            or max(open_price, close_price) > high_price
            or low_price <= 0
        ):
            raise ValueError("bar violates OHLCV invariants")
        result.append(
            {
                "open": open_price,
                "high": high_price,
                "low": low_price,
                "close": close_price,
                "volume": volume,
                "timestamp": ts.timestamp(),
            }
        )
        previous_ts = ts
    return result


def _snapshot_hash(
    profile: StrategyMarketProfile,
    *,
    as_of: datetime,
    bars: tuple[Bar, ...],
    source_refs: tuple[dict[str, Any], ...],
) -> str:
    payload = {
        "instrument_id": profile.instrument_id,
        "symbol": profile.symbol,
        "venue": profile.venue,
        "asset_class": profile.asset_class,
        "timeframe": profile.timeframe,
        "as_of": as_of.isoformat(),
        "bars": [
            {
                "ts": _utc(bar.ts, "bar.ts").isoformat(),
                "open": str(bar.open),
                "high": str(bar.high),
                "low": str(bar.low),
                "close": str(bar.close),
                "volume": str(bar.volume) if bar.volume is not None else None,
            }
            for bar in bars
        ],
        "source_refs": [
            {key: value.isoformat() if isinstance(value, datetime) else value for key, value in item.items()}
            for item in source_refs
        ],
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def blocked_strategy_runtime(
    profile: StrategyMarketProfile,
    *,
    as_of: datetime,
    reason: str,
) -> StrategyRuntimeBatch:
    return StrategyRuntimeBatch(
        status="blocked",
        runtime_version=RUNTIME_VERSION,
        instrument_id=profile.instrument_id,
        symbol=profile.symbol,
        venue=profile.venue,
        asset_class=profile.asset_class,
        timeframe=profile.timeframe,
        as_of=as_of,
        data_ts=None,
        data_snapshot_hash=None,
        discovered_count=0,
        candidates=(),
        family_results=(),
        reason=reason,
    )


def evaluate_strategy_runtime(
    profile: StrategyMarketProfile,
    bars: tuple[Bar, ...] | list[Bar],
    *,
    as_of: datetime,
    source_refs: tuple[dict[str, Any], ...] | list[dict[str, Any]],
    session_context: dict[str, Any] | None = None,
    max_history_bars: int = MAX_HISTORY_BARS,
    timeout_s: float = 3.0,
) -> StrategyRuntimeBatch:
    """Discover and invoke compatible families once for the current closed-bar snapshot.

    This is an analytical runtime only: it warms indicator state from visible bars,
    returns the latest-bar candidate evidence, and never simulates fills, positions,
    PnL, risk sizing, or orders. All probabilities/economics remain explicitly absent.
    """
    cutoff = _utc(as_of, "as_of")
    if profile.asset_class not in {"forex", "gold", "crypto"}:
        return blocked_strategy_runtime(
            profile, as_of=cutoff, reason="asset class is outside the current FX/Gold/Crypto scope"
        )
    if type(max_history_bars) is not int or max_history_bars < 100:
        raise ValueError("max_history_bars must be an integer >= 100")
    visible = tuple(bar for bar in bars if _utc(bar.ts, "bar.ts") <= cutoff)
    if not visible:
        return blocked_strategy_runtime(
            profile, as_of=cutoff, reason="no closed bars are visible at the decision timestamp"
        )
    if len(visible) > max_history_bars:
        visible = visible[-max_history_bars:]
    payload = _bar_payload(visible)
    data_ts = _utc(visible[-1].ts, "bar.ts")
    refs = tuple(dict(item) for item in source_refs)
    if not _source_refs_valid(refs, cutoff) or sum(int(item["row_count"]) for item in refs) != len(visible):
        return blocked_strategy_runtime(
            profile,
            as_of=cutoff,
            reason="source/ingest/timestamp provenance is missing, incomplete or not point-in-time eligible",
        )
    source_window_matches = (
        min(_parse_aware(item["first_ts"], "source.first_ts") for item in refs)
        == _utc(visible[0].ts, "bar.ts")
        and max(_parse_aware(item["last_ts"], "source.last_ts") for item in refs) == data_ts
    )
    if not source_window_matches:
        return blocked_strategy_runtime(
            profile,
            as_of=cutoff,
            reason="source lineage does not match the exact consumed bar window",
        )
    if not _session_context_valid(session_context, as_of=cutoff, data_ts=data_ts):
        session_context = None
    available_contexts = ("session_context",) if session_context is not None else ()
    descriptors = discover_strategy_families(profile, available_contexts=available_contexts)
    excluded = tuple(sorted(SESSION_CONTEXT_FAMILIES - {item.family for item in descriptors}))
    if not descriptors:
        return blocked_strategy_runtime(
            profile, as_of=cutoff, reason="no compatible strategy families were discovered"
        )
    snapshot_hash = _snapshot_hash(profile, as_of=cutoff, bars=visible, source_refs=refs)

    candidates: list[StrategyRuntimeCandidate] = []
    results: list[StrategyFamilyResult] = []
    for descriptor in descriptors:
        family = descriptor.family
        if family in SESSION_CONTEXT_FAMILIES:
            context_status = (
                _session_family_context_status(family, session_context)
                if session_context is not None
                else "unavailable_context"
            )
            if context_status != "ready":
                results.append(
                    StrategyFamilyResult(
                        family=family,
                        status=context_status,
                        reason=(
                            "family is outside its active session window"
                            if context_status == "not_applicable"
                            else "required point-in-time session levels/ADR are unavailable"
                        ),
                    )
                )
                continue
        spec = StrategySpec(
            name=f"{family}:{profile.symbol}:{profile.timeframe}",
            family=family,
            asset_class=profile.asset_class,
            template=descriptor.template,
            params=dict(descriptor.default_params),
            rationale="online_analytical_runtime",
        )
        try:
            source = generate_strategy_code(spec)
            raw = run_strategy_sequence(
                source,
                dict(descriptor.default_params),
                payload,
                session_context=session_context if family in SESSION_CONTEXT_FAMILIES else None,
                timeout_s=timeout_s,
            )
            if raw is None:
                results.append(StrategyFamilyResult(family=family, status="no_signal"))
                continue
            if raw.get("direction") not in {"long", "short"}:
                raise ValueError("strategy direction must be long or short")
            stop_distance = _decimal(raw.get("stop_distance"), "stop_distance")
            take_profit_distance = _decimal(raw.get("take_profit_distance"), "take_profit_distance")
            reference_price = _decimal(visible[-1].close, "reference_price")
            if raw["direction"] == "long":
                stop_price = reference_price - stop_distance
                take_profit_price = reference_price + take_profit_distance
            else:
                stop_price = reference_price + stop_distance
                take_profit_price = reference_price - take_profit_distance
            if stop_price <= 0 or take_profit_price <= 0:
                raise ValueError("protective price levels must be positive")
            rationale = raw.get("rationale_code", "strategy_signal")
            if not isinstance(rationale, str) or not rationale.strip():
                raise ValueError("rationale_code must be non-empty")
            params_encoded = json.dumps(descriptor.default_params, sort_keys=True, separators=(",", ":"))
            params_hash = hashlib.sha256(params_encoded.encode("utf-8")).hexdigest()
            identity = {
                "family": family,
                "generator_version": GENERATOR_VERSION,
                "params_sha256": params_hash,
                "instrument_id": profile.instrument_id,
                "venue": profile.venue,
                "timeframe": profile.timeframe,
                "direction": raw["direction"],
                "signal_ts": data_ts.isoformat(),
                "data_snapshot_hash": snapshot_hash,
                "rationale_code": rationale,
            }
            candidate_id = hashlib.sha256(
                json.dumps(identity, sort_keys=True, separators=(",", ":")).encode("utf-8")
            ).hexdigest()
            candidate = StrategyRuntimeCandidate(
                candidate_id=candidate_id,
                strategy_family=family,
                strategy_version=GENERATOR_VERSION,
                template=descriptor.template,
                parameters=dict(descriptor.default_params),
                parameters_sha256=params_hash,
                instrument_id=profile.instrument_id,
                symbol=profile.symbol,
                venue=profile.venue,
                asset_class=profile.asset_class,
                timeframe=profile.timeframe,
                direction=raw["direction"],
                signal_ts=data_ts,
                data_ts=data_ts,
                as_of=cutoff,
                reference_price=reference_price,
                stop_price=stop_price,
                take_profit_price=take_profit_price,
                stop_distance=stop_distance,
                take_profit_distance=take_profit_distance,
                rationale_code=rationale,
                data_snapshot_hash=snapshot_hash,
                source_refs=refs,
            )
            candidates.append(candidate)
            results.append(StrategyFamilyResult(family=family, status="candidate", candidate_id=candidate_id))
        except (SandboxError, TypeError, ValueError, ArithmeticError) as exc:
            results.append(
                StrategyFamilyResult(family=family, status="error", reason=f"{type(exc).__name__}: {exc}")
            )

    has_degradation = bool(excluded) or any(
        item.status in {"error", "unavailable_context"} for item in results
    )
    return StrategyRuntimeBatch(
        status="degraded" if has_degradation else "ready",
        runtime_version=RUNTIME_VERSION,
        instrument_id=profile.instrument_id,
        symbol=profile.symbol,
        venue=profile.venue,
        asset_class=profile.asset_class,
        timeframe=profile.timeframe,
        as_of=cutoff,
        data_ts=data_ts,
        data_snapshot_hash=snapshot_hash,
        discovered_count=len(descriptors),
        candidates=tuple(candidates),
        family_results=tuple(results),
        excluded_families=excluded,
    )
