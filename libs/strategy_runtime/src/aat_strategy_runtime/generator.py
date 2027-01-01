"""Deterministic strategy generator: structured spec -> versioned artifact (docs/07 §2, §7).

Only approved templates in `blocks.py` can be generated. No free-form LLM code is
written or executed; the generator fills fixed templates from validated parameters.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from aat_strategy_runtime.blocks import (
    ALLOWED_ASSET_CLASSES,
    ALLOWED_FAMILIES,
    FAMILY_TO_TEMPLATE,
    PARAM_RANGES,
    SESSION_CONTEXT_ASSET_CLASSES,
    SESSION_CONTEXT_FAMILIES,
    param_schema,
)
from aat_strategy_runtime.sandbox import scan_source

GENERATOR_VERSION = "strategy_generator:v1"


@dataclass(frozen=True)
class StrategySpec:
    name: str
    family: str
    asset_class: str
    template: str
    params: dict[str, Any] = field(default_factory=dict)
    rationale: str = ""

    def defaults(self) -> dict[str, Any]:
        return {k: v["default"] for k, v in PARAM_RANGES[self.template].items()}


def spec_from_family(name: str, family: str, asset_class: str, rationale: str = "") -> StrategySpec:
    if family not in ALLOWED_FAMILIES:
        raise ValueError(f"unknown strategy family: {family}")
    if asset_class not in ALLOWED_ASSET_CLASSES:
        raise ValueError(f"unknown asset class: {asset_class}")
    if family in SESSION_CONTEXT_FAMILIES and asset_class not in SESSION_CONTEXT_ASSET_CLASSES:
        supported = ", ".join(sorted(SESSION_CONTEXT_ASSET_CLASSES))
        raise ValueError(f"{family} requires session context for one of: {supported}")
    template = FAMILY_TO_TEMPLATE[family]
    defaults = {k: v["default"] for k, v in PARAM_RANGES[template].items()}
    return StrategySpec(
        name=name,
        family=family,
        asset_class=asset_class,
        template=template,
        params=defaults,
        rationale=rationale,
    )


def validate_params(template: str, params: dict[str, Any]) -> dict[str, Any]:
    ranges = PARAM_RANGES[template]
    merged: dict[str, Any] = {k: v["default"] for k, v in ranges.items()}
    for key, value in params.items():
        if key not in ranges:
            raise ValueError(f"unknown parameter: {key}")
        spec = ranges[key]
        if spec["type"] == "int":
            if not isinstance(value, int) or isinstance(value, bool):
                raise ValueError(f"parameter {key} must be int")
        else:
            if not isinstance(value, int | float) or isinstance(value, bool):
                raise ValueError(f"parameter {key} must be number")
        if float(value) < float(spec["low"]) or float(value) > float(spec["high"]):
            raise ValueError(f"parameter {key}={value} outside [{spec['low']}, {spec['high']}]")
        merged[key] = int(value) if spec["type"] == "int" else float(value)
    if "fast" in merged and "slow" in merged and merged["fast"] >= merged["slow"]:
        raise ValueError("fast must be smaller than slow")
    if template == "price_action_structure":
        max_score = (
            merged["structure_weight"]
            + merged["liquidity_weight"]
            + merged["fvg_weight"]
            + merged["order_block_weight"]
            + merged["supply_demand_weight"]
            + merged["choch_weight"]
            + merged["candle_weight"]
        )
        if merged["score_threshold"] > max_score:
            raise ValueError("score_threshold cannot exceed the sum of scoring weights")
    return merged


def _py_repr(value: Any) -> str:
    """Deterministic Python literal (JSON booleans/null are not valid Python names)."""
    if isinstance(value, dict):
        items = ", ".join(
            f"{_py_repr(k)}: {_py_repr(v)}" for k, v in sorted(value.items(), key=lambda kv: str(kv[0]))
        )
        return "{" + items + "}"
    if isinstance(value, list | tuple):
        return "[" + ", ".join(_py_repr(v) for v in value) + "]"
    return repr(value)


def _params_block(template: str) -> str:
    defaults = {k: v["default"] for k, v in PARAM_RANGES[template].items()}
    schema = param_schema(template)
    return (
        f"    params_schema = {_py_repr(schema)}\n"
        f"    DEFAULTS = {_py_repr(defaults)}\n\n"
        "    def __init__(self, params):\n"
        "        merged = dict(self.DEFAULTS)\n"
        "        if params:\n"
        "            for k in params:\n"
        "                if k in merged:\n"
        "                    merged[k] = params[k]\n"
        "        self.p = merged\n"
    )


_COMMON_INIT = """
    def _update(self, ctx):
        closes = ctx["closes"]
        highs = ctx["highs"]
        lows = ctx["lows"]
        st = ctx["state"]
        p = self.p
        i = ctx["index"]
        c = closes[-1]
        h = highs[-1]
        l = lows[-1]
        if i == 0 or "ema_fast" not in st:
            st["ema_fast"] = c
            st["ema_slow"] = c
            st["ema_exit"] = c
            st["prev_fast"] = c
            st["prev_slow"] = c
            st["prev_close"] = c
            st["adx_prev_high"] = h
            st["adx_prev_low"] = l
            st["adx_plus_dm_sum"] = 0.0
            st["adx_minus_dm_sum"] = 0.0
            st["adx_tr_sum"] = 0.0
            st["adx_plus_dm"] = 0.0
            st["adx_minus_dm"] = 0.0
            st["adx_dx_sum"] = 0.0
            st["adx_dx_count"] = 0
            st["adx"] = 0.0
            st["plus_di"] = 0.0
            st["minus_di"] = 0.0
            st["adx_ready"] = False
            st["rsi_avg_gain"] = 0.0
            st["rsi_avg_loss"] = 0.0
            st["rsi_gain_sum"] = 0.0
            st["rsi_loss_sum"] = 0.0
            st["atr"] = h - l
            st["atr_sum"] = h - l
            st["rsi_prev"] = c
            st["bars_seen"] = 1
            st["rsi"] = 50.0
            st["cross_up"] = False
            st["cross_down"] = False
            return
        af = 2.0 / (p["fast"] + 1.0) if "fast" in p else 0.0
        aslow = 2.0 / (p["slow"] + 1.0) if "slow" in p else 0.0
        if af > 0.0:
            st["ema_fast"] = st["ema_fast"] + af * (c - st["ema_fast"])
            st["ema_slow"] = st["ema_slow"] + aslow * (c - st["ema_slow"])
        if "ema_exit" in p:
            ae = 2.0 / (p["ema_exit"] + 1.0)
            st["ema_exit"] = st["ema_exit"] + ae * (c - st["ema_exit"])
        delta = c - st["rsi_prev"]
        gain = delta if delta > 0 else 0.0
        loss = -delta if delta < 0 else 0.0
        n = st["bars_seen"]
        period = int(p.get("rsi_period", 14))
        if n < period:
            st["rsi_gain_sum"] = st["rsi_gain_sum"] + gain
            st["rsi_loss_sum"] = st["rsi_loss_sum"] + loss
        elif n == period:
            st["rsi_gain_sum"] = st["rsi_gain_sum"] + gain
            st["rsi_loss_sum"] = st["rsi_loss_sum"] + loss
            st["rsi_avg_gain"] = st["rsi_gain_sum"] / period
            st["rsi_avg_loss"] = st["rsi_loss_sum"] / period
        else:
            st["rsi_avg_gain"] = (st["rsi_avg_gain"] * (period - 1) + gain) / period
            st["rsi_avg_loss"] = (st["rsi_avg_loss"] * (period - 1) + loss) / period
        if st["rsi_avg_loss"] == 0.0:
            st["rsi"] = 100.0 if st["rsi_avg_gain"] > 0.0 else 50.0
        else:
            rs = st["rsi_avg_gain"] / st["rsi_avg_loss"]
            st["rsi"] = 100.0 - 100.0 / (1.0 + rs)
        tr = max(h - l, abs(h - st["prev_close"]), abs(l - st["prev_close"]))
        atr_period = int(p.get("atr_period", 14))
        if n < atr_period:
            st["atr_sum"] = st["atr_sum"] + tr
            st["atr"] = st["atr_sum"] / n if n > 0 else tr
        elif n == atr_period:
            st["atr_sum"] = st["atr_sum"] + tr
            st["atr"] = st["atr_sum"] / atr_period
        else:
            st["atr"] = (st["atr"] * (atr_period - 1) + tr) / atr_period
        if "adx_period" in p:
            # Wilder Directional Movement / ADX. All values use only the current
            # closed bar and prior state, so this is causal and safe for streaming.
            adx_period = int(p.get("adx_period", 14))
            up_move = h - st["adx_prev_high"]
            down_move = st["adx_prev_low"] - l
            plus_dm = up_move if up_move > down_move and up_move > 0.0 else 0.0
            minus_dm = down_move if down_move > up_move and down_move > 0.0 else 0.0
            if n <= adx_period:
                st["adx_plus_dm_sum"] += plus_dm
                st["adx_minus_dm_sum"] += minus_dm
                st["adx_tr_sum"] += tr
                if n == adx_period:
                    st["adx_plus_dm"] = st["adx_plus_dm_sum"]
                    st["adx_minus_dm"] = st["adx_minus_dm_sum"]
                    st["adx_tr"] = st["adx_tr_sum"]
            else:
                st["adx_plus_dm"] = st["adx_plus_dm"] - st["adx_plus_dm"] / adx_period + plus_dm
                st["adx_minus_dm"] = st["adx_minus_dm"] - st["adx_minus_dm"] / adx_period + minus_dm
                st["adx_tr"] = st["adx_tr"] - st["adx_tr"] / adx_period + tr
            if n >= adx_period and st["adx_tr"] > 0.0:
                st["plus_di"] = 100.0 * st["adx_plus_dm"] / st["adx_tr"]
                st["minus_di"] = 100.0 * st["adx_minus_dm"] / st["adx_tr"]
                di_total = st["plus_di"] + st["minus_di"]
                dx = 100.0 * abs(st["plus_di"] - st["minus_di"]) / di_total if di_total > 0.0 else 0.0
                if not st["adx_ready"]:
                    if st["adx_dx_count"] < adx_period:
                        st["adx_dx_sum"] += dx
                        st["adx_dx_count"] += 1
                    if st["adx_dx_count"] == adx_period:
                        st["adx"] = st["adx_dx_sum"] / adx_period
                        st["adx_ready"] = True
                else:
                    st["adx"] = (st["adx"] * (adx_period - 1) + dx) / adx_period
            st["adx_prev_high"] = h
            st["adx_prev_low"] = l
        st["cross_up"] = st["ema_fast"] > st["ema_slow"] and st["prev_fast"] <= st["prev_slow"]
        st["cross_down"] = st["ema_fast"] < st["ema_slow"] and st["prev_fast"] >= st["prev_slow"]
        st["prev_fast"] = st["ema_fast"]
        st["prev_slow"] = st["ema_slow"]
        st["rsi_prev"] = c
        st["prev_close"] = c
        st["bars_seen"] = n + 1
"""

_EMA_ON_BAR = """
    def on_bar(self, ctx):
        self._update(ctx)
        st = ctx["state"]
        p = self.p
        if ctx.get("in_position", False):
            return None
        if st["bars_seen"] < p["slow"] + 2:
            return None
        rsi = st["rsi"]
        atr = st["atr"]
        if atr <= 0.0:
            return None
        if st["cross_up"] and rsi < p["rsi_buy"]:
            return {
                "direction": "long",
                "stop_distance": atr * p["atr_stop"],
                "take_profit_distance": atr * p["take_profit_atr"],
                "rationale_code": "ema_cross_up",
            }
        if st["cross_down"] and rsi > p["rsi_sell"]:
            return {
                "direction": "short",
                "stop_distance": atr * p["atr_stop"],
                "take_profit_distance": atr * p["take_profit_atr"],
                "rationale_code": "ema_cross_down",
            }
        return None

    def on_position(self, ctx):
        st = ctx["state"]
        p = self.p
        side = ctx["side"]
        if ctx["bars_held"] >= p["max_bars"]:
            return {"action": "exit", "reason": "time"}
        if side == "long" and st["cross_down"]:
            return {"action": "exit", "reason": "signal"}
        if side == "short" and st["cross_up"]:
            return {"action": "exit", "reason": "signal"}
        return None
"""

_BREAKOUT_ON_BAR = """
    def on_bar(self, ctx):
        self._update(ctx)
        st = ctx["state"]
        p = self.p
        closes = ctx["closes"]
        highs = ctx["highs"]
        lows = ctx["lows"]
        st["ema_slow"] = st["ema_exit"]
        if ctx.get("in_position", False):
            return None
        if st["bars_seen"] < max(p["lookback"], p["ema_exit"]) + 2:
            return None
        lookback = p["lookback"]
        hh = max(highs[-(lookback + 1):-1])
        ll = min(lows[-(lookback + 1):-1])
        c = closes[-1]
        rsi = st["rsi"]
        atr = st["atr"]
        if atr <= 0.0:
            return None
        if c > hh and rsi < p["rsi_buy"]:
            return {
                "direction": "long",
                "stop_distance": atr * p["atr_stop"],
                "take_profit_distance": atr * p["take_profit_atr"],
                "rationale_code": "breakout_long",
            }
        if c < ll and rsi > p["rsi_sell"]:
            return {
                "direction": "short",
                "stop_distance": atr * p["atr_stop"],
                "take_profit_distance": atr * p["take_profit_atr"],
                "rationale_code": "breakout_short",
            }
        return None

    def on_position(self, ctx):
        st = ctx["state"]
        p = self.p
        side = ctx["side"]
        closes = ctx["closes"]
        if ctx["bars_held"] >= p["max_bars"]:
            return {"action": "exit", "reason": "time"}
        if side == "long" and closes[-1] < st["ema_exit"]:
            return {"action": "exit", "reason": "signal"}
        if side == "short" and closes[-1] > st["ema_exit"]:
            return {"action": "exit", "reason": "signal"}
        return None
"""

_MOMENTUM_ON_BAR = """
    def on_bar(self, ctx):
        self._update(ctx)
        st = ctx["state"]
        p = self.p
        closes = ctx["closes"]
        lookback = p["momentum_lookback"]
        atr = st["atr"]
        if len(closes) <= lookback or atr <= 0.0:
            return None
        impulse = closes[-1] - closes[-1 - lookback]
        impulse_atr = impulse / atr
        previous = st.get("momentum_atr_units", 0.0)
        st["momentum_atr_units"] = impulse_atr
        threshold = p["momentum_atr_threshold"]
        if ctx.get("in_position", False):
            return None
        if previous < threshold <= impulse_atr:
            return {
                "direction": "long",
                "stop_distance": atr * p["atr_stop"],
                "take_profit_distance": atr * p["take_profit_atr"],
                "rationale_code": "atr_momentum_long",
            }
        if previous > -threshold >= impulse_atr:
            return {
                "direction": "short",
                "stop_distance": atr * p["atr_stop"],
                "take_profit_distance": atr * p["take_profit_atr"],
                "rationale_code": "atr_momentum_short",
            }
        return None

    def on_position(self, ctx):
        st = ctx["state"]
        side = ctx["side"]
        if ctx["bars_held"] >= self.p["max_bars"]:
            return {"action": "exit", "reason": "time"}
        impulse_atr = st.get("momentum_atr_units")
        if impulse_atr is None:
            return None
        if side == "long" and impulse_atr <= 0.0:
            return {"action": "exit", "reason": "momentum_reversal"}
        if side == "short" and impulse_atr >= 0.0:
            return {"action": "exit", "reason": "momentum_reversal"}
        return None
"""


_MEANREV_ON_BAR = """
    def on_bar(self, ctx):
        self._update(ctx)
        st = ctx["state"]
        p = self.p
        closes = ctx["closes"]
        if ctx.get("in_position", False):
            return None
        if st["bars_seen"] < max(p["ma_period"], p["rsi_period"]) + 2:
            return None
        ma = sum(closes[-p["ma_period"]:]) / p["ma_period"]
        c = closes[-1]
        rsi = st["rsi"]
        atr = st["atr"]
        if atr <= 0.0:
            return None
        if rsi < p["oversold"] and c > ma:
            return {
                "direction": "long",
                "stop_distance": atr * p["atr_stop"],
                "take_profit_distance": atr * p["take_profit_atr"],
                "rationale_code": "rsi_reversion_long",
            }
        if rsi > p["overbought"] and c < ma:
            return {
                "direction": "short",
                "stop_distance": atr * p["atr_stop"],
                "take_profit_distance": atr * p["take_profit_atr"],
                "rationale_code": "rsi_reversion_short",
            }
        return None

    def on_position(self, ctx):
        st = ctx["state"]
        p = self.p
        side = ctx["side"]
        if ctx["bars_held"] >= p["max_bars"]:
            return {"action": "exit", "reason": "time"}
        if side == "long" and st["rsi"] > 50.0:
            return {"action": "exit", "reason": "signal"}
        if side == "short" and st["rsi"] < 50.0:
            return {"action": "exit", "reason": "signal"}
        return None
"""

_ASIA_RANGE_ON_BAR = """
    def on_bar(self, ctx):
        self._update(ctx)
        st = ctx["state"]
        p = self.p
        if ctx.get("in_position", False) or st["atr"] <= 0.0:
            return None
        session = ctx.get("session_context")
        if not isinstance(session, dict):
            return None
        active = session.get("active_sessions", [])
        if not isinstance(active, list) or "london" not in active or "new_york" in active:
            return None
        levels = session.get("session_levels", {})
        asia = levels.get("asia", {}) if isinstance(levels, dict) else {}
        if not isinstance(asia, dict):
            return None
        asia_high, asia_low = asia.get("high"), asia.get("low")
        adr = session.get("adr")
        if not all(isinstance(v, (int, float)) and math.isfinite(float(v)) for v in (asia_high, asia_low, adr)):
            return None
        if asia_high <= asia_low or adr <= 0.0:
            return None
        range_width = float(asia_high) - float(asia_low)
        if range_width < 0.2 * float(adr) or range_width > 0.6 * float(adr):
            return None
        c = ctx["closes"][-1]
        mid = (float(asia_high) + float(asia_low)) / 2.0
        if c > float(asia_high):
            stop_distance = c - mid
            if stop_distance <= 0.0:
                return None
            return {
                "direction": "long",
                "stop_distance": stop_distance,
                "take_profit_distance": stop_distance * 2.0,
                "rationale_code": "asia_range_breakout_long",
            }
        if c < float(asia_low):
            stop_distance = mid - c
            if stop_distance <= 0.0:
                return None
            return {
                "direction": "short",
                "stop_distance": stop_distance,
                "take_profit_distance": stop_distance * 2.0,
                "rationale_code": "asia_range_breakout_short",
            }
        return None

    def on_position(self, ctx):
        p = self.p
        ts = ctx["timestamps"]
        hour = int(ts[-1] // 3600) % 24
        if ctx["bars_held"] >= p["max_bars"]:
            return {"action": "exit", "reason": "time"}
        if hour >= 16:
            return {"action": "exit", "reason": "time"}
        return None
"""


_PRICE_ACTION_ON_BAR = """
    def on_bar(self, ctx):
        self._update(ctx)
        st = ctx["state"]
        p = self.p
        closes = ctx["closes"]
        highs = ctx["highs"]
        lows = ctx["lows"]
        if ctx.get("in_position", False):
            return None
        if st["bars_seen"] < p["swing_lookback"] + 6:
            return None
        atr = st["atr"]
        if atr <= 0.0:
            return None
        lb = p["swing_lookback"]
        recent_high = max(highs[-(lb + 1):-1])
        recent_low = min(lows[-(lb + 1):-1])
        if len(highs) >= 2 * lb + 1:
            prev_high = max(highs[-(2 * lb + 1):-(lb + 1)])
            prev_low = min(lows[-(2 * lb + 1):-(lb + 1)])
        else:
            prev_high = recent_high
            prev_low = recent_low
        bullish_structure = recent_high > prev_high and recent_low > prev_low
        bearish_structure = recent_high < prev_high and recent_low < prev_low
        c = closes[-1]
        o = ctx["opens"][-1] if ctx.get("opens") else c
        h = highs[-1]
        l = lows[-1]
        rng = h - l
        body = abs(c - o)
        upper_wick = h - max(o, c)
        lower_wick = min(o, c) - l
        bullish_pin = (
            rng > 0
            and lower_wick > upper_wick
            and lower_wick > 2.0 * body
            and lower_wick > 0.5 * rng
        )
        bearish_pin = (
            rng > 0
            and upper_wick > lower_wick
            and upper_wick > 2.0 * body
            and upper_wick > 0.5 * rng
        )
        if (bullish_structure and c > recent_high) or bullish_pin:
            return {
                "direction": "long",
                "stop_distance": atr * p["atr_stop"],
                "take_profit_distance": atr * p["take_profit_atr"],
                "rationale_code": "price_action_long",
            }
        if (bearish_structure and c < recent_low) or bearish_pin:
            return {
                "direction": "short",
                "stop_distance": atr * p["atr_stop"],
                "take_profit_distance": atr * p["take_profit_atr"],
                "rationale_code": "price_action_short",
            }
        return None

    def on_position(self, ctx):
        st = ctx["state"]
        p = self.p
        side = ctx["side"]
        if ctx["bars_held"] >= p["max_bars"]:
            return {"action": "exit", "reason": "time"}
        if side == "long" and st["cross_down"]:
            return {"action": "exit", "reason": "signal"}
        if side == "short" and st["cross_up"]:
            return {"action": "exit", "reason": "signal"}
        return None
"""


_PRICE_ACTION_STRUCTURE_ON_BAR = """
    def on_bar(self, ctx):
        self._update(ctx)
        st = ctx["state"]
        p = self.p
        closes = ctx["closes"]
        highs = ctx["highs"]
        lows = ctx["lows"]
        opens = ctx.get("opens", [])
        i = ctx["index"]
        if not closes:
            return None
        c = closes[-1]
        h = highs[-1]
        l = lows[-1]
        o = opens[-1] if opens else c
        atr = st["atr"]
        if atr <= 0.0:
            return None

        left = p["swing_left"]
        right = p["swing_right"]
        pivot = i - right
        if pivot >= left:
            pivot_high = highs[pivot]
            left_highs = highs[pivot - left:pivot]
            right_highs = highs[pivot + 1:i + 1]
            if (
                len(left_highs) == left
                and len(right_highs) == right
                and pivot_high >= max(left_highs)
                and pivot_high > max(right_highs)
            ):
                st["pa_previous_swing_high"] = st.get("pa_last_swing_high")
                st["pa_last_swing_high"] = pivot_high
            pivot_low = lows[pivot]
            left_lows = lows[pivot - left:pivot]
            right_lows = lows[pivot + 1:i + 1]
            if (
                len(left_lows) == left
                and len(right_lows) == right
                and pivot_low <= min(left_lows)
                and pivot_low < min(right_lows)
            ):
                st["pa_previous_swing_low"] = st.get("pa_last_swing_low")
                st["pa_last_swing_low"] = pivot_low

        previous_close = closes[-2] if len(closes) > 1 else c
        swing_high = st.get("pa_last_swing_high")
        swing_low = st.get("pa_last_swing_low")
        previous_swing_high = st.get("pa_previous_swing_high")
        previous_swing_low = st.get("pa_previous_swing_low")
        structure_trend = "neutral"
        if previous_swing_high is not None and previous_swing_low is not None:
            if swing_high > previous_swing_high and swing_low > previous_swing_low:
                structure_trend = "bullish"
            elif swing_high < previous_swing_high and swing_low < previous_swing_low:
                structure_trend = "bearish"
        st["pa_structure_trend"] = structure_trend
        bullish_break = swing_high is not None and previous_close <= swing_high < c
        bearish_break = swing_low is not None and previous_close >= swing_low > c
        bullish_choch = bullish_break and structure_trend == "bearish"
        bearish_choch = bearish_break and structure_trend == "bullish"
        bullish_bos = bullish_break and not bullish_choch
        bearish_bos = bearish_break and not bearish_choch
        st["pa_bullish_break"] = bullish_break
        st["pa_bearish_break"] = bearish_break
        st["pa_bullish_choch"] = bullish_choch
        st["pa_bearish_choch"] = bearish_choch

        lookback = p["liquidity_lookback"]
        bullish_sweep = False
        bearish_sweep = False
        if len(highs) > lookback:
            prior_high = max(highs[-lookback - 1:-1])
            prior_low = min(lows[-lookback - 1:-1])
            bullish_sweep = l < prior_low and c > prior_low
            bearish_sweep = h > prior_high and c < prior_high

        # A structure break confirms a candidate order block from the most
        # recent opposing candle. It can only trigger on a later-bar retest.
        if bullish_break or bearish_break:
            direction = "bullish" if bullish_break else "bearish"
            for candidate_index in range(len(closes) - 2, max(-1, len(closes) - 7), -1):
                candidate_open = opens[candidate_index] if candidate_index < len(opens) else closes[candidate_index]
                candidate_close = closes[candidate_index]
                opposing = candidate_close < candidate_open if direction == "bullish" else candidate_close > candidate_open
                if opposing:
                    st["pa_bullish_order_block" if direction == "bullish" else "pa_bearish_order_block"] = {
                        "low": lows[candidate_index],
                        "high": highs[candidate_index],
                        "index": i,
                        "consumed": False,
                    }
                    break

        # Supply/demand is a compact pre-displacement base, distinct from
        # the single opposing-candle Order Block.
        if bullish_break or bearish_break:
            base_start = max(0, len(closes) - 4)
            base_highs = highs[base_start:-1]
            base_lows = lows[base_start:-1]
            if base_highs and base_lows:
                zone_low = min(base_lows)
                zone_high = max(base_highs)
                if zone_high > zone_low and zone_high - zone_low <= 3.0 * atr:
                    direction = "bullish" if bullish_break else "bearish"
                    st["pa_bullish_supply_demand" if direction == "bullish" else "pa_bearish_supply_demand"] = {
                        "low": zone_low,
                        "high": zone_high,
                        "index": i,
                        "consumed": False,
                    }

        bullish_supply_demand_retest = False
        bearish_supply_demand_retest = False
        bull_sd = st.get("pa_bullish_supply_demand")
        bear_sd = st.get("pa_bearish_supply_demand")
        if bull_sd is not None and i > bull_sd["index"] and not bull_sd["consumed"]:
            if c < bull_sd["low"]:
                st["pa_bullish_supply_demand"] = None
            elif l <= bull_sd["high"] and h >= bull_sd["low"] and c > (bull_sd["low"] + bull_sd["high"]) / 2.0:
                bullish_supply_demand_retest = True
                bull_sd["consumed"] = True
        if bear_sd is not None and i > bear_sd["index"] and not bear_sd["consumed"]:
            if c > bear_sd["high"]:
                st["pa_bearish_supply_demand"] = None
            elif h >= bear_sd["low"] and l <= bear_sd["high"] and c < (bear_sd["low"] + bear_sd["high"]) / 2.0:
                bearish_supply_demand_retest = True
                bear_sd["consumed"] = True

        bullish_order_block_retest = False
        bearish_order_block_retest = False
        bull_ob = st.get("pa_bullish_order_block")
        bear_ob = st.get("pa_bearish_order_block")
        if bull_ob is not None and i > bull_ob["index"] and not bull_ob["consumed"]:
            if c < bull_ob["low"]:
                st["pa_bullish_order_block"] = None
            elif l <= bull_ob["high"] and h >= bull_ob["low"] and c > (bull_ob["low"] + bull_ob["high"]) / 2.0:
                bullish_order_block_retest = True
                bull_ob["consumed"] = True
        if bear_ob is not None and i > bear_ob["index"] and not bear_ob["consumed"]:
            if c > bear_ob["high"]:
                st["pa_bearish_order_block"] = None
            elif h >= bear_ob["low"] and l <= bear_ob["high"] and c < (bear_ob["low"] + bear_ob["high"]) / 2.0:
                bearish_order_block_retest = True
                bear_ob["consumed"] = True

        bullish_fvg_retest = False
        bearish_fvg_retest = False
        bull_zone = st.get("pa_bullish_fvg")
        bear_zone = st.get("pa_bearish_fvg")
        if bull_zone is not None and i > bull_zone["index"]:
            midpoint = (bull_zone["low"] + bull_zone["high"]) / 2.0
            bullish_fvg_retest = l <= bull_zone["high"] and c > midpoint
            if l <= bull_zone["low"]:
                st["pa_bullish_fvg"] = None
        if bear_zone is not None and i > bear_zone["index"]:
            midpoint = (bear_zone["low"] + bear_zone["high"]) / 2.0
            bearish_fvg_retest = h >= bear_zone["low"] and c < midpoint
            if h >= bear_zone["high"]:
                st["pa_bearish_fvg"] = None
        if len(highs) >= 3:
            if l > highs[-3]:
                st["pa_bullish_fvg"] = {"low": highs[-3], "high": l, "index": i}
            if h < lows[-3]:
                st["pa_bearish_fvg"] = {"low": h, "high": lows[-3], "index": i}

        span = max(h - l, 1e-12)
        body = max(abs(c - o), 1e-12)
        upper_wick = h - max(o, c)
        lower_wick = min(o, c) - l
        bullish_pin = lower_wick >= 2.0 * body and lower_wick >= 0.5 * span
        bearish_pin = upper_wick >= 2.0 * body and upper_wick >= 0.5 * span
        previous_open = opens[-2] if len(opens) > 1 else previous_close
        bullish_engulf = previous_close < previous_open and c > o and c >= previous_open and o <= previous_close
        bearish_engulf = previous_close > previous_open and c < o and c <= previous_open and o >= previous_close
        bullish_star = False
        bearish_star = False
        if len(closes) >= 3 and len(opens) >= 3:
            first_open, first_close = opens[-3], closes[-3]
            middle_open, middle_close = opens[-2], closes[-2]
            first_body = abs(first_close - first_open)
            middle_body = abs(middle_close - middle_open)
            first_midpoint = (first_open + first_close) / 2.0
            bullish_star = (
                first_close < first_open
                and first_body >= 0.5 * atr
                and middle_body <= 0.5 * first_body
                and c > o
                and c >= first_midpoint
            )
            bearish_star = (
                first_close > first_open
                and first_body >= 0.5 * atr
                and middle_body <= 0.5 * first_body
                and c < o
                and c <= first_midpoint
            )
        bullish_candle = bullish_pin or bullish_engulf or bullish_star
        bearish_candle = bearish_pin or bearish_engulf or bearish_star

        long_components = {
            "structure": p["structure_weight"] if bullish_bos else 0.0,
            "choch": p["choch_weight"] if bullish_choch else 0.0,
            "liquidity": p["liquidity_weight"] if bullish_sweep else 0.0,
            "supply_demand": p["supply_demand_weight"] if bullish_supply_demand_retest else 0.0,
            "fvg": p["fvg_weight"] if bullish_fvg_retest else 0.0,
            "order_block": p["order_block_weight"] if bullish_order_block_retest else 0.0,
            "candle": p["candle_weight"] if bullish_candle else 0.0,
        }
        short_components = {
            "structure": p["structure_weight"] if bearish_bos else 0.0,
            "choch": p["choch_weight"] if bearish_choch else 0.0,
            "liquidity": p["liquidity_weight"] if bearish_sweep else 0.0,
            "supply_demand": p["supply_demand_weight"] if bearish_supply_demand_retest else 0.0,
            "fvg": p["fvg_weight"] if bearish_fvg_retest else 0.0,
            "order_block": p["order_block_weight"] if bearish_order_block_retest else 0.0,
            "candle": p["candle_weight"] if bearish_candle else 0.0,
        }
        long_score = (
            long_components["structure"] + long_components["liquidity"]
            + long_components["choch"] + long_components["supply_demand"]
            + long_components["fvg"] + long_components["order_block"] + long_components["candle"]
        )
        short_score = (
            short_components["structure"] + short_components["liquidity"]
            + short_components["choch"] + short_components["supply_demand"]
            + short_components["fvg"] + short_components["order_block"] + short_components["candle"]
        )
        st["pa_long_score"] = long_score
        st["pa_short_score"] = short_score
        if ctx.get("in_position", False):
            return None
        if st["bars_seen"] < max(p["atr_period"] + 2, lookback + 1):
            return None
        last_signal = st.get("pa_last_signal_index", -1000000)
        if i - last_signal < p["cooldown_bars"]:
            return None
        if long_score >= p["score_threshold"] and long_score > short_score:
            stop_distance = atr * p["atr_stop"]
            if swing_low is not None and swing_low < c:
                stop_distance = max(stop_distance, c - swing_low + 0.1 * atr)
            structural_target = swing_high - c if swing_high is not None and swing_high > c else None
            minimum_target = stop_distance * p["min_reward_risk"]
            take_profit_distance = (
                structural_target
                if structural_target is not None and structural_target >= minimum_target
                else max(atr * p["take_profit_atr"], minimum_target)
            )
            st["pa_last_signal_index"] = i
            return {
                "direction": "long",
                "stop_distance": stop_distance,
                "take_profit_distance": take_profit_distance,
                "rationale_code": "price_action_structure_long",
                "signal_score": long_score,
                "score_components": long_components,
            }
        if short_score >= p["score_threshold"] and short_score > long_score:
            stop_distance = atr * p["atr_stop"]
            if swing_high is not None and swing_high > c:
                stop_distance = max(stop_distance, swing_high - c + 0.1 * atr)
            structural_target = c - swing_low if swing_low is not None and swing_low < c else None
            minimum_target = stop_distance * p["min_reward_risk"]
            take_profit_distance = (
                structural_target
                if structural_target is not None and structural_target >= minimum_target
                else max(atr * p["take_profit_atr"], minimum_target)
            )
            st["pa_last_signal_index"] = i
            return {
                "direction": "short",
                "stop_distance": stop_distance,
                "take_profit_distance": take_profit_distance,
                "rationale_code": "price_action_structure_short",
                "signal_score": short_score,
                "score_components": short_components,
            }
        return None

    def on_position(self, ctx):
        st = ctx["state"]
        p = self.p
        side = ctx["side"]
        c = ctx["closes"][-1]
        if ctx["bars_held"] >= p["max_bars"]:
            return {"action": "exit", "reason": "time"}
        if side == "long" and (
            st.get("pa_bearish_break", False)
            or (st.get("pa_last_swing_low") is not None and c < st["pa_last_swing_low"])
        ):
            return {"action": "exit", "reason": "price_action_structure"}
        if side == "short" and (
            st.get("pa_bullish_break", False)
            or (st.get("pa_last_swing_high") is not None and c > st["pa_last_swing_high"])
        ):
            return {"action": "exit", "reason": "price_action_structure"}
        return None
"""

_SESSION_ADR_ON_BAR = """
    def on_bar(self, ctx):
        self._update(ctx)
        st = ctx["state"]
        p = self.p
        if ctx.get("in_position", False) or st["atr"] <= 0.0:
            return None
        session = ctx.get("session_context")
        if not isinstance(session, dict):
            return None
        active = session.get("active_sessions", [])
        levels = session.get("session_levels", {})
        if not isinstance(active, list) or not isinstance(levels, dict):
            return None
        adr = session.get("adr")
        consumed = session.get("adr_consumed_fraction")
        if not isinstance(adr, (int, float)) or not math.isfinite(float(adr)) or adr <= 0.0:
            return None
        if not isinstance(consumed, (int, float)) or not math.isfinite(float(consumed)):
            return None
        if consumed < 0.0 or consumed > 0.8:
            return None
        c = ctx["closes"][-1]
        if "london" in active and "new_york" not in active:
            asia = levels.get("asia", {})
            if not isinstance(asia, dict):
                return None
            asia_high, asia_low = asia.get("high"), asia.get("low")
            if not all(isinstance(v, (int, float)) for v in (asia_high, asia_low)):
                return None
            if c > float(asia_high):
                return {
                    "direction": "long",
                    "stop_distance": st["atr"] * p["atr_stop"],
                    "take_profit_distance": st["atr"] * p["take_profit_atr"],
                    "rationale_code": "session_london_breakout_long",
                }
            if c < float(asia_low):
                return {
                    "direction": "short",
                    "stop_distance": st["atr"] * p["atr_stop"],
                    "take_profit_distance": st["atr"] * p["take_profit_atr"],
                    "rationale_code": "session_london_breakout_short",
                }
        if "new_york" in active:
            london = levels.get("london", {})
            if not isinstance(london, dict):
                return None
            london_high, london_low = london.get("high"), london.get("low")
            if not all(isinstance(v, (int, float)) for v in (london_high, london_low)):
                return None
            if c > float(london_high):
                return {
                    "direction": "long",
                    "stop_distance": st["atr"] * p["atr_stop"],
                    "take_profit_distance": st["atr"] * p["take_profit_atr"],
                    "rationale_code": "session_ny_continuation_long",
                }
            if c < float(london_low):
                return {
                    "direction": "short",
                    "stop_distance": st["atr"] * p["atr_stop"],
                    "take_profit_distance": st["atr"] * p["take_profit_atr"],
                    "rationale_code": "session_ny_continuation_short",
                }
        return None

    def on_position(self, ctx):
        p = self.p
        ts = ctx["timestamps"]
        hour = int(ts[-1] // 3600) % 24
        if ctx["bars_held"] >= p["max_bars"]:
            return {"action": "exit", "reason": "time"}
        if hour >= 17:
            return {"action": "exit", "reason": "time"}
        return None
"""


_LONDON_MOMENTUM_ON_BAR = """
    def on_bar(self, ctx):
        self._update(ctx)
        st = ctx["state"]
        p = self.p
        if ctx.get("in_position", False) or st["atr"] <= 0.0:
            return None
        session = ctx.get("session_context")
        if not isinstance(session, dict):
            return None
        active = session.get("active_sessions", [])
        if not isinstance(active, list) or "london" not in active or "new_york" in active:
            return None
        levels = session.get("session_levels", {})
        asia = levels.get("asia", {}) if isinstance(levels, dict) else {}
        london = levels.get("london", {}) if isinstance(levels, dict) else {}
        if not isinstance(asia, dict) or not isinstance(london, dict):
            return None
        asia_high, asia_low = asia.get("high"), asia.get("low")
        london_high, london_low = london.get("high"), london.get("low")
        consumed = session.get("adr_consumed_fraction")
        if not all(isinstance(v, (int, float)) for v in (asia_high, asia_low, london_high, london_low, consumed)):
            return None
        if consumed < 0.0 or consumed > p["max_adr_consumed"]:
            return None
        c, o = ctx["closes"][-1], ctx["opens"][-1]
        h, l = ctx["highs"][-1], ctx["lows"][-1]
        candle_range = h - l
        if candle_range <= 0.0:
            return None
        body_fraction = abs(c - o) / candle_range
        london_range = float(london_high) - float(london_low)
        if london_range < st["atr"] * p["min_range_atr"] or body_fraction < p["min_body_fraction"]:
            return None
        if c > float(asia_high) and c > o:
            return {
                "direction": "long",
                "stop_distance": st["atr"] * p["atr_stop"],
                "take_profit_distance": st["atr"] * p["take_profit_atr"],
                "rationale_code": "london_momentum_long",
            }
        if c < float(asia_low) and c < o:
            return {
                "direction": "short",
                "stop_distance": st["atr"] * p["atr_stop"],
                "take_profit_distance": st["atr"] * p["take_profit_atr"],
                "rationale_code": "london_momentum_short",
            }
        return None

    def on_position(self, ctx):
        if ctx["bars_held"] >= self.p["max_bars"]:
            return {"action": "exit", "reason": "time"}
        return None
"""

_NEW_YORK_CONTINUATION_ON_BAR = """
    def on_bar(self, ctx):
        self._update(ctx)
        st = ctx["state"]
        p = self.p
        if ctx.get("in_position", False) or st["atr"] <= 0.0 or len(ctx["closes"]) < 2:
            return None
        session = ctx.get("session_context")
        if not isinstance(session, dict):
            return None
        active = session.get("active_sessions", [])
        if not isinstance(active, list) or "new_york" not in active or "london" in active:
            return None
        levels = session.get("session_levels", {})
        london = levels.get("london", {}) if isinstance(levels, dict) else {}
        if not isinstance(london, dict):
            return None
        london_high, london_low = london.get("high"), london.get("low")
        consumed = session.get("adr_consumed_fraction")
        if not all(isinstance(v, (int, float)) for v in (london_high, london_low, consumed)):
            return None
        if consumed < 0.0 or consumed > p["max_adr_consumed"]:
            return None
        buffer = st["atr"] * p["breakout_buffer_atr"]
        c, previous = ctx["closes"][-1], ctx["closes"][-2]
        if c > float(london_high) + buffer and c > previous:
            return {
                "direction": "long",
                "stop_distance": st["atr"] * p["atr_stop"],
                "take_profit_distance": st["atr"] * p["take_profit_atr"],
                "rationale_code": "new_york_continuation_long",
            }
        if c < float(london_low) - buffer and c < previous:
            return {
                "direction": "short",
                "stop_distance": st["atr"] * p["atr_stop"],
                "take_profit_distance": st["atr"] * p["take_profit_atr"],
                "rationale_code": "new_york_continuation_short",
            }
        return None

    def on_position(self, ctx):
        if ctx["bars_held"] >= self.p["max_bars"]:
            return {"action": "exit", "reason": "time"}
        return None
"""

_SESSION_REVERSAL_ON_BAR = """
    def on_bar(self, ctx):
        self._update(ctx)
        st = ctx["state"]
        p = self.p
        if ctx.get("in_position", False) or st["atr"] <= 0.0:
            return None
        session = ctx.get("session_context")
        if not isinstance(session, dict):
            return None
        active = session.get("active_sessions", [])
        if not isinstance(active, list) or "new_york" not in active:
            return None
        previous_day = session.get("previous_day")
        if not isinstance(previous_day, dict):
            return None
        prior_high, prior_low = previous_day.get("high"), previous_day.get("low")
        if not isinstance(prior_high, (int, float)) or not isinstance(prior_low, (int, float)):
            return None
        o, c = ctx["opens"][-1], ctx["closes"][-1]
        h, l = ctx["highs"][-1], ctx["lows"][-1]
        candle_range = h - l
        if candle_range <= 0.0:
            return None
        upper_wick = h - max(o, c)
        lower_wick = min(o, c) - l
        if h > float(prior_high) and c < float(prior_high) and c < o:
            if upper_wick / candle_range < p["min_wick_fraction"]:
                return None
            return {
                "direction": "short",
                "stop_distance": st["atr"] * p["atr_stop"],
                "take_profit_distance": st["atr"] * p["take_profit_atr"],
                "rationale_code": "session_reversal_prior_high_sweep",
            }
        if l < float(prior_low) and c > float(prior_low) and c > o:
            if lower_wick / candle_range < p["min_wick_fraction"]:
                return None
            return {
                "direction": "long",
                "stop_distance": st["atr"] * p["atr_stop"],
                "take_profit_distance": st["atr"] * p["take_profit_atr"],
                "rationale_code": "session_reversal_prior_low_sweep",
            }
        return None

    def on_position(self, ctx):
        if ctx["bars_held"] >= self.p["max_bars"]:
            return {"action": "exit", "reason": "time"}
        return None
"""

_ADX_TREND_ON_BAR = """
    def on_bar(self, ctx):
        self._update(ctx)
        st = ctx["state"]
        p = self.p
        if ctx.get("in_position", False) or not st["adx_ready"]:
            return None
        atr = st["atr"]
        if atr <= 0.0 or st["adx"] < p["adx_threshold"]:
            return None
        if st["plus_di"] > st["minus_di"]:
            return {
                "direction": "long",
                "stop_distance": atr * p["atr_stop"],
                "take_profit_distance": atr * p["take_profit_atr"],
                "rationale_code": "adx_trend_long",
            }
        if st["minus_di"] > st["plus_di"]:
            return {
                "direction": "short",
                "stop_distance": atr * p["atr_stop"],
                "take_profit_distance": atr * p["take_profit_atr"],
                "rationale_code": "adx_trend_short",
            }
        return None

    def on_position(self, ctx):
        st = ctx["state"]
        p = self.p
        side = ctx["side"]
        if ctx["bars_held"] >= p["max_bars"]:
            return {"action": "exit", "reason": "time"}
        if st["adx_ready"] and st["adx"] < p["adx_threshold"] * 0.75:
            return {"action": "exit", "reason": "trend_weakening"}
        if side == "long" and st["minus_di"] > st["plus_di"]:
            return {"action": "exit", "reason": "directional_reversal"}
        if side == "short" and st["plus_di"] > st["minus_di"]:
            return {"action": "exit", "reason": "directional_reversal"}
        return None
"""

_TEMPLATES = {
    "ema_cross": _EMA_ON_BAR,
    "momentum": _MOMENTUM_ON_BAR,
    "breakout": _BREAKOUT_ON_BAR,
    "asia_range": _ASIA_RANGE_ON_BAR,
    "price_action": _PRICE_ACTION_ON_BAR,
    "price_action_structure": _PRICE_ACTION_STRUCTURE_ON_BAR,
    "session_adr": _SESSION_ADR_ON_BAR,
    "london_momentum": _LONDON_MOMENTUM_ON_BAR,
    "new_york_continuation": _NEW_YORK_CONTINUATION_ON_BAR,
    "session_reversal": _SESSION_REVERSAL_ON_BAR,
    "mean_reversion": _MEANREV_ON_BAR,
    "adx_trend": _ADX_TREND_ON_BAR,
}


def manifest_for(spec: StrategySpec) -> dict[str, Any]:
    merged = validate_params(spec.template, {**spec.defaults(), **spec.params})
    return {
        "generator": GENERATOR_VERSION,
        "name": spec.name,
        "family": spec.family,
        "asset_class": spec.asset_class,
        "template": spec.template,
        "required_contexts": ["session_context"] if spec.family in SESSION_CONTEXT_FAMILIES else [],
        "timeframe_policy": "intraday_only"
        if spec.family in SESSION_CONTEXT_FAMILIES
        else "canonical_timeframes",
        "params": merged,
        "rationale": spec.rationale,
        "entrypoint": "strategy.py:TradingStrategy",
    }


def generate_strategy_code(spec: StrategySpec) -> str:
    if spec.template not in _TEMPLATES:
        raise ValueError(f"unknown template: {spec.template}")
    manifest = manifest_for(spec)
    header = (
        '"""Generated strategy (deterministic template; do not edit by hand)."""\n\n'
        f"MANIFEST = {_py_repr(manifest)}\n\n"
        "class TradingStrategy:\n"
    )
    body = _params_block(spec.template) + _COMMON_INIT + _TEMPLATES[spec.template]
    manifest_method = "\n    def manifest(self):\n        return dict(MANIFEST)\n"
    source = header + body + manifest_method
    violations = scan_source(source)
    if violations:  # pragma: no cover - templates are trusted, this guards changes
        raise ValueError("generated code failed AST scan: " + "; ".join(violations))
    return source


def artifact_signature(source: str, params_schema: dict[str, Any], manifest: dict[str, Any]) -> str:
    material = json.dumps(
        {"source": source, "params_schema": params_schema, "manifest": manifest},
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def write_artifact(root: Path, strategy_id: str, version: int, spec: StrategySpec) -> dict[str, Any]:
    """Write strategies/<strategy_id>/<version>/ files and return manifest info."""
    source = generate_strategy_code(spec)
    manifest = manifest_for(spec)
    schema = param_schema(spec.template)
    code_hash = artifact_signature(source, schema, manifest)
    manifest["strategy_id"] = strategy_id
    manifest["version"] = version
    folder = root / strategy_id / str(version)
    (folder / "tests").mkdir(parents=True, exist_ok=True)
    (folder / "strategy.py").write_text(source, encoding="utf-8")
    (folder / "params_schema.json").write_text(json.dumps(schema, indent=2, sort_keys=True), encoding="utf-8")
    (folder / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8")
    test_src = (
        '"""Generated smoke test for the strategy artifact."""\n\n'
        "from strategy import TradingStrategy\n\n\n"
        "def test_manifest_has_entrypoint() -> None:\n"
        "    strategy = TradingStrategy({})\n"
        '    assert strategy.manifest()["entrypoint"] == "strategy.py:TradingStrategy"\n'
    )
    (folder / "tests" / "test_strategy.py").write_text(test_src, encoding="utf-8")
    return {"code_hash": code_hash, "source": source, "params_schema": schema, "manifest": manifest}
