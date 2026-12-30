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

from aat_strategy_lab.blocks import (
    ALLOWED_ASSET_CLASSES,
    ALLOWED_FAMILIES,
    FAMILY_TO_TEMPLATE,
    PARAM_RANGES,
    param_schema,
)
from aat_strategy_lab.sandbox import scan_source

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
        closes = ctx["closes"]
        highs = ctx["highs"]
        lows = ctx["lows"]
        ts = ctx["timestamps"]
        if ctx.get("in_position", False):
            return None
        if len(closes) < 10:
            return None
        atr = st["atr"]
        if atr <= 0.0:
            return None
        day_start = (ts[-1] // 86400) * 86400
        asia_high = None
        asia_low = None
        for j in range(len(ts)):
            if ts[j] >= day_start and ts[j] < day_start + 7 * 3600:
                if asia_high is None or highs[j] > asia_high:
                    asia_high = highs[j]
                if asia_low is None or lows[j] < asia_low:
                    asia_low = lows[j]
        if asia_high is None or asia_low is None:
            return None
        range_width = asia_high - asia_low
        adr = ctx.get("adr", 0.0)
        if not isinstance(adr, (int, float)) or adr <= 0.0:
            adr = atr * 20.0
        if range_width < 0.2 * adr or range_width > 0.6 * adr:
            return None
        hour = int(ts[-1] // 3600) % 24
        if hour < 8 or hour >= 11:
            return None
        c = closes[-1]
        mid = (asia_high + asia_low) / 2.0
        if c > asia_high:
            stop_distance = c - mid
            if stop_distance <= 0.0:
                return None
            return {
                "direction": "long",
                "stop_distance": stop_distance,
                "take_profit_distance": stop_distance * 2.0,
                "rationale_code": "asia_range_breakout_long",
            }
        if c < asia_low:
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
        st = ctx["state"]
        p = self.p
        side = ctx["side"]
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
        bullish_pin = rng > 0 and lower_wick > 2.0 * body and lower_wick > 0.5 * rng
        bearish_pin = rng > 0 and upper_wick > 2.0 * body and upper_wick > 0.5 * rng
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

_SESSION_ADR_ON_BAR = """
    def on_bar(self, ctx):
        self._update(ctx)
        st = ctx["state"]
        p = self.p
        closes = ctx["closes"]
        highs = ctx["highs"]
        lows = ctx["lows"]
        ts = ctx["timestamps"]
        if ctx.get("in_position", False):
            return None
        if len(closes) < 10:
            return None
        atr = st["atr"]
        if atr <= 0.0:
            return None
        day_start = (ts[-1] // 86400) * 86400
        asia_high = None
        asia_low = None
        day_high = None
        day_low = None
        for j in range(len(ts)):
            if ts[j] >= day_start:
                if day_high is None or highs[j] > day_high:
                    day_high = highs[j]
                if day_low is None or lows[j] < day_low:
                    day_low = lows[j]
            if ts[j] >= day_start and ts[j] < day_start + 8 * 3600:
                if asia_high is None or highs[j] > asia_high:
                    asia_high = highs[j]
                if asia_low is None or lows[j] < asia_low:
                    asia_low = lows[j]
        if asia_high is None or asia_low is None or day_high is None or day_low is None:
            return None
        adr = atr * 20.0
        consumed = (day_high - day_low) / adr if adr > 0.0 else 0.0
        if consumed > 0.8:
            return None
        hour = int(ts[-1] // 3600) % 24
        c = closes[-1]
        if 8 <= hour < 11 and c > asia_high:
            return {
                "direction": "long",
                "stop_distance": atr * p["atr_stop"],
                "take_profit_distance": atr * p["take_profit_atr"],
                "rationale_code": "session_london_breakout_long",
            }
        if 8 <= hour < 11 and c < asia_low:
            return {
                "direction": "short",
                "stop_distance": atr * p["atr_stop"],
                "take_profit_distance": atr * p["take_profit_atr"],
                "rationale_code": "session_london_breakout_short",
            }
        if 13 <= hour < 16 and c > day_high - 0.25 * adr:
            return {
                "direction": "long",
                "stop_distance": atr * p["atr_stop"],
                "take_profit_distance": atr * p["take_profit_atr"],
                "rationale_code": "session_ny_continuation_long",
            }
        if 13 <= hour < 16 and c < day_low + 0.25 * adr:
            return {
                "direction": "short",
                "stop_distance": atr * p["atr_stop"],
                "take_profit_distance": atr * p["take_profit_atr"],
                "rationale_code": "session_ny_continuation_short",
            }
        return None

    def on_position(self, ctx):
        st = ctx["state"]
        p = self.p
        side = ctx["side"]
        ts = ctx["timestamps"]
        hour = int(ts[-1] // 3600) % 24
        if ctx["bars_held"] >= p["max_bars"]:
            return {"action": "exit", "reason": "time"}
        if hour >= 17:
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
    "breakout": _BREAKOUT_ON_BAR,
    "asia_range": _ASIA_RANGE_ON_BAR,
    "price_action": _PRICE_ACTION_ON_BAR,
    "session_adr": _SESSION_ADR_ON_BAR,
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
