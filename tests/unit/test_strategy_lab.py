"""Unit tests for the strategy lab: generator, sandbox, engine, cost model and gates (docs/07)."""

from __future__ import annotations

import math
import tempfile
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from aat_data.canonical import Bar
from aat_data.gateway import FXRateObservation, Instrument
from aat_strategy_lab.blocks import FAMILY_TO_TEMPLATE
from aat_strategy_lab.costs import (
    CostModel,
    CostModelError,
    load_cost_model,
    resolve_instrument_cost_model,
    stress_cost_model,
)
from aat_strategy_lab.data import Dataset, filter_research_bars
from aat_strategy_lab.engine import result_fingerprint, run_backtest
from aat_strategy_lab.fx_conversion import FXConversionError, FXRatePoint, HistoricalFXBook
from aat_strategy_lab.gates.evaluator import evaluate_gates, load_policy
from aat_strategy_lab.generator import (
    generate_strategy_code,
    manifest_for,
    spec_from_family,
    validate_params,
    write_artifact,
)
from aat_strategy_lab.market_context import BacktestMarketContext, InstrumentMarketSpec
from aat_strategy_lab.market_context_factory import (
    MarketContextConfigError,
    build_market_context_from_gateway,
)
from aat_strategy_lab.models import Trade
from aat_strategy_lab.optimizer import optimize_params
from aat_strategy_lab.registry import StrategyMarketProfile, discover_strategy_families
from aat_strategy_lab.research import _resolve_research_cost_model, check_no_lookahead
from aat_strategy_lab.sandbox import SandboxError, instantiate_strategy, scan_source
from aat_strategy_lab.walkforward import run_walk_forward


def make_bars(n: int = 400, *, start: datetime | None = None) -> list[Bar]:
    t = start or datetime(2024, 1, 1, tzinfo=UTC)
    price = 100.0
    bars: list[Bar] = []
    for i in range(n):
        price *= 1.0 + 0.0015 + 0.006 * math.sin(i / 9.0) + 0.004 * math.sin(i / 3.7)
        o = price * (1.0 - 0.001)
        h = price * (1.0 + 0.003)
        low = price * (1.0 - 0.003)
        bars.append(
            Bar(
                ts=t + timedelta(days=i + 1),
                open=Decimal(str(round(o, 4))),
                high=Decimal(str(round(h, 4))),
                low=Decimal(str(round(low, 4))),
                close=Decimal(str(round(price, 4))),
                volume=Decimal("100000"),
            )
        )
    return bars


def breakout_source() -> tuple[str, dict[str, Any], str]:
    spec = spec_from_family("test_breakout", "breakout", "equity")
    params = validate_params(
        spec.template,
        {"lookback": 15, "ema_exit": 15, "risk_per_trade": 0.01, "max_bars": 20},
    )
    params["strategy_family"] = spec.family
    return generate_strategy_code(spec), params, spec.template


@pytest.mark.parametrize(
    "family",
    ["asia_range_breakout", "session_adr", "london_momentum", "new_york_continuation", "session_reversal"],
)
def test_session_strategy_families_support_crypto_with_explicit_session_context(family: str) -> None:
    spec = spec_from_family(f"crypto_{family}", family, "crypto")
    assert spec.asset_class == "crypto"
    assert spec.family == family
    assert manifest_for(spec)["template"] == spec.template
    manifest = manifest_for(spec)
    assert manifest["asset_class"] == "crypto"


@pytest.mark.parametrize(
    "family",
    ["asia_range_breakout", "session_adr", "london_momentum", "new_york_continuation", "session_reversal"],
)
def test_session_strategy_families_reject_equity_without_session_profile(family: str) -> None:
    with pytest.raises(ValueError, match="requires session context"):
        spec_from_family(f"equity_{family}", family, "equity")


def test_momentum_family_has_independent_template_and_causal_atr_normalized_signals() -> None:
    momentum_spec = spec_from_family("momentum_test", "momentum", "forex")
    trend_spec = spec_from_family("trend_test", "trend_following", "forex")
    assert momentum_spec.template == "momentum"
    assert momentum_spec.template != trend_spec.template
    assert len(set(FAMILY_TO_TEMPLATE.values())) == len(FAMILY_TO_TEMPLATE)

    params = {
        **momentum_spec.params,
        "momentum_lookback": 5,
        "momentum_atr_threshold": 0.5,
        "atr_period": 5,
    }
    strategy = instantiate_strategy(generate_strategy_code(momentum_spec), params)
    state: dict[str, Any] = {}
    closes: list[float] = []
    highs: list[float] = []
    lows: list[float] = []
    signals: list[dict[str, Any]] = []
    for index in range(20):
        close = 100.0 + index
        closes.append(close)
        highs.append(close + 0.2)
        lows.append(close - 0.2)
        signal = strategy.on_bar(
            {
                "index": index,
                "closes": closes,
                "highs": highs,
                "lows": lows,
                "state": state,
                "in_position": False,
            }
        )
        if signal is not None:
            signals.append(signal)

    assert signals
    assert signals[0]["direction"] == "long"
    assert signals[0]["rationale_code"] == "atr_momentum_long"
    assert signals[0]["stop_distance"] > 0
    assert signals[0]["take_profit_distance"] > 0


def test_strategy_registry_discovers_only_profile_and_context_compatible_families() -> None:
    profile = StrategyMarketProfile(
        instrument_id="00000000-0000-0000-0000-000000000001",
        symbol="BTC-USD",
        venue="bybit",
        asset_class="crypto",
        timeframe="1h",
    )
    without_session = discover_strategy_families(profile)
    with_session = discover_strategy_families(profile, available_contexts=("session_context",))

    assert len(without_session) == 7
    assert all(not item.required_contexts for item in without_session)
    assert len(with_session) == 12
    assert len({item.template for item in with_session}) == len(with_session)
    assert all(item.instrument_id == profile.instrument_id for item in with_session)
    assert all(item.symbol == "BTC-USD" and item.venue == "bybit" for item in with_session)
    session_families = {item.family for item in with_session if item.required_contexts}
    assert session_families == {
        "asia_range_breakout",
        "session_adr",
        "london_momentum",
        "new_york_continuation",
        "session_reversal",
    }
    assert all(item.parameter_schema["additionalProperties"] is False for item in with_session)
    assert manifest_for(spec_from_family("session_test", "session_adr", "crypto"))["required_contexts"] == [
        "session_context"
    ]


def test_strategy_market_profile_rejects_noncanonical_identity_and_timeframe() -> None:
    with pytest.raises(ValueError, match="canonical UUID"):
        StrategyMarketProfile(
            instrument_id="BTC-USD",
            symbol="BTC-USD",
            venue="bybit",
            asset_class="crypto",
            timeframe="1h",
        )
    with pytest.raises(ValueError, match="canonical timeframe"):
        StrategyMarketProfile(
            instrument_id="00000000-0000-0000-0000-000000000001",
            symbol="BTC-USD",
            venue="bybit",
            asset_class="crypto",
            timeframe="30m",
        )


def test_strategy_registry_excludes_session_families_on_daily_and_equity_profiles() -> None:
    daily_crypto = StrategyMarketProfile(
        instrument_id="00000000-0000-0000-0000-000000000001",
        symbol="BTC-USD",
        venue="bybit",
        asset_class="crypto",
        timeframe="1d",
    )
    equity = StrategyMarketProfile(
        instrument_id="00000000-0000-0000-0000-000000000002",
        symbol="AAPL",
        venue="yahoo",
        asset_class="equity",
        timeframe="1h",
    )

    assert len(discover_strategy_families(daily_crypto, available_contexts=("session_context",))) == 7
    assert len(discover_strategy_families(equity, available_contexts=("session_context",))) == 7


def test_adx_trend_family_generates_causal_directional_signals() -> None:
    spec = spec_from_family("adx_trend_test", "adx_trend", "forex")
    assert spec.template == "adx_trend"
    assert spec.params["adx_period"] == 14
    with pytest.raises(ValueError, match="outside"):
        validate_params("adx_trend", {"adx_threshold": 45.0})

    strategy = instantiate_strategy(generate_strategy_code(spec), {})
    state: dict[str, Any] = {}
    closes: list[float] = []
    highs: list[float] = []
    lows: list[float] = []
    signals: list[dict[str, Any]] = []
    for index in range(50):
        close = 100.0 + index
        closes.append(close)
        highs.append(close + 0.5)
        lows.append(close - 0.5)
        signal = strategy.on_bar(
            {
                "index": index,
                "closes": closes,
                "highs": highs,
                "lows": lows,
                "state": state,
                "in_position": False,
            }
        )
        if signal is not None:
            signals.append(signal)

    assert state["adx_ready"] is True
    assert state["adx"] == pytest.approx(100.0)
    assert state["plus_di"] > state["minus_di"]
    assert signals
    assert signals[-1]["direction"] == "long"
    assert signals[-1]["rationale_code"] == "adx_trend_long"


def test_price_action_structure_uses_confirmed_breaks_and_configurable_scores() -> None:
    spec = spec_from_family("pa_structure", "price_action_structure", "forex")
    assert spec.template == "price_action_structure"
    assert spec.params["swing_right"] == 2
    with pytest.raises(ValueError, match="score_threshold"):
        validate_params(
            "price_action_structure",
            {
                "score_threshold": 5.0,
                "structure_weight": 0.5,
                "liquidity_weight": 0.5,
                "fvg_weight": 0.0,
                "candle_weight": 0.0,
            },
        )

    params = {**spec.params, "score_threshold": 1.5, "atr_period": 7, "liquidity_lookback": 10}
    values = [
        100,
        103,
        106,
        109,
        110,
        108,
        105,
        102,
        100,
        102,
        105,
        108,
        111,
        113,
        111,
        108,
        105,
        107,
        110,
        113,
        115,
        113,
        110,
        108,
        111,
        114,
        117,
    ]

    def signals_for(prefix: list[float]) -> dict[int, dict[str, Any]]:
        strategy = instantiate_strategy(generate_strategy_code(spec), params)
        state: dict[str, Any] = {}
        opens: list[float] = []
        closes: list[float] = []
        highs: list[float] = []
        lows: list[float] = []
        signals: dict[int, dict[str, Any]] = {}
        for index, close in enumerate(prefix):
            opens.append(close - 0.1)
            closes.append(close)
            highs.append(close + 0.5)
            lows.append(close - 0.5)
            signal = strategy.on_bar(
                {
                    "index": index,
                    "opens": opens,
                    "closes": closes,
                    "highs": highs,
                    "lows": lows,
                    "state": state,
                    "in_position": False,
                }
            )
            if signal is not None:
                signals[index] = signal
        return signals

    full_signals = signals_for(values)
    prefix_signals = signals_for(values[:13])
    assert full_signals[12] == prefix_signals[12]
    assert full_signals[12]["direction"] == "long"
    assert full_signals[12]["rationale_code"] == "price_action_structure_long"
    assert full_signals[12]["signal_score"] >= 1.5
    assert full_signals[12]["score_components"]["structure"] == pytest.approx(1.5)


def test_price_action_structure_confirms_order_block_retest() -> None:
    spec = spec_from_family("pa_order_block", "price_action_structure", "forex")
    params = {
        **spec.params,
        "atr_period": 7,
        "liquidity_lookback": 10,
        "score_threshold": 0.75,
        "structure_weight": 0.5,
        "liquidity_weight": 0.0,
        "fvg_weight": 0.0,
        "order_block_weight": 0.75,
        "candle_weight": 0.0,
    }
    strategy = instantiate_strategy(generate_strategy_code(spec), params)
    closes = [9.5, 10.0, 12.0, 13.0, 11.0, 9.0, 10.0, 11.0, 10.5, 15.0, 12.8]
    opens = [closes[0], *closes[:-1]]
    highs = [max(open_price, close) + 0.3 for open_price, close in zip(opens, closes, strict=True)]
    lows = [min(open_price, close) - 0.3 for open_price, close in zip(opens, closes, strict=True)]
    highs[3] = 14.0
    lows[-1] = 10.8
    state: dict[str, Any] = {}
    signal = None
    for index in range(len(closes)):
        signal = strategy.on_bar(
            {
                "index": index,
                "opens": opens[: index + 1],
                "closes": closes[: index + 1],
                "highs": highs[: index + 1],
                "lows": lows[: index + 1],
                "state": state,
                "in_position": index == 9,
            }
        )
    assert state["pa_bullish_order_block"] is not None
    assert state["pa_bullish_order_block"]["consumed"] is True
    assert signal is not None
    assert signal["direction"] == "long"
    assert signal["rationale_code"] == "price_action_structure_long"
    assert signal["score_components"]["order_block"] == pytest.approx(0.75)
    assert signal["take_profit_distance"] >= signal["stop_distance"] * params["min_reward_risk"]


def test_price_action_structure_scores_supply_demand_retest() -> None:
    spec = spec_from_family("pa_supply_demand", "price_action_structure", "forex")
    params = {
        **spec.params,
        "atr_period": 7,
        "liquidity_lookback": 10,
        "score_threshold": 0.75,
        "structure_weight": 0.0,
        "liquidity_weight": 0.0,
        "fvg_weight": 0.0,
        "order_block_weight": 0.0,
        "supply_demand_weight": 0.75,
        "choch_weight": 0.0,
        "candle_weight": 0.0,
    }
    strategy = instantiate_strategy(generate_strategy_code(spec), params)
    closes = [9.5, 10.0, 12.0, 13.0, 11.0, 9.0, 10.0, 11.0, 10.5, 15.0, 12.8]
    opens = [closes[0], *closes[:-1]]
    highs = [max(open_price, close) + 0.3 for open_price, close in zip(opens, closes, strict=True)]
    lows = [min(open_price, close) - 0.3 for open_price, close in zip(opens, closes, strict=True)]
    highs[3] = 14.0
    lows[-1] = 10.8
    state: dict[str, Any] = {}
    signal = None
    for index in range(len(closes)):
        signal = strategy.on_bar(
            {
                "index": index,
                "opens": opens[: index + 1],
                "closes": closes[: index + 1],
                "highs": highs[: index + 1],
                "lows": lows[: index + 1],
                "state": state,
                "in_position": index == 9,
            }
        )
    assert state["pa_bullish_supply_demand"] is not None
    assert state["pa_bullish_supply_demand"]["consumed"] is True
    assert signal is not None
    assert signal["direction"] == "long"
    assert signal["score_components"]["supply_demand"] == pytest.approx(0.75)


def test_price_action_structure_distinguishes_choch_reversal_from_bos() -> None:
    spec = spec_from_family("pa_choch", "price_action_structure", "forex")
    params = {
        **spec.params,
        "atr_period": 7,
        "liquidity_lookback": 10,
        "score_threshold": 1.0,
        "structure_weight": 0.0,
        "liquidity_weight": 0.0,
        "fvg_weight": 0.0,
        "order_block_weight": 0.0,
        "supply_demand_weight": 0.0,
        "choch_weight": 1.5,
        "candle_weight": 0.0,
    }
    strategy = instantiate_strategy(generate_strategy_code(spec), params)
    closes = [10.0 + index * 0.1 for index in range(19)] + [14.0]
    opens = [closes[0], *closes[:-1]]
    highs = [max(open_price, close) + 0.4 for open_price, close in zip(opens, closes, strict=True)]
    lows = [min(open_price, close) - 0.4 for open_price, close in zip(opens, closes, strict=True)]
    state: dict[str, Any] = {}
    for index in range(len(closes) - 1):
        strategy.on_bar(
            {
                "index": index,
                "opens": opens[: index + 1],
                "closes": closes[: index + 1],
                "highs": highs[: index + 1],
                "lows": lows[: index + 1],
                "state": state,
                "in_position": False,
            }
        )
    state["pa_previous_swing_high"] = 15.0
    state["pa_last_swing_high"] = 13.0
    state["pa_previous_swing_low"] = 12.0
    state["pa_last_swing_low"] = 10.0
    closes[-2] = 12.5
    highs[-2] = 12.8
    opens[-1] = 12.5
    highs[-1] = 14.5
    lows[-1] = 12.0
    lows[-2] = 10.0
    signal = strategy.on_bar(
        {
            "index": len(closes) - 1,
            "opens": opens,
            "closes": closes,
            "highs": highs,
            "lows": lows,
            "state": state,
            "in_position": False,
        }
    )
    assert state["pa_structure_trend"] == "bearish"
    assert state["pa_bullish_choch"] is True
    assert signal is not None
    assert signal["direction"] == "long"
    assert signal["score_components"]["choch"] == pytest.approx(1.5)
    assert signal["score_components"]["structure"] == pytest.approx(0.0)


def test_price_action_structure_uses_confirmed_morning_star_candle() -> None:
    spec = spec_from_family("pa_morning_star", "price_action_structure", "forex")
    params = {
        **spec.params,
        "atr_period": 7,
        "liquidity_lookback": 10,
        "score_threshold": 1.0,
        "structure_weight": 0.0,
        "liquidity_weight": 0.0,
        "fvg_weight": 0.0,
        "order_block_weight": 0.0,
        "supply_demand_weight": 0.0,
        "choch_weight": 0.0,
        "candle_weight": 1.0,
    }
    strategy = instantiate_strategy(generate_strategy_code(spec), params)
    opens = [100.0, 100.1, 100.0, 100.2, 100.1, 100.0, 100.2, 100.1, 103.0, 100.0, 100.1]
    closes = [100.1, 100.0, 100.2, 100.1, 100.0, 100.2, 100.1, 100.0, 100.0, 100.1, 103.5]
    highs = [max(o, c) + 0.2 for o, c in zip(opens, closes, strict=True)]
    lows = [min(o, c) - 0.2 for o, c in zip(opens, closes, strict=True)]
    highs[8] = 103.2
    lows[8] = 99.8
    highs[9] = 100.3
    lows[9] = 99.8
    highs[10] = 103.8
    lows[10] = 99.9
    state: dict[str, Any] = {}
    signal = None
    for index in range(len(closes)):
        signal = strategy.on_bar(
            {
                "index": index,
                "opens": opens[: index + 1],
                "closes": closes[: index + 1],
                "highs": highs[: index + 1],
                "lows": lows[: index + 1],
                "state": state,
                "in_position": False,
            }
        )
    assert signal is not None
    assert signal["direction"] == "long"
    assert signal["score_components"]["candle"] == pytest.approx(1.0)


def test_price_action_structure_scores_fair_value_gap_retest() -> None:
    spec = spec_from_family("pa_fvg", "price_action_structure", "forex")
    params = {
        **spec.params,
        "atr_period": 7,
        "liquidity_lookback": 10,
        "score_threshold": 1.0,
        "structure_weight": 0.0,
        "liquidity_weight": 0.0,
        "fvg_weight": 1.0,
        "order_block_weight": 0.0,
        "supply_demand_weight": 0.0,
        "choch_weight": 0.0,
        "candle_weight": 0.0,
    }
    strategy = instantiate_strategy(generate_strategy_code(spec), params)
    closes = [100.0 + (index % 2) * 0.1 for index in range(12)]
    opens = closes.copy()
    highs = [close + 0.2 for close in closes]
    lows = [close - 0.2 for close in closes]
    opens[10], closes[10], highs[10], lows[10] = 100.5, 101.3, 101.5, 101.0
    opens[11], closes[11], highs[11], lows[11] = 101.3, 100.9, 101.2, 100.7
    highs[8] = 100.2
    state: dict[str, Any] = {}
    signal = None
    for index in range(len(closes)):
        signal = strategy.on_bar(
            {
                "index": index,
                "opens": opens[: index + 1],
                "closes": closes[: index + 1],
                "highs": highs[: index + 1],
                "lows": lows[: index + 1],
                "state": state,
                "in_position": False,
            }
        )
    assert signal is not None
    assert signal["direction"] == "long"
    assert signal["score_components"]["fvg"] == pytest.approx(1.0)


def test_price_action_structure_scores_liquidity_sweep_and_reclaim() -> None:
    spec = spec_from_family("pa_liquidity", "price_action_structure", "forex")
    params = {
        **spec.params,
        "atr_period": 7,
        "liquidity_lookback": 10,
        "score_threshold": 1.0,
        "structure_weight": 0.0,
        "liquidity_weight": 1.0,
        "fvg_weight": 0.0,
        "order_block_weight": 0.0,
        "supply_demand_weight": 0.0,
        "choch_weight": 0.0,
        "candle_weight": 0.0,
    }
    strategy = instantiate_strategy(generate_strategy_code(spec), params)
    closes = [100.0 + (index % 2) * 0.05 for index in range(11)]
    opens = closes.copy()
    highs = [100.5] * 11
    lows = [99.5] * 11
    opens[-1], closes[-1], highs[-1], lows[-1] = 100.0, 100.1, 100.2, 99.0
    state: dict[str, Any] = {}
    signal = None
    for index in range(len(closes)):
        signal = strategy.on_bar(
            {
                "index": index,
                "opens": opens[: index + 1],
                "closes": closes[: index + 1],
                "highs": highs[: index + 1],
                "lows": lows[: index + 1],
                "state": state,
                "in_position": False,
            }
        )
    assert signal is not None
    assert signal["direction"] == "long"
    assert signal["score_components"]["liquidity"] == pytest.approx(1.0)


def test_adx_matches_independent_batch_wilder_reference() -> None:
    period = 7
    spec = spec_from_family("adx_reference", "adx_trend", "forex")
    params = {**spec.params, "adx_period": period, "adx_threshold": 15.0}
    strategy = instantiate_strategy(generate_strategy_code(spec), params)
    state: dict[str, Any] = {}
    closes: list[float] = []
    highs: list[float] = []
    lows: list[float] = []
    previous_close: float | None = None
    previous_high: float | None = None
    previous_low: float | None = None
    true_ranges: list[float] = []
    plus_moves: list[float] = []
    minus_moves: list[float] = []
    smoothed_tr = smoothed_plus = smoothed_minus = 0.0
    dx_values: list[float] = []
    reference_adx: float | None = None

    for index in range(100):
        close = 100.0 + 0.13 * index + 2.4 * math.sin(index / 4.1)
        high = close + 0.7 + 0.15 * math.sin(index / 2.7)
        low = close - 0.6 - 0.12 * math.cos(index / 3.3)
        closes.append(close)
        highs.append(high)
        lows.append(low)
        strategy.on_bar(
            {
                "index": index,
                "closes": closes,
                "highs": highs,
                "lows": lows,
                "state": state,
                "in_position": False,
            }
        )

        if previous_close is not None and previous_high is not None and previous_low is not None:
            up = high - previous_high
            down = previous_low - low
            plus_moves.append(up if up > down and up > 0.0 else 0.0)
            minus_moves.append(down if down > up and down > 0.0 else 0.0)
            true_ranges.append(max(high - low, abs(high - previous_close), abs(low - previous_close)))

            count = len(true_ranges)
            if count == period:
                smoothed_tr = sum(true_ranges)
                smoothed_plus = sum(plus_moves)
                smoothed_minus = sum(minus_moves)
            elif count > period:
                smoothed_tr += true_ranges[-1] - smoothed_tr / period
                smoothed_plus += plus_moves[-1] - smoothed_plus / period
                smoothed_minus += minus_moves[-1] - smoothed_minus / period

            if count >= period and smoothed_tr > 0.0:
                plus_di = 100.0 * smoothed_plus / smoothed_tr
                minus_di = 100.0 * smoothed_minus / smoothed_tr
                total = plus_di + minus_di
                dx = 100.0 * abs(plus_di - minus_di) / total if total else 0.0
                dx_values.append(dx)
                if len(dx_values) == period:
                    reference_adx = sum(dx_values) / period
                elif len(dx_values) > period and reference_adx is not None:
                    reference_adx += (dx - reference_adx) / period

            if count >= period:
                assert state["plus_di"] == pytest.approx(100.0 * smoothed_plus / smoothed_tr)
                assert state["minus_di"] == pytest.approx(100.0 * smoothed_minus / smoothed_tr)
            if reference_adx is not None:
                assert state["adx_ready"] is True
                assert state["adx"] == pytest.approx(reference_adx, abs=1e-10)

        previous_close, previous_high, previous_low = close, high, low

    assert reference_adx is not None
    assert state["adx_ready"] is True


def test_generator_is_deterministic_and_passes_ast_scan() -> None:
    spec = spec_from_family("det", "trend_following", "equity")
    code1 = generate_strategy_code(spec)
    code2 = generate_strategy_code(spec)
    assert code1 == code2
    assert scan_source(code1) == []
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        info = write_artifact(root, "abc", 1, spec)
        assert (root / "abc" / "1" / "strategy.py").exists()
        assert (root / "abc" / "1" / "params_schema.json").exists()
        assert (root / "abc" / "1" / "manifest.json").exists()
        assert (root / "abc" / "1" / "tests" / "test_strategy.py").exists()
        assert info["code_hash"] == write_artifact(root, "xyz", 1, spec)["code_hash"]


@pytest.mark.parametrize(
    "code",
    [
        "import os\n",
        "from subprocess import run\n",
        "open('/etc/passwd')\n",
        "x = __import__('os')\n",
        "x = ().__class__.__bases__\n",
        "import socket\n",
    ],
)
def test_ast_scan_rejects_forbidden_code(code: str) -> None:
    assert scan_source(code) != []
    with pytest.raises(SandboxError):
        instantiate_strategy(code, {})


def test_param_validation_rejects_bad_values() -> None:
    with pytest.raises(ValueError):
        validate_params("ema_cross", {"fast": 30, "slow": 10})
    with pytest.raises(ValueError):
        validate_params("ema_cross", {"atr_stop": 99.0})
    with pytest.raises(ValueError):
        validate_params("ema_cross", {"unknown_param": 1})
    spec = spec_from_family("x", "breakout", "equity")
    assert instantiate_strategy(generate_strategy_code(spec), {}).manifest()["entrypoint"] == (
        "strategy.py:TradingStrategy"
    )


def test_gold_strategy_spec_is_allowed_but_cost_model_fails_closed() -> None:
    spec = spec_from_family("gold_breakout", "breakout", "gold")
    assert spec.asset_class == "gold"
    assert spec.template == "breakout"
    with pytest.raises(CostModelError, match="no cost model for asset_class=gold"):
        load_cost_model("gold")


@pytest.mark.parametrize("asset_class", ["forex", "gold"])
def test_forex_and_gold_cost_models_reject_unit_contract_fallback(asset_class: str) -> None:
    with pytest.raises(CostModelError, match="explicit broker contract_size"):
        CostModel(
            venue="forexer",
            asset_class=asset_class,
            spread_bps=1.0,
            commission_bps=0.0,
            slippage_base_bps=0.0,
            slippage_k_sqrt=0.0,
        )


def test_gold_backtest_requires_effective_broker_market_context() -> None:
    bars = make_bars(80)
    source, params, _ = breakout_source()
    gold_cost = CostModel(
        venue="forexer",
        asset_class="gold",
        spread_bps=1.0,
        commission_bps=0.0,
        slippage_base_bps=0.0,
        slippage_k_sqrt=0.0,
        contract_size=100.0,
        lot_step=0.01,
        min_volume=0.01,
    )
    with pytest.raises(ValueError, match="point-in-time BacktestMarketContext"):
        run_backtest({"XAU-USD": bars}, source, params, gold_cost)


def test_cost_model_is_mandatory_and_loads_by_asset_class() -> None:
    model = load_cost_model("equity")
    assert model.spread_bps > 0
    assert stress_cost_model(model, spread_mult=3.0).spread_bps == pytest.approx(model.spread_bps * 3.0)
    with pytest.raises(CostModelError):
        load_cost_model("commodities")
    with pytest.raises(ValueError):
        run_backtest({"AAA": make_bars(60)}, "class TradingStrategy: pass", {}, None)  # type: ignore[arg-type]


def test_position_sizing_includes_contract_size_and_cost_buffer() -> None:
    bars = make_bars(350)
    source, params, _ = breakout_source()
    params = {**params, "risk_per_trade": 0.01, "max_spread_bps": 30.0}
    base = dict(
        venue="test",
        asset_class="equity",
        spread_bps=0.0,
        commission_bps=0.0,
        slippage_base_bps=0.0,
        slippage_k_sqrt=0.0,
        contract_size=100.0,
        lot_step=0.01,
    )
    no_cost = run_backtest({"AAA": bars}, source, params, CostModel(**base))
    with_cost = run_backtest(
        {"AAA": bars},
        source,
        params,
        CostModel(**{**base, "spread_bps": 20.0, "commission_bps": 2.0}),
    )
    assert no_cost.trades and with_cost.trades
    assert all(trade.qty >= 0.01 for trade in no_cost.trades + with_cost.trades)
    # The wider cost buffer must not increase the position size at the same signal.
    no_cost_entries = {trade.entry_ts: trade.qty for trade in no_cost.trades}
    with_cost_entries = {trade.entry_ts: trade.qty for trade in with_cost.trades}
    common = no_cost_entries.keys() & with_cost_entries.keys()
    assert common
    assert all(with_cost_entries[ts] <= no_cost_entries[ts] for ts in common)


def test_forex_backtest_requires_point_in_time_market_context() -> None:
    bars = make_bars(80)
    source, params, _ = breakout_source()
    forex_cost = CostModel(
        venue="test",
        asset_class="forex",
        contract_size=100000.0,
        lot_step=0.01,
        spread_bps=1.0,
        commission_bps=0.0,
        slippage_base_bps=0.0,
        slippage_k_sqrt=0.0,
    )
    with pytest.raises(ValueError, match="point-in-time BacktestMarketContext"):
        run_backtest({"EUR-USD": bars}, source, params, forex_cost)
    with pytest.raises(ValueError, match="point-in-time BacktestMarketContext"):
        run_backtest(
            {"EUR-USD": bars},
            source,
            params,
            forex_cost,
            fx_rate=1.0,
        )


def test_multi_symbol_backtest_uses_shared_equity_and_timestamp_union() -> None:
    bars = make_bars(350)
    shifted = make_bars(350, start=datetime(2024, 1, 1, 1, tzinfo=UTC))
    source, params, _ = breakout_source()
    cost = load_cost_model("equity")
    single = run_backtest({"AAA": bars}, source, params, cost)
    portfolio = run_backtest({"AAA": bars, "BBB": shifted}, source, params, cost)

    assert portfolio.symbols == ["AAA", "BBB"]
    assert len(portfolio.equity_curve) == 700
    assert portfolio.equity_curve[0][1] == pytest.approx(10000.0)
    assert portfolio.trades
    single_first = next(trade for trade in single.trades if trade.symbol == "AAA")
    portfolio_first = next(trade for trade in portfolio.trades if trade.symbol == "AAA")
    # The portfolio does not split initial equity into isolated per-symbol accounts.
    assert portfolio_first.qty == pytest.approx(single_first.qty)


def test_multi_symbol_open_risk_limit_is_shared_across_symbols() -> None:
    bars = make_bars(350)
    source, params, _ = breakout_source()
    limited = {**params, "risk_per_trade": 0.01, "max_open_risk_pct": 0.01}
    portfolio = run_backtest(
        {"AAA": bars, "BBB": bars},
        source,
        limited,
        load_cost_model("equity"),
    )
    assert portfolio.trades
    first_entry = min(trade.entry_ts for trade in portfolio.trades)
    simultaneous = sorted(
        (trade for trade in portfolio.trades if trade.entry_ts == first_entry),
        key=lambda trade: trade.symbol,
    )
    # The first symbol uses the remaining account risk budget; the second is
    # resized by the same shared Risk Kernel context rather than sized in isolation.
    assert [trade.symbol for trade in simultaneous] == ["AAA", "BBB"]
    assert simultaneous[1].qty < simultaneous[0].qty


def test_multi_symbol_forex_backtest_rejects_static_fx_rates() -> None:
    bars = make_bars(100)
    source, params, _ = breakout_source()
    forex_cost = CostModel(
        venue="test",
        asset_class="forex",
        contract_size=100000.0,
        lot_step=0.01,
        spread_bps=1.0,
        commission_bps=0.0,
        slippage_base_bps=0.0,
        slippage_k_sqrt=0.0,
    )
    with pytest.raises(ValueError, match="point-in-time BacktestMarketContext"):
        run_backtest(
            {"EUR-USD": bars, "GBP-USD": bars},
            source,
            params,
            forex_cost,
        )
    with pytest.raises(ValueError, match="point-in-time BacktestMarketContext"):
        run_backtest(
            {"EUR-USD": bars, "GBP-USD": bars},
            source,
            params,
            forex_cost,
            fx_rate={"EUR-USD": 1.0, "GBP-USD": 1.0},
        )


def test_stress_cost_model_preserves_instrument_specifications() -> None:
    model = CostModel(
        venue="test",
        asset_class="forex",
        spread_bps=1.0,
        commission_bps=0.2,
        slippage_base_bps=0.1,
        slippage_k_sqrt=0.5,
        contract_size=100000.0,
        lot_step=0.01,
        min_volume=0.01,
        max_volume=5.0,
        base_currency="EUR",
        quote_currency="USD",
        account_currency="USD",
    )
    stressed = stress_cost_model(model, spread_mult=2.0, extra_slippage_bps=1.0)
    assert stressed.contract_size == model.contract_size
    assert stressed.lot_step == model.lot_step
    assert stressed.min_volume == model.min_volume
    assert stressed.max_volume == model.max_volume
    assert stressed.base_currency == model.base_currency
    assert stressed.quote_currency == model.quote_currency
    assert stressed.account_currency == model.account_currency


def test_backtest_is_reproducible_and_has_no_lookahead() -> None:
    bars = make_bars(350)
    source, params, _ = breakout_source()
    cost = load_cost_model("equity")
    first = run_backtest({"AAA": bars}, source, params, cost)
    second = run_backtest({"AAA": bars}, source, params, cost)
    assert result_fingerprint(first) == result_fingerprint(second)
    assert first.trades, "expected breakout trades on the synthetic series"
    assert all(t.qty > 0 for t in first.trades)
    assert check_no_lookahead({"AAA": bars}, source, params, cost) is True

    # Poison the future: bars after the cutoff change by x5; closed trades before it must not change.
    all_ts = [b.ts for b in bars]
    cutoff = all_ts[int(len(all_ts) * 0.85)]
    poisoned: list[Bar] = []
    for b in bars:
        if b.ts <= cutoff:
            poisoned.append(b)
        else:
            factor = Decimal("5")
            poisoned.append(
                Bar(
                    ts=b.ts,
                    open=b.open * factor,
                    high=b.high * factor,
                    low=b.low * factor,
                    close=b.close * factor,
                    volume=b.volume,
                )
            )
    poisoned_result = run_backtest({"AAA": poisoned}, source, params, cost)
    before = [(t.entry_ts, t.exit_ts, round(t.pnl, 8)) for t in first.trades if t.exit_ts <= cutoff]
    after = [(t.entry_ts, t.exit_ts, round(t.pnl, 8)) for t in poisoned_result.trades if t.exit_ts <= cutoff]
    assert before == after


def test_higher_costs_never_increase_pnl() -> None:
    bars = make_bars(350)
    source, params, _ = breakout_source()
    cheap = load_cost_model("equity")
    expensive = CostModel(
        venue="yahoo",
        asset_class="equity",
        spread_bps=50.0,
        commission_bps=10.0,
        slippage_base_bps=20.0,
        slippage_k_sqrt=50.0,
    )
    r_cheap = run_backtest({"AAA": bars}, source, params, cheap)
    r_exp = run_backtest({"AAA": bars}, source, params, expensive)
    assert sum(t.pnl for t in r_exp.trades) <= sum(t.pnl for t in r_cheap.trades)
    assert r_exp.metrics["final_equity"] <= r_cheap.metrics["final_equity"]


def test_optimizer_and_walk_forward_respect_bounds() -> None:
    bars = make_bars(450)
    source, _, template = breakout_source()
    cost = load_cost_model("equity")
    opt = optimize_params(
        {"AAA": bars}, source, template, cost, n_trials=4, seed=7, strategy_family="breakout"
    )
    validated = validate_params(
        template, {key: value for key, value in opt.best_params.items() if key != "strategy_family"}
    )
    assert {key: value for key, value in opt.best_params.items() if key != "strategy_family"} == validated
    assert opt.best_params["strategy_family"] == "breakout"
    assert opt.n_trials == 4
    dataset = Dataset(
        bars_by_symbol={"AAA": bars},
        data_version="x",
        asset_class="equity",
        timeframes=("1d",),
        start=bars[0].ts,
        end=bars[-1].ts,
    )
    wf = run_walk_forward(
        dataset,
        source=source,
        template=template,
        cost_model=cost,
        family="breakout",
        n_folds=2,
        trials_per_fold=2,
        seed=3,
        max_holding_period=5,
        embargo_bars=7,
    )
    assert len(wf["windows"]) == 2
    assert wf["family"] == "breakout"
    assert wf["template"] == template
    assert all(window["family"] == "breakout" for window in wf["windows"])
    assert 0.0 <= wf["positive_fraction"] <= 1.0
    assert "efficiency" in wf
    assert all(window["purge_bars"] == 5 for window in wf["windows"])
    assert all(window["embargo_bars"] == 7 for window in wf["windows"])
    first_window = wf["windows"][0]
    assert (
        datetime.fromisoformat(first_window["validation_start"])
        - datetime.fromisoformat(first_window["train_end"])
    ) >= timedelta(days=6)
    assert (
        datetime.fromisoformat(first_window["test_start"])
        - datetime.fromisoformat(first_window["validation_end"])
    ) >= timedelta(days=8)


def _synthetic_trades() -> list[Trade]:
    t0 = datetime(2020, 1, 1, tzinfo=UTC)
    trades: list[Trade] = []
    regimes = ["bull", "bear", "sideways", "high_volatility"]
    symbols = ["AAA", "BBB", "CCC"]
    years = [2020, 2021, 2022, 2023]
    for i in range(16):
        pnl = 120.0 if i % 4 != 3 else -60.0
        trades.append(
            Trade(
                symbol=symbols[i % 3],
                side="long",
                entry_ts=t0 + timedelta(days=i * 30),
                exit_ts=t0 + timedelta(days=i * 30 + 5),
                entry_price=100.0,
                exit_price=101.0,
                qty=10.0,
                pnl=pnl,
                return_pct=pnl / 10000.0,
                pnl_pct_equity=pnl / 10000.0,
                bars_held=5,
                exit_reason="signal",
                regime=regimes[i % 4],
                year=years[i % 4],
            )
        )
    return trades


def _passing_inputs() -> dict[str, Any]:
    trades = _synthetic_trades()
    return {
        "policy": load_policy(),
        "train_metrics": {"num_trades": 150, "max_drawdown": 0.05, "data_years": 10.0, "regime_cycles": 4},
        "oos_metrics": {
            "num_trades": 40,
            "total_return": 0.18,
            "profit_factor": 1.8,
            "sharpe": 0.9,
            "sortino": 1.1,
            "calmar": 0.8,
            "max_drawdown": 0.06,
            "cvar_95": -0.008,
            "worst_trade_pnl_pct": -0.012,
            "data_years": 4.0,
            "regime_cycles": 4,
        },
        "oos_trades": trades,
        "walk_forward": {
            "efficiency": 0.75,
            "efficiency_valid": True,
            "no_trade_windows": 0,
            "positive_fraction": 0.8,
        },
        "monte_carlo": {"p5_annual_return": -0.02, "p95_max_drawdown": 0.08},
        "stress": {"passed": True, "max_loss": 0.08, "safe_mode_all": True},
        "sensitivity": {"passed": True, "base_expectancy": 50.0, "all_positive": True, "cliff": False},
        "technical_checks": {
            "ast_scan": True,
            "strategy_contract_checks": True,
            "no_lookahead": True,
            "reproducible": True,
        },
        "evidence_run_ids": ["r1", "r2"],
    }


def test_gates_all_pass_with_good_inputs_and_fail_when_one_gate_breaks() -> None:
    inputs = _passing_inputs()
    report = evaluate_gates(**inputs)
    assert set(report["gates"]) == {f"G{i}" for i in range(1, 13)}
    assert report["passed"] is True, report["failed_gates"]

    bad_wf = dict(inputs)
    bad_wf["walk_forward"] = {"efficiency": 0.1, "positive_fraction": 0.2}
    report2 = evaluate_gates(**bad_wf)
    assert report2["passed"] is False
    assert "G5" in report2["failed_gates"]

    bad_sens = dict(inputs)
    bad_sens["sensitivity"] = {"passed": False, "base_expectancy": -1.0, "all_positive": False, "cliff": True}
    report3 = evaluate_gates(**bad_sens)
    assert "G8" in report3["failed_gates"]

    bad_tech = dict(inputs)
    bad_tech["technical_checks"] = {
        "ast_scan": True,
        "strategy_contract_checks": True,
        "no_lookahead": False,
        "reproducible": True,
    }
    report4 = evaluate_gates(**bad_tech)
    assert "G12" in report4["failed_gates"]


def test_cost_model_financing_prefers_swap_and_allows_credits() -> None:
    base = dict(
        venue="test",
        asset_class="forex",
        contract_size=100000.0,
        lot_step=0.01,
        spread_bps=1.0,
        commission_bps=0.0,
        slippage_base_bps=0.0,
        slippage_k_sqrt=0.0,
    )
    charged = CostModel(**base, swap_bps_per_day=8.0)
    credited = CostModel(**base, swap_bps_per_day=-3.0)
    assert charged.daily_financing_bps == 8.0
    assert credited.daily_financing_bps == -3.0
    with pytest.raises(CostModelError):
        CostModel(**base, funding_bps_per_day=2.0, swap_bps_per_day=3.0)


def test_metrics_count_distinct_regimes() -> None:
    from aat_strategy_lab.metrics import compute_metrics

    trades = _synthetic_trades()
    # Repeated labels should count once when measuring regime coverage.
    metrics = compute_metrics([(trades[0].entry_ts, 10000.0), (trades[-1].exit_ts, 10100.0)], trades, 10000.0)
    assert metrics["regime_cycles"] == 4
    assert len(metrics["regimes_traded"]) == 4


def test_g1_requires_minimum_history_even_when_regime_cycles_are_sufficient() -> None:
    inputs = _passing_inputs()
    inputs["train_metrics"]["data_years"] = 1.0
    inputs["oos_metrics"]["data_years"] = 1.5
    inputs["train_metrics"]["regime_cycles"] = 10
    inputs["oos_metrics"]["regime_cycles"] = 10
    report = evaluate_gates(**inputs)
    assert report["gates"]["G1"]["passed"] is False


def test_g5_rejects_walk_forward_with_no_trade_windows() -> None:
    inputs = _passing_inputs()
    inputs["walk_forward"]["no_trade_windows"] = 1
    report = evaluate_gates(**inputs)
    assert report["gates"]["G5"]["passed"] is False


def test_monte_carlo_reports_insufficient_data_for_small_samples() -> None:
    from aat_strategy_lab.montecarlo import run_monte_carlo

    report = run_monte_carlo(_synthetic_trades()[:10], n_samples=100, seed=3)
    assert report["status"] == "insufficient_data"
    assert report["p5_annual_return"] == -1.0


def test_intraday_annualization_respects_asset_class_sessions() -> None:
    from aat_strategy_lab.metrics import periods_per_year

    hourly = [(datetime(2024, 1, 1, tzinfo=UTC) + timedelta(hours=i), 10000.0 + i) for i in range(50)]
    assert periods_per_year(hourly, "forex") == pytest.approx(6048.0)
    assert periods_per_year(hourly, "equity") == pytest.approx(1638.0)
    assert periods_per_year(hourly, "crypto") == pytest.approx(8766.0)


def test_research_data_filter_rejects_bad_intraday_candles() -> None:
    start = datetime(2026, 12, 28, 1, 0, tzinfo=UTC)

    def bar(ts: datetime) -> Bar:
        return Bar(
            ts=ts,
            open=Decimal("1.0"),
            high=Decimal("1.2"),
            low=Decimal("0.8"),
            close=Decimal("1.1"),
            volume=Decimal("10"),
        )

    bars = [bar(start), bar(start + timedelta(minutes=15)), bar(start + timedelta(hours=1))]
    accepted, quality = filter_research_bars(
        bars, timeframe="1h", as_of=start + timedelta(hours=1, minutes=30)
    )
    assert [item.ts for item in accepted] == [start]
    assert quality == {"invalid_ohlc": 0, "misaligned_timestamps": 1, "incomplete_bars": 1}


def test_g7_rejects_stress_loss_above_policy_limit() -> None:
    inputs = _passing_inputs()
    inputs["stress"]["max_loss"] = 0.20
    inputs["stress"]["passed"] = True
    report = evaluate_gates(**inputs)
    assert report["gates"]["G7"]["passed"] is False


def test_g6_marks_small_monte_carlo_sample_as_insufficient() -> None:
    inputs = _passing_inputs()
    inputs["monte_carlo"]["status"] = "insufficient_data"
    report = evaluate_gates(**inputs)
    assert report["gates"]["G6"]["passed"] is False
    assert report["gates"]["G6"]["status"] == "insufficient_data"


def test_backtest_applies_swap_charges_and_credits() -> None:
    bars = make_bars(350)
    source, params, _ = breakout_source()
    common = dict(
        venue="test",
        asset_class="equity",
        spread_bps=0.0,
        commission_bps=0.0,
        slippage_base_bps=0.0,
        slippage_k_sqrt=0.0,
    )
    neutral = CostModel(**common)
    charged = CostModel(**common, swap_bps_per_day=8.0)
    credited = CostModel(**common, swap_bps_per_day=-8.0)
    baseline = run_backtest({"AAA": bars}, source, params, neutral)
    charge_result = run_backtest({"AAA": bars}, source, params, charged)
    credit_result = run_backtest({"AAA": bars}, source, params, credited)
    assert baseline.trades
    assert sum(trade.pnl for trade in charge_result.trades) < sum(trade.pnl for trade in baseline.trades)
    assert sum(trade.pnl for trade in credit_result.trades) > sum(trade.pnl for trade in baseline.trades)


def test_g1_unions_regime_coverage_across_train_and_oos() -> None:
    inputs = _passing_inputs()
    inputs["train_metrics"]["regimes_traded"] = ["bull"]
    inputs["oos_metrics"]["regimes_traded"] = ["bear"]
    inputs["train_metrics"]["regime_cycles"] = 1
    inputs["oos_metrics"]["regime_cycles"] = 1
    report = evaluate_gates(**inputs)
    assert report["gates"]["G1"]["passed"] is True


def test_monte_carlo_uses_portfolio_equity_curve_when_available() -> None:
    from aat_strategy_lab.montecarlo import run_monte_carlo

    trades = (_synthetic_trades() * 3)[:40]
    start = datetime(2024, 1, 1, tzinfo=UTC)
    curve = [(start + timedelta(hours=i), 10000.0 * (1.0001**i)) for i in range(50)]
    report = run_monte_carlo(trades, equity_curve=curve, data_years=1.0, n_samples=10, seed=7)
    assert report["status"] == "valid"
    assert report["return_source"] == "portfolio_equity_curve"
    assert report["n_observations"] == 49


def _fx_point(
    base: str,
    quote: str,
    rate: float,
    *,
    minutes_ago: int = 0,
    received_delay: int = 0,
):
    ts = datetime(2026, 1, 2, 12, 0, tzinfo=UTC) - timedelta(minutes=minutes_ago)
    return FXRatePoint(base, quote, rate, ts, ts + timedelta(minutes=received_delay))


def test_historical_fx_direct_inverse_and_cross_paths() -> None:
    book = HistoricalFXBook(
        [
            _fx_point("USD", "JPY", 150.0),
            _fx_point("EUR", "USD", 1.1),
        ]
    )
    converted, detail = book.convert(
        10.0,
        "JPY",
        "USD",
        as_of=datetime(2026, 1, 2, 12, 0, tzinfo=UTC),
        max_age=timedelta(minutes=5),
    )
    assert converted == pytest.approx(10.0 / 150.0)
    assert detail.path == ("JPY", "USD")
    cross, cross_detail = book.convert(
        2.0,
        "EUR",
        "JPY",
        as_of=datetime(2026, 1, 2, 12, 0, tzinfo=UTC),
        max_age=timedelta(minutes=5),
    )
    assert cross == pytest.approx(330.0)
    assert cross_detail.path == ("EUR", "USD", "JPY")


def test_historical_fx_rejects_future_unreceived_and_stale_rates() -> None:
    instant = datetime(2026, 1, 2, 12, 0, tzinfo=UTC)
    future_book = HistoricalFXBook(
        [
            _fx_point("USD", "JPY", 150.0, received_delay=1),
            FXRatePoint("USD", "JPY", 155.0, instant + timedelta(minutes=1), instant + timedelta(minutes=1)),
        ]
    )
    with pytest.raises(FXConversionError):
        future_book.convert(100.0, "JPY", "USD", as_of=instant, max_age=timedelta(minutes=5))
    stale_book = HistoricalFXBook([_fx_point("USD", "JPY", 150.0, minutes_ago=30)])
    with pytest.raises(FXConversionError):
        stale_book.convert(100.0, "JPY", "USD", as_of=instant, max_age=timedelta(minutes=5))


def test_historical_fx_same_currency_is_identity() -> None:
    amount, detail = HistoricalFXBook([]).convert(
        12.5,
        "USD",
        "USD",
        as_of=datetime(2026, 1, 2, 12, 0, tzinfo=UTC),
        max_age=timedelta(minutes=1),
    )
    assert amount == 12.5
    assert detail.rate == 1.0


def test_cost_model_resolution_is_exact_by_venue_and_symbol() -> None:
    model = CostModel(
        venue="forexer",
        asset_class="forex",
        contract_size=100000.0,
        lot_step=0.01,
        spread_bps=1.0,
        commission_bps=0.2,
        slippage_base_bps=0.1,
        slippage_k_sqrt=0.0,
    )
    models = {("forexer", "EURUSD"): model}
    assert resolve_instrument_cost_model(models, venue="Forexer", symbol="eurusd") is model
    # Lookup normalizes both the requested pair and the configured mapping keys.
    lowercase_key_models = {(" FOREXer ", " eurusd "): model}
    assert resolve_instrument_cost_model(lowercase_key_models, venue="forexer", symbol="EURUSD") is model
    with pytest.raises(CostModelError, match="multiple cost models"):
        resolve_instrument_cost_model(
            {("forexer", "EURUSD"): model, (" FOREXER ", " eurusd "): model},
            venue="forexer",
            symbol="EURUSD",
        )
    with pytest.raises(CostModelError):
        resolve_instrument_cost_model(models, venue="yahoo", symbol="EURUSD")
    with pytest.raises(CostModelError):
        resolve_instrument_cost_model(models, venue="forexer", symbol="GBPUSD")


def test_backtest_market_context_resolves_symbol_costs_and_point_in_time_fx() -> None:
    first = datetime(2026, 1, 2, 12, 0, tzinfo=UTC)
    second = first + timedelta(hours=1)
    model = CostModel(
        venue="forexer",
        asset_class="forex",
        contract_size=100000.0,
        lot_step=0.01,
        spread_bps=1.2,
        commission_bps=0.3,
        slippage_base_bps=0.1,
        slippage_k_sqrt=0.0,
    )
    context = BacktestMarketContext(
        instruments={"EURJPY": InstrumentMarketSpec(symbol="EURJPY", venue="forexer", quote_currency="JPY")},
        cost_models={("forexer", "eurjpy"): model},
        fx_book=HistoricalFXBook(
            [
                FXRatePoint("USD", "JPY", 150.0, first, first),
                FXRatePoint("USD", "JPY", 160.0, second, second),
            ]
        ),
        account_currency="USD",
        max_fx_age=timedelta(hours=2),
    )

    assert context.cost_for("EURJPY") is model
    assert context.fx_rate_for("EURJPY", as_of=first) == pytest.approx(1.0 / 150.0)
    assert context.fx_rate_for("EURJPY", as_of=second) == pytest.approx(1.0 / 160.0)


def test_backtest_market_context_fails_closed_for_missing_cost_or_stale_fx() -> None:
    instant = datetime(2026, 1, 2, 12, 0, tzinfo=UTC)
    model = CostModel(
        venue="forexer",
        asset_class="forex",
        contract_size=100000.0,
        lot_step=0.01,
        spread_bps=1.0,
        commission_bps=0.0,
        slippage_base_bps=0.0,
        slippage_k_sqrt=0.0,
    )
    context = BacktestMarketContext(
        instruments={"EURJPY": InstrumentMarketSpec(symbol="EURJPY", venue="Forexer", quote_currency="JPY")},
        cost_models={("forexer", "eurjpy"): model},
        fx_book=HistoricalFXBook([FXRatePoint("USD", "JPY", 150.0, instant - timedelta(hours=3), instant)]),
        account_currency="USD",
        max_fx_age=timedelta(minutes=30),
    )
    with pytest.raises(FXConversionError):
        context.fx_rate_for("EURJPY", as_of=instant)

    missing_cost = BacktestMarketContext(
        instruments=context.instruments,
        cost_models={},
        fx_book=context.fx_book,
        account_currency="USD",
        max_fx_age=timedelta(minutes=30),
    )
    with pytest.raises(CostModelError):
        missing_cost.cost_for("EURJPY")


def test_portfolio_backtest_converts_realized_pnl_at_exit_fx_and_uses_per_symbol_costs() -> None:
    bars = make_bars(350)
    source, params, _ = breakout_source()
    model = CostModel(
        venue="test",
        asset_class="forex",
        contract_size=100000.0,
        lot_step=0.01,
        spread_bps=0.0,
        commission_bps=0.0,
        slippage_base_bps=0.0,
        slippage_k_sqrt=0.0,
    )
    change_ts = bars[180].ts
    second_model = CostModel(
        venue="test",
        asset_class="forex",
        contract_size=100000.0,
        lot_step=0.01,
        spread_bps=4.0,
        commission_bps=0.2,
        slippage_base_bps=0.1,
        slippage_k_sqrt=0.0,
    )
    context = BacktestMarketContext(
        instruments={
            "EURJPY": InstrumentMarketSpec(
                symbol="EURJPY",
                venue="test",
                quote_currency="JPY",
                contract_size=100000.0,
                tick_size=0.01,
                volume_step=0.01,
            ),
            "GBPJPY": InstrumentMarketSpec(
                symbol="GBPJPY",
                venue="test",
                quote_currency="JPY",
                contract_size=100000.0,
                tick_size=0.01,
                volume_step=0.01,
            ),
        },
        cost_models={("test", "EURJPY"): model, ("test", "GBPJPY"): second_model},
        fx_book=HistoricalFXBook(
            [
                FXRatePoint("USD", "JPY", 150.0, bars[0].ts, bars[0].ts),
                FXRatePoint("USD", "JPY", 160.0, change_ts, change_ts),
            ]
        ),
        account_currency="USD",
        max_fx_age=timedelta(days=400),
    )
    result = run_backtest(
        {"EURJPY": bars, "GBPJPY": bars},
        source,
        params,
        model,
        market_context=context,
    )
    assert result.trades
    assert result.cost_model["per_symbol"]["EURJPY"]["spread_bps"] == 0.0
    assert result.cost_model["per_symbol"]["GBPJPY"]["spread_bps"] == 4.0
    for trade in result.trades:
        entry_fx = context.fx_rate_for(trade.symbol, as_of=trade.entry_ts)
        exit_fx = context.fx_rate_for(trade.symbol, as_of=trade.exit_ts)
        quote_pnl = (
            trade.qty * (trade.exit_price - trade.entry_price)
            if trade.side == "long"
            else trade.qty * (trade.entry_price - trade.exit_price)
        )
        assert trade.fx_rate == pytest.approx(entry_fx)
        assert trade.pnl == pytest.approx(quote_pnl * 100000.0 * exit_fx)

    single_result = run_backtest(
        {"EURJPY": bars},
        source,
        params,
        model,
        market_context=context,
    )
    assert single_result.trades
    for trade in single_result.trades:
        exit_fx = context.fx_rate_for(trade.symbol, as_of=trade.exit_ts)
        quote_pnl = (
            trade.qty * (trade.exit_price - trade.entry_price)
            if trade.side == "long"
            else trade.qty * (trade.entry_price - trade.exit_price)
        )
        assert trade.pnl == pytest.approx(quote_pnl * 100000.0 * exit_fx)


def test_market_context_factory_loads_explicit_costs_and_allowlisted_fx_history() -> None:
    instant = datetime(2026, 12, 25, 12, 0, tzinfo=UTC)
    instrument = Instrument(
        instrument_id="fx-usdjpy",
        symbol="USD-JPY",
        asset_class="forex",
        venue="yahoo",
        venue_symbol="USDJPY=X",
        tick_size=Decimal("0.001"),
        lot_step=Decimal("0.01"),
        contract_size=Decimal("100000"),
        min_notional=Decimal("0"),
        base_ccy="USD",
        quote_ccy="JPY",
    )
    observation = FXRateObservation(
        base_currency="USD",
        quote_currency="JPY",
        rate=150.0,
        timestamp=instant - timedelta(hours=1),
        received_at=instant + timedelta(days=3650),
        symbol="USD-JPY",
        venue="yahoo",
    )

    class FakeGateway:
        def __init__(self) -> None:
            self.requested_venues: list[str] = []

        def list_instruments(self) -> list[Instrument]:
            return [instrument]

        def get_fx_rate_observations(self, **kwargs: Any) -> list[FXRateObservation]:
            self.requested_venues.append(str(kwargs["venue"]))
            return [observation] if kwargs["venue"] == "yahoo" else []

        def get_bars(self, **kwargs: Any) -> list[Bar]:
            return [
                Bar(
                    ts=instant,
                    open=Decimal("150"),
                    high=Decimal("151"),
                    low=Decimal("149"),
                    close=Decimal("150"),
                    volume=Decimal("1000"),
                )
            ]

    gateway = FakeGateway()
    context = build_market_context_from_gateway(
        gateway,  # type: ignore[arg-type]
        symbols=("USD-JPY",),
        timeframe="1h",
        as_of=instant,
        config={
            "account_currency": "USD",
            "require_broker_specification": False,
            "max_fx_age_seconds": 7200,
            "fx_timeframe": "1h",
            "fx_venues": ["yahoo"],
            "cost_models": [
                {
                    "venue": "yahoo",
                    "symbol": "USD-JPY",
                    "model": {
                        "venue": "yahoo",
                        "asset_class": "forex",
                        "contract_size": 100000,
                        "spread_bps": 0.0,
                        "commission_bps": 0.0,
                        "slippage_base_bps": 0.0,
                        "slippage_k_sqrt": 0.0,
                        "min_volume": 0.01,
                        "max_volume": 100.0,
                    },
                }
            ],
        },
    )
    assert gateway.requested_venues == ["yahoo"]
    assert context.cost_for("USD-JPY").venue == "yahoo"
    assert context.cost_for("USD-JPY").contract_size == 100000.0
    assert context.cost_for("USD-JPY").lot_step == 0.01
    assert context.cost_for("USD-JPY").base_currency == "USD"
    assert context.cost_for("USD-JPY").quote_currency == "JPY"
    assert context.cost_for("USD-JPY").account_currency == "USD"
    assert context.cost_for("USD-JPY").min_volume == 0.01
    assert context.fx_rate_for("USD-JPY", as_of=instant) == pytest.approx(1 / 150.0)


def test_market_context_factory_rejects_missing_per_symbol_cost_model() -> None:
    instant = datetime(2026, 12, 25, 12, 0, tzinfo=UTC)
    instrument = Instrument(
        instrument_id="fx-usdjpy",
        symbol="USD-JPY",
        asset_class="forex",
        venue="yahoo",
        venue_symbol="USDJPY=X",
        tick_size=Decimal("0.001"),
        lot_step=Decimal("0.01"),
        contract_size=Decimal("1"),
        min_notional=Decimal("0"),
        base_ccy="USD",
        quote_ccy="JPY",
    )

    class FakeGateway:
        def list_instruments(self) -> list[Instrument]:
            return [instrument]

        def get_fx_rate_observations(self, **kwargs: Any) -> list[FXRateObservation]:
            return []

    with pytest.raises(MarketContextConfigError, match="missing explicit cost model"):
        build_market_context_from_gateway(
            FakeGateway(),  # type: ignore[arg-type]
            symbols=("USD-JPY",),
            timeframe="1h",
            as_of=instant,
            config={
                "account_currency": "USD",
                "require_broker_specification": False,
                "max_fx_age_seconds": 7200,
                "fx_venues": ["yahoo"],
                "cost_models": [],
            },
        )


def test_market_context_factory_selects_forexer_instrument_when_symbol_exists_on_multiple_venues() -> None:
    instant = datetime(2026, 12, 29, 12, 0, tzinfo=UTC)
    yahoo = Instrument(
        instrument_id="yahoo-eurusd",
        symbol="EUR-USD",
        asset_class="forex",
        venue="yahoo",
        venue_symbol="EURUSD=X",
        tick_size=Decimal("0.0001"),
        lot_step=Decimal("0.01"),
        contract_size=Decimal("1"),
        min_notional=Decimal("0"),
        base_ccy="EUR",
        quote_ccy="USD",
    )
    forexer = Instrument(
        instrument_id="forexer-eurusd",
        symbol="EUR-USD",
        asset_class="forex",
        venue="forexer",
        venue_symbol="EURUSD",
        tick_size=Decimal("0.00001"),
        lot_step=Decimal("0.01"),
        contract_size=Decimal("100000"),
        min_notional=Decimal("0"),
        base_ccy="EUR",
        quote_ccy="USD",
    )

    class FakeGateway:
        def list_instruments(self) -> list[Instrument]:
            return [yahoo, forexer]

        def get_fx_rate_observations(self, **kwargs: Any) -> list[FXRateObservation]:
            return []

    context = build_market_context_from_gateway(
        FakeGateway(),  # type: ignore[arg-type]
        symbols=("EUR-USD",),
        timeframe="1h",
        as_of=instant,
        config={
            "account_currency": "USD",
            "require_broker_specification": False,
            "max_fx_age_seconds": 7200,
            "fx_venues": ["yahoo"],
            "cost_models": [
                {
                    "venue": "forexer",
                    "symbol": "EUR-USD",
                    "model": {
                        "venue": "forexer",
                        "asset_class": "forex",
                        "contract_size": 100000,
                        "spread_bps": 1.0,
                        "commission_bps": 0.0,
                        "slippage_base_bps": 0.0,
                        "slippage_k_sqrt": 0.0,
                        "min_volume": 0.01,
                        "max_volume": 50.0,
                    },
                }
            ],
        },
    )

    assert context.instruments["EUR-USD"].venue == "forexer"
    assert context.cost_for("EUR-USD").venue == "forexer"
    assert context.cost_for("EUR-USD").contract_size == 100000.0
    assert context.cost_for("EUR-USD").lot_step == 0.01


def test_research_uses_explicit_market_context_costs_for_gold() -> None:
    model = CostModel(
        venue="forexer",
        asset_class="gold",
        spread_bps=1.5114,
        commission_bps=0.5,
        slippage_base_bps=0.25,
        slippage_k_sqrt=2.5,
        contract_size=100.0,
        lot_step=0.01,
        min_volume=0.01,
        max_volume=0.0,
        quote_currency="USD",
        account_currency="USD",
    )
    context = BacktestMarketContext(
        instruments={
            "XAU-USD": InstrumentMarketSpec(symbol="XAU-USD", venue="forexer", quote_currency="USD")
        },
        cost_models={("forexer", "XAU-USD"): model},
        fx_book=HistoricalFXBook([]),
        account_currency="USD",
        max_fx_age=timedelta(days=3),
    )
    assert _resolve_research_cost_model("gold", ("XAU-USD",), context) is model
    assert spec_from_family("gold_trend", "trend_following", "gold").asset_class == "gold"


@pytest.mark.parametrize(
    ("asset_class", "symbol"),
    [("forex", "EUR-USD"), ("gold", "XAU-USD"), ("crypto", "BTC-USD")],
)
def test_market_specific_research_requires_explicit_market_context(asset_class: str, symbol: str) -> None:
    with pytest.raises(ValueError, match="requires --market-config"):
        _resolve_research_cost_model(asset_class, (symbol,), None)


def _session_strategy_context() -> dict[str, Any]:
    return {
        "active_sessions": ["london"],
        "session_levels": {
            "asia": {"high": 101.0, "low": 99.0},
            "london": {"high": 102.5, "low": 100.5},
        },
        "adr_consumed_fraction": 0.3,
        "previous_day": {"high": 102.0, "low": 98.0},
    }


def _run_session_strategy(
    family: str,
    context: dict[str, Any],
    *,
    opens: list[float],
    highs: list[float],
    lows: list[float],
    closes: list[float],
) -> dict[str, Any] | None:
    spec = spec_from_family(f"{family}_test", family, "forex")
    strategy = instantiate_strategy(generate_strategy_code(spec), {})
    state: dict[str, Any] = {}
    base = {
        "index": 0,
        "opens": [opens[0]],
        "highs": [highs[0]],
        "lows": [lows[0]],
        "closes": [closes[0]],
        "state": state,
        "in_position": False,
        "session_context": context,
    }
    strategy.on_bar(base)
    base.update(
        {
            "index": 1,
            "opens": opens,
            "highs": highs,
            "lows": lows,
            "closes": closes,
        }
    )
    return strategy.on_bar(base)


def test_london_momentum_is_independent_and_requires_session_context() -> None:
    spec = spec_from_family("london", "london_momentum", "forex")
    assert spec.template == "london_momentum"
    signal = _run_session_strategy(
        "london_momentum",
        _session_strategy_context(),
        opens=[100.0, 101.0],
        highs=[100.5, 102.5],
        lows=[99.5, 100.5],
        closes=[100.0, 102.0],
    )
    assert signal is not None
    assert signal["direction"] == "long"
    assert signal["rationale_code"] == "london_momentum_long"
    assert (
        _run_session_strategy(
            "london_momentum",
            {},
            opens=[100.0, 101.0],
            highs=[100.5, 102.5],
            lows=[99.5, 100.5],
            closes=[100.0, 102.0],
        )
        is None
    )


def test_new_york_continuation_requires_completed_london_session() -> None:
    context = _session_strategy_context()
    context["active_sessions"] = ["new_york"]
    context["session_levels"]["london"] = {"high": 101.5, "low": 99.5}
    signal = _run_session_strategy(
        "new_york_continuation",
        context,
        opens=[100.0, 101.5],
        highs=[100.5, 102.5],
        lows=[99.5, 101.0],
        closes=[100.0, 102.0],
    )
    assert signal is not None
    assert signal["direction"] == "long"
    assert signal["rationale_code"] == "new_york_continuation_long"

    context["active_sessions"] = ["london", "new_york"]
    assert (
        _run_session_strategy(
            "new_york_continuation",
            context,
            opens=[100.0, 101.5],
            highs=[100.5, 102.5],
            lows=[99.5, 101.0],
            closes=[100.0, 102.0],
        )
        is None
    )


def test_session_reversal_requires_prior_day_sweep_and_reclaim() -> None:
    context = _session_strategy_context()
    context["active_sessions"] = ["new_york"]
    signal = _run_session_strategy(
        "session_reversal",
        context,
        opens=[100.0, 102.5],
        highs=[100.5, 103.5],
        lows=[99.5, 100.0],
        closes=[100.0, 101.5],
    )
    assert signal is not None
    assert signal["direction"] == "short"
    assert signal["rationale_code"] == "session_reversal_prior_high_sweep"


def test_session_strategy_families_reject_equity_asset_class() -> None:
    with pytest.raises(ValueError, match="requires session context"):
        spec_from_family("invalid_session_asset", "london_momentum", "equity")
