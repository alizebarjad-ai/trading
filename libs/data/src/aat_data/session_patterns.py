"""Independent, causal Session & ADR pattern engine.

The engine evaluates four documented session setups from closed canonical bars.
It emits analytical candidates only; it has no dependency on the backtest engine,
Risk Kernel, registry, or execution adapters.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo

from aat_data.canonical import Bar
from aat_data.sessions import SessionConfig, active_sessions, analyze_sessions, trading_day

SESSION_STRATEGY_SCHEMA_VERSION = "1.1.0"


@dataclass(frozen=True)
class SessionStrategyConfig:
    """Instrument-neutral controls; market-specific tuning remains explicit."""

    adr_period: int = 14
    atr_period: int = 14
    asia_min_range_adr: float = 0.2
    asia_max_range_adr: float = 0.6
    london_breakout_start_hour: int = 8
    london_breakout_end_hour: int = 11
    breakout_buffer_atr: float = 0.05
    london_momentum_min_body_fraction: float = 0.45
    london_momentum_min_range_atr: float = 0.5
    max_adr_consumed: float = 0.8
    sweep_min_wick_fraction: float = 0.25
    atr_stop_multiple: float = 1.25
    take_profit_atr_multiple: float = 2.5
    max_signals: int = 4

    def __post_init__(self) -> None:
        if type(self.adr_period) is not int or self.adr_period < 2:
            raise ValueError("adr_period must be an integer >= 2")
        if type(self.atr_period) is not int or self.atr_period < 2:
            raise ValueError("atr_period must be an integer >= 2")
        if (
            type(self.london_breakout_start_hour) is not int
            or type(self.london_breakout_end_hour) is not int
            or not (0 <= self.london_breakout_start_hour < self.london_breakout_end_hour <= 24)
        ):
            raise ValueError("London breakout hours must be integer hours in an ordered daily range")
        if type(self.max_signals) is not int or self.max_signals < 1:
            raise ValueError("max_signals must be a positive integer")
        for name in (
            "asia_min_range_adr",
            "asia_max_range_adr",
            "breakout_buffer_atr",
            "london_momentum_min_body_fraction",
            "london_momentum_min_range_atr",
            "max_adr_consumed",
            "sweep_min_wick_fraction",
            "atr_stop_multiple",
            "take_profit_atr_multiple",
        ):
            value = getattr(self, name)
            if (
                isinstance(value, bool)
                or not isinstance(value, int | float)
                or not math.isfinite(float(value))
            ):
                raise ValueError(f"{name} must be finite")
            if value < 0:
                raise ValueError(f"{name} must be non-negative")
        if self.asia_min_range_adr >= self.asia_max_range_adr:
            raise ValueError("Asia range ADR bounds must be strictly ordered")
        if self.london_momentum_min_body_fraction > 1 or self.sweep_min_wick_fraction > 1:
            raise ValueError("candle fractions must not exceed one")
        if self.atr_stop_multiple <= 0 or self.take_profit_atr_multiple <= 0:
            raise ValueError("stop and target ATR multiples must be positive")


@dataclass(frozen=True)
class SessionStrategySignal:
    """A research candidate, not an order intent or approved trade."""

    pattern: str
    direction: str
    session: str
    signal_at: datetime
    reference_level: float
    stop_distance: float
    take_profit_distance: float
    adr_consumed_fraction: float | None
    rationale: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "pattern": self.pattern,
            "direction": self.direction,
            "session": self.session,
            "signal_at": self.signal_at.astimezone(UTC).isoformat(),
            "reference_level": self.reference_level,
            "stop_distance": self.stop_distance,
            "take_profit_distance": self.take_profit_distance,
            "adr_consumed_fraction": self.adr_consumed_fraction,
            "rationale": self.rationale,
            "authority": "research_candidate_only",
        }


def _visible_bars(bars: Sequence[Bar], as_of: datetime) -> list[Bar]:
    if as_of.tzinfo is None or as_of.utcoffset() is None:
        raise ValueError("as_of must be timezone-aware")
    cutoff = as_of.astimezone(UTC)
    visible: list[Bar] = []
    previous: datetime | None = None
    for bar in bars:
        if bar.ts.tzinfo is None or bar.ts.utcoffset() is None:
            raise ValueError("bar timestamps must be timezone-aware")
        ts = bar.ts.astimezone(UTC)
        if previous is not None and ts <= previous:
            raise ValueError("bars must be strictly chronological with unique timestamps")
        previous = ts
        if ts > cutoff:
            continue
        values = [float(bar.open), float(bar.high), float(bar.low), float(bar.close)]
        if not all(math.isfinite(value) and value > 0 for value in values):
            raise ValueError(f"OHLC values must be finite and positive at {ts.isoformat()}")
        open_price, high, low, close = values
        if high < max(open_price, close, low) or low > min(open_price, close, high):
            raise ValueError(f"invalid OHLC values at {ts.isoformat()}")
        visible.append(bar)
    return visible


def _atr(bars: Sequence[Bar], period: int) -> float | None:
    if len(bars) < period + 1:
        return None
    ranges = []
    for index in range(len(bars) - period, len(bars)):
        high, low = float(bars[index].high), float(bars[index].low)
        previous_close = float(bars[index - 1].close)
        ranges.append(max(high - low, abs(high - previous_close), abs(low - previous_close)))
    value = sum(ranges) / len(ranges)
    return value if math.isfinite(value) and value > 0 else None


def _session_bars(
    bars: Sequence[Bar],
    *,
    day_key: Any,
    session: str,
    session_config: SessionConfig,
    before: datetime | None = None,
) -> list[Bar]:
    result = []
    for bar in bars:
        ts = bar.ts.astimezone(UTC)
        if before is not None and ts >= before.astimezone(UTC):
            continue
        bar_day = trading_day(
            ts,
            timezone=session_config.trading_day_timezone,
            rollover_hour=session_config.trading_day_rollover_hour,
        )
        if bar_day == day_key and session in active_sessions(ts):
            result.append(bar)
    return result


def _candle(bar: Bar) -> dict[str, float]:
    open_price, high, low, close = map(float, (bar.open, bar.high, bar.low, bar.close))
    span = max(high - low, 1e-12)
    body = abs(close - open_price)
    return {
        "body_fraction": body / span,
        "upper_wick_fraction": (high - max(open_price, close)) / span,
        "lower_wick_fraction": (min(open_price, close) - low) / span,
        "close_location": (close - low) / span,
        "range": span,
    }


def _make_signal(
    *,
    pattern: str,
    direction: str,
    session: str,
    bar: Bar,
    reference_level: float,
    atr: float,
    config: SessionStrategyConfig,
    adr_consumed: float | None,
    rationale: str,
) -> SessionStrategySignal:
    return SessionStrategySignal(
        pattern=pattern,
        direction=direction,
        session=session,
        signal_at=bar.ts,
        reference_level=reference_level,
        stop_distance=atr * config.atr_stop_multiple,
        take_profit_distance=atr * config.take_profit_atr_multiple,
        adr_consumed_fraction=adr_consumed,
        rationale=rationale,
    )


def analyze_session_strategies(
    bars: Sequence[Bar],
    *,
    as_of: datetime,
    config: SessionStrategyConfig | None = None,
    session_config: SessionConfig | None = None,
) -> dict[str, Any]:
    """Evaluate Asia breakout, sweep reversal, London momentum and NY patterns.

    All session boundaries are delegated to the IANA-timezone session engine.
    The current bar is the latest closed bar at or before as_of. London levels
    used by New York patterns are calculated strictly before that bar.
    """
    cfg = config or SessionStrategyConfig()
    visible = _visible_bars(bars, as_of)
    if len(visible) < cfg.atr_period + 1:
        raise ValueError("insufficient closed bars for Session & ADR strategy analysis")
    latest = visible[-1]
    latest_at = latest.ts.astimezone(UTC)
    supplied_session_config = session_config or SessionConfig()
    day_config = SessionConfig(
        adr_period=cfg.adr_period,
        history_days=supplied_session_config.history_days,
        trading_day_timezone=supplied_session_config.trading_day_timezone,
        trading_day_rollover_hour=supplied_session_config.trading_day_rollover_hour,
    )
    day_key = trading_day(
        latest_at,
        timezone=day_config.trading_day_timezone,
        rollover_hour=day_config.trading_day_rollover_hour,
    )
    active = active_sessions(latest_at)
    atr = _atr(visible, cfg.atr_period)
    if atr is None:
        raise ValueError("ATR is unavailable for Session & ADR strategy analysis")

    session_context = analyze_sessions(
        visible,
        as_of=as_of,
        config=day_config,
        include_intraday_sessions=True,
    )
    adr = session_context["adr"]
    consumed = session_context["adr_consumed_fraction"]
    open_price, high, low, close = map(float, (latest.open, latest.high, latest.low, latest.close))
    candle = _candle(latest)
    signals: list[SessionStrategySignal] = []

    asia_bars = _session_bars(visible, day_key=day_key, session="asia", session_config=day_config)
    asia_high = max((float(bar.high) for bar in asia_bars), default=None)
    asia_low = min((float(bar.low) for bar in asia_bars), default=None)
    london_local = latest_at.astimezone(ZoneInfo("Europe/London"))
    buffer = atr * cfg.breakout_buffer_atr

    # 1. Asia range breakout: only after Tokyo has closed and during early London.
    if (
        adr is not None
        and "london" in active
        and "asia" not in active
        and cfg.london_breakout_start_hour <= london_local.hour < cfg.london_breakout_end_hour
        and asia_high is not None
        and asia_low is not None
    ):
        asia_width_fraction = (asia_high - asia_low) / adr if adr > 0 else None
        if (
            asia_width_fraction is not None
            and cfg.asia_min_range_adr - 1e-12 <= asia_width_fraction <= cfg.asia_max_range_adr + 1e-12
        ):
            if close > asia_high + buffer and candle["close_location"] >= 0.65:
                signals.append(
                    _make_signal(
                        pattern="asia_range_breakout",
                        direction="long",
                        session="london",
                        bar=latest,
                        reference_level=asia_high,
                        atr=atr,
                        config=cfg,
                        adr_consumed=consumed,
                        rationale=(
                            "closed price broke above the completed Asia range with bullish close quality"
                        ),
                    )
                )
            elif close < asia_low - buffer and candle["close_location"] <= 0.35:
                signals.append(
                    _make_signal(
                        pattern="asia_range_breakout",
                        direction="short",
                        session="london",
                        bar=latest,
                        reference_level=asia_low,
                        atr=atr,
                        config=cfg,
                        adr_consumed=consumed,
                        rationale=(
                            "closed price broke below the completed Asia range with bearish close quality"
                        ),
                    )
                )

    # 2. Liquidity sweep and reclaim against completed Asia or prior-day levels.
    if ("london" in active or "new_york" in active) and "asia" not in active:
        references: list[tuple[str, float, str]] = []
        if asia_high is not None and asia_low is not None:
            references.extend((("asia_high", asia_high, "short"), ("asia_low", asia_low, "long")))
        previous_day = session_context["previous_day"]
        if previous_day is not None:
            references.extend(
                (
                    ("previous_day_high", float(previous_day["high"]), "short"),
                    ("previous_day_low", float(previous_day["low"]), "long"),
                )
            )
        for name, level, direction in references:
            if (
                direction == "short"
                and high > level
                and close < level
                and candle["upper_wick_fraction"] >= cfg.sweep_min_wick_fraction
            ):
                signals.append(
                    _make_signal(
                        pattern="liquidity_sweep_reversal",
                        direction="short",
                        session="london" if "london" in active else "new_york",
                        bar=latest,
                        reference_level=level,
                        atr=atr,
                        config=cfg,
                        adr_consumed=consumed,
                        rationale=f"buy-side liquidity above {name} was swept and reclaimed on close",
                    )
                )
                break
            if (
                direction == "long"
                and low < level
                and close > level
                and candle["lower_wick_fraction"] >= cfg.sweep_min_wick_fraction
            ):
                signals.append(
                    _make_signal(
                        pattern="liquidity_sweep_reversal",
                        direction="long",
                        session="london" if "london" in active else "new_york",
                        bar=latest,
                        reference_level=level,
                        atr=atr,
                        config=cfg,
                        adr_consumed=consumed,
                        rationale=f"sell-side liquidity below {name} was swept and reclaimed on close",
                    )
                )
                break

    # 3. London momentum: a directional expansion candle while ADR capacity remains.
    if (
        "london" in active
        and adr is not None
        and consumed is not None
        and consumed <= cfg.max_adr_consumed + 1e-12
        and candle["body_fraction"] >= cfg.london_momentum_min_body_fraction
        and candle["range"] >= atr * cfg.london_momentum_min_range_atr
    ):
        if close > open_price and candle["close_location"] >= 0.7:
            signals.append(
                _make_signal(
                    pattern="london_momentum",
                    direction="long",
                    session="london",
                    bar=latest,
                    reference_level=open_price,
                    atr=atr,
                    config=cfg,
                    adr_consumed=consumed,
                    rationale="London expansion candle closed near its high while ADR capacity remained",
                )
            )
        elif close < open_price and candle["close_location"] <= 0.3:
            signals.append(
                _make_signal(
                    pattern="london_momentum",
                    direction="short",
                    session="london",
                    bar=latest,
                    reference_level=open_price,
                    atr=atr,
                    config=cfg,
                    adr_consumed=consumed,
                    rationale="London expansion candle closed near its low while ADR capacity remained",
                )
            )

    # 4. New York continuation/reversal uses the London range observed strictly
    # before the current closed bar. The overlapping session is represented as NY.
    if (
        "new_york" in active
        and adr is not None
        and consumed is not None
        and consumed <= cfg.max_adr_consumed + 1e-12
    ):
        london_bars = _session_bars(
            visible,
            day_key=day_key,
            session="london",
            session_config=day_config,
            before=latest_at,
        )
        if len(london_bars) >= 3:
            london_high = max(float(bar.high) for bar in london_bars)
            london_low = min(float(bar.low) for bar in london_bars)
            london_direction = (
                "long"
                if float(london_bars[-1].close) > float(london_bars[0].open)
                else "short"
                if float(london_bars[-1].close) < float(london_bars[0].open)
                else "neutral"
            )
            if (
                london_direction == "long"
                and close > london_high + buffer
                and candle["close_location"] >= 0.65
            ):
                signals.append(
                    _make_signal(
                        pattern="new_york_continuation",
                        direction="long",
                        session="new_york",
                        bar=latest,
                        reference_level=london_high,
                        atr=atr,
                        config=cfg,
                        adr_consumed=consumed,
                        rationale=(
                            "New York close extended above the prior London range "
                            "in its established direction"
                        ),
                    )
                )
            elif (
                london_direction == "short"
                and close < london_low - buffer
                and candle["close_location"] <= 0.35
            ):
                signals.append(
                    _make_signal(
                        pattern="new_york_continuation",
                        direction="short",
                        session="new_york",
                        bar=latest,
                        reference_level=london_low,
                        atr=atr,
                        config=cfg,
                        adr_consumed=consumed,
                        rationale=(
                            "New York close extended below the prior London range "
                            "in its established direction"
                        ),
                    )
                )
            elif (
                high > london_high
                and close < london_high
                and candle["upper_wick_fraction"] >= cfg.sweep_min_wick_fraction
            ):
                signals.append(
                    _make_signal(
                        pattern="new_york_reversal",
                        direction="short",
                        session="new_york",
                        bar=latest,
                        reference_level=london_high,
                        atr=atr,
                        config=cfg,
                        adr_consumed=consumed,
                        rationale="New York swept the prior London high and closed back below it",
                    )
                )
            elif (
                low < london_low
                and close > london_low
                and candle["lower_wick_fraction"] >= cfg.sweep_min_wick_fraction
            ):
                signals.append(
                    _make_signal(
                        pattern="new_york_reversal",
                        direction="long",
                        session="new_york",
                        bar=latest,
                        reference_level=london_low,
                        atr=atr,
                        config=cfg,
                        adr_consumed=consumed,
                        rationale="New York swept the prior London low and closed back above it",
                    )
                )

    deduplicated: dict[str, SessionStrategySignal] = {}
    for signal in signals:
        deduplicated.setdefault(signal.pattern, signal)
    output = list(deduplicated.values())[: cfg.max_signals]
    return {
        "schema_version": SESSION_STRATEGY_SCHEMA_VERSION,
        "as_of": as_of.astimezone(UTC).isoformat(),
        "last_bar_at": latest_at.isoformat(),
        "trading_day": day_key.isoformat(),
        "active_sessions": list(active),
        "atr": atr,
        "adr": adr,
        "adr_consumed_fraction": consumed,
        "signals": [signal.as_dict() for signal in output],
        "provenance": {
            "closed_bars_only": True,
            "future_bars_excluded": True,
            "session_timezones": {
                "asia": "Asia/Tokyo",
                "london": "Europe/London",
                "new_york": "America/New_York",
            },
            "forex_day_rollover": (
                "17:00 America/New_York"
                if day_config.trading_day_timezone == "America/New_York"
                and day_config.trading_day_rollover_hour == 17
                else None
            ),
            "trading_day_timezone": day_config.trading_day_timezone,
            "trading_day_rollover_hour": day_config.trading_day_rollover_hour,
            "day_boundary_semantics": (
                "utc_calendar_day"
                if day_config.trading_day_timezone == "UTC" and day_config.trading_day_rollover_hour == 0
                else "configured_market_trading_day"
            ),
            "session_windows_semantics": (
                "global_liquidity_windows_for_24x7_market"
                if day_config.trading_day_timezone == "UTC" and day_config.trading_day_rollover_hour == 0
                else "regional_market_sessions"
            ),
            "london_reference_excludes_signal_bar": True,
            "directional_probability": False,
            "execution_authority": False,
        },
    }
