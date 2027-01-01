"""Strategy block library metadata (docs/07 §2, §7).

Blocks are code templates, not free-form code. The deterministic generator
composes a strategy from one of the approved families. Every family uses the
same allowed imports (math only) and pure incremental indicator logic.
"""

from __future__ import annotations

from typing import Any

ALLOWED_FAMILIES = (
    "trend_following",
    "momentum",
    "breakout",
    "mean_reversion",
    "asia_range_breakout",
    "price_action",
    "price_action_structure",
    "session_adr",
    "london_momentum",
    "new_york_continuation",
    "session_reversal",
    "adx_trend",
)
ALLOWED_ASSET_CLASSES = ("forex", "equity", "crypto", "gold")
SESSION_CONTEXT_FAMILIES = frozenset(
    {
        "asia_range_breakout",
        "session_adr",
        "london_momentum",
        "new_york_continuation",
        "session_reversal",
    }
)
SESSION_CONTEXT_ASSET_CLASSES = frozenset({"forex", "gold", "crypto"})
ALLOWED_BLOCKS: dict[str, tuple[str, ...]] = {
    "trend_following": ("ema_cross", "rsi_filter", "atr_stop", "time_stop"),
    "momentum": ("atr_momentum", "atr_stop", "time_stop"),
    "breakout": ("donchian_channel", "rsi_filter", "atr_stop", "time_stop"),
    "asia_range_breakout": ("asia_range", "atr_stop", "time_stop"),
    "price_action": (
        "market_structure",
        "liquidity_sweep",
        "order_block",
        "fair_value_gap",
        "atr_stop",
        "time_stop",
    ),
    "price_action_structure": (
        "confirmed_swings",
        "break_of_structure",
        "liquidity_sweep",
        "fair_value_gap_retest",
        "order_block_retest",
        "supply_demand_retest",
        "choch_reversal",
        "candle_confirmation",
        "atr_stop",
        "time_stop",
    ),
    "session_adr": ("session_levels", "adr_consumed", "session_overlap", "atr_stop", "time_stop"),
    "london_momentum": (
        "asia_range",
        "london_expansion",
        "adr_filter",
        "candle_confirmation",
        "atr_stop",
        "time_stop",
    ),
    "new_york_continuation": (
        "london_direction",
        "london_breakout",
        "adr_filter",
        "atr_stop",
        "time_stop",
    ),
    "session_reversal": ("prior_day_sweep", "reclaim", "rejection_candle", "atr_stop", "time_stop"),
    "mean_reversion": ("rsi_reversion", "sma_filter", "atr_stop", "time_stop"),
    "adx_trend": ("adx", "directional_movement", "atr_stop", "time_stop"),
}

PARAM_RANGES: dict[str, dict[str, Any]] = {
    "ema_cross": {
        "fast": {"type": "int", "low": 5, "high": 20, "default": 10, "step": 1},
        "slow": {"type": "int", "low": 15, "high": 50, "default": 30, "step": 1},
        "rsi_period": {"type": "int", "low": 7, "high": 21, "default": 14, "step": 1},
        "rsi_buy": {"type": "float", "low": 50.0, "high": 80.0, "default": 75.0, "step": 1.0},
        "rsi_sell": {"type": "float", "low": 20.0, "high": 50.0, "default": 25.0, "step": 1.0},
        "atr_period": {"type": "int", "low": 7, "high": 21, "default": 14, "step": 1},
        "atr_stop": {"type": "float", "low": 1.0, "high": 4.0, "default": 2.0, "step": 0.25},
        "take_profit_atr": {"type": "float", "low": 2.0, "high": 8.0, "default": 4.0, "step": 0.5},
        "max_bars": {"type": "int", "low": 10, "high": 60, "default": 30, "step": 5},
        "risk_per_trade": {"type": "float", "low": 0.002, "high": 0.02, "default": 0.01, "step": 0.002},
    },
    "momentum": {
        "momentum_lookback": {"type": "int", "low": 5, "high": 40, "default": 12, "step": 1},
        "momentum_atr_threshold": {"type": "float", "low": 0.25, "high": 3.0, "default": 1.0, "step": 0.25},
        "atr_period": {"type": "int", "low": 7, "high": 21, "default": 14, "step": 1},
        "atr_stop": {"type": "float", "low": 0.75, "high": 4.0, "default": 1.5, "step": 0.25},
        "take_profit_atr": {"type": "float", "low": 1.0, "high": 8.0, "default": 3.0, "step": 0.5},
        "max_bars": {"type": "int", "low": 5, "high": 60, "default": 20, "step": 5},
        "risk_per_trade": {"type": "float", "low": 0.002, "high": 0.02, "default": 0.005, "step": 0.001},
    },
    "breakout": {
        "lookback": {"type": "int", "low": 10, "high": 60, "default": 20, "step": 5},
        "rsi_period": {"type": "int", "low": 7, "high": 21, "default": 14, "step": 1},
        "rsi_buy": {"type": "float", "low": 50.0, "high": 85.0, "default": 80.0, "step": 1.0},
        "rsi_sell": {"type": "float", "low": 15.0, "high": 50.0, "default": 20.0, "step": 1.0},
        "ema_exit": {"type": "int", "low": 10, "high": 40, "default": 20, "step": 5},
        "atr_period": {"type": "int", "low": 7, "high": 21, "default": 14, "step": 1},
        "atr_stop": {"type": "float", "low": 1.0, "high": 4.0, "default": 2.0, "step": 0.25},
        "take_profit_atr": {"type": "float", "low": 2.0, "high": 8.0, "default": 4.0, "step": 0.5},
        "max_bars": {"type": "int", "low": 10, "high": 60, "default": 30, "step": 5},
        "risk_per_trade": {"type": "float", "low": 0.002, "high": 0.02, "default": 0.01, "step": 0.002},
    },
    "asia_range": {
        "atr_period": {"type": "int", "low": 7, "high": 21, "default": 14, "step": 1},
        "atr_stop": {"type": "float", "low": 0.5, "high": 3.0, "default": 1.0, "step": 0.25},
        "take_profit_atr": {"type": "float", "low": 1.0, "high": 4.0, "default": 2.0, "step": 0.5},
        "max_bars": {"type": "int", "low": 10, "high": 60, "default": 30, "step": 5},
        "risk_per_trade": {"type": "float", "low": 0.002, "high": 0.02, "default": 0.005, "step": 0.002},
    },
    "price_action": {
        "swing_lookback": {"type": "int", "low": 3, "high": 20, "default": 5, "step": 1},
        "atr_period": {"type": "int", "low": 7, "high": 21, "default": 14, "step": 1},
        "atr_stop": {"type": "float", "low": 0.5, "high": 4.0, "default": 1.5, "step": 0.25},
        "take_profit_atr": {"type": "float", "low": 1.0, "high": 8.0, "default": 3.0, "step": 0.5},
        "max_bars": {"type": "int", "low": 5, "high": 60, "default": 20, "step": 5},
        "risk_per_trade": {"type": "float", "low": 0.002, "high": 0.02, "default": 0.01, "step": 0.002},
    },
    "price_action_structure": {
        "swing_left": {"type": "int", "low": 2, "high": 6, "default": 2, "step": 1},
        "swing_right": {"type": "int", "low": 2, "high": 6, "default": 2, "step": 1},
        "liquidity_lookback": {"type": "int", "low": 10, "high": 40, "default": 20, "step": 5},
        "atr_period": {"type": "int", "low": 7, "high": 21, "default": 14, "step": 1},
        "atr_stop": {"type": "float", "low": 0.75, "high": 4.0, "default": 1.5, "step": 0.25},
        "take_profit_atr": {"type": "float", "low": 1.0, "high": 8.0, "default": 3.0, "step": 0.5},
        "min_reward_risk": {"type": "float", "low": 1.25, "high": 3.0, "default": 1.5, "step": 0.25},
        "score_threshold": {"type": "float", "low": 1.0, "high": 5.0, "default": 2.0, "step": 0.25},
        "structure_weight": {"type": "float", "low": 0.5, "high": 2.0, "default": 1.5, "step": 0.25},
        "liquidity_weight": {"type": "float", "low": 0.5, "high": 2.0, "default": 1.0, "step": 0.25},
        "fvg_weight": {"type": "float", "low": 0.0, "high": 2.0, "default": 0.5, "step": 0.25},
        "order_block_weight": {"type": "float", "low": 0.0, "high": 2.0, "default": 0.75, "step": 0.25},
        "supply_demand_weight": {"type": "float", "low": 0.0, "high": 2.0, "default": 0.5, "step": 0.25},
        "choch_weight": {"type": "float", "low": 0.0, "high": 2.0, "default": 1.5, "step": 0.25},
        "candle_weight": {"type": "float", "low": 0.0, "high": 2.0, "default": 0.5, "step": 0.25},
        "cooldown_bars": {"type": "int", "low": 1, "high": 10, "default": 3, "step": 1},
        "max_bars": {"type": "int", "low": 5, "high": 60, "default": 20, "step": 5},
        "risk_per_trade": {"type": "float", "low": 0.002, "high": 0.02, "default": 0.005, "step": 0.001},
    },
    "session_adr": {
        "atr_period": {"type": "int", "low": 7, "high": 21, "default": 14, "step": 1},
        "atr_stop": {"type": "float", "low": 0.5, "high": 4.0, "default": 1.0, "step": 0.25},
        "take_profit_atr": {"type": "float", "low": 1.0, "high": 8.0, "default": 2.0, "step": 0.5},
        "max_bars": {"type": "int", "low": 5, "high": 60, "default": 20, "step": 5},
        "risk_per_trade": {"type": "float", "low": 0.002, "high": 0.02, "default": 0.005, "step": 0.002},
    },
    "london_momentum": {
        "min_body_fraction": {"type": "float", "low": 0.2, "high": 0.9, "default": 0.45, "step": 0.05},
        "min_range_atr": {"type": "float", "low": 0.1, "high": 2.0, "default": 0.5, "step": 0.1},
        "max_adr_consumed": {"type": "float", "low": 0.2, "high": 1.0, "default": 0.75, "step": 0.05},
        "atr_period": {"type": "int", "low": 7, "high": 21, "default": 14, "step": 1},
        "atr_stop": {"type": "float", "low": 0.5, "high": 4.0, "default": 1.25, "step": 0.25},
        "take_profit_atr": {"type": "float", "low": 1.0, "high": 8.0, "default": 2.5, "step": 0.5},
        "max_bars": {"type": "int", "low": 3, "high": 30, "default": 12, "step": 1},
        "risk_per_trade": {"type": "float", "low": 0.002, "high": 0.02, "default": 0.005, "step": 0.001},
    },
    "new_york_continuation": {
        "breakout_buffer_atr": {"type": "float", "low": 0.0, "high": 0.5, "default": 0.05, "step": 0.05},
        "max_adr_consumed": {"type": "float", "low": 0.2, "high": 1.0, "default": 0.85, "step": 0.05},
        "atr_period": {"type": "int", "low": 7, "high": 21, "default": 14, "step": 1},
        "atr_stop": {"type": "float", "low": 0.5, "high": 4.0, "default": 1.25, "step": 0.25},
        "take_profit_atr": {"type": "float", "low": 1.0, "high": 8.0, "default": 2.5, "step": 0.5},
        "max_bars": {"type": "int", "low": 3, "high": 30, "default": 12, "step": 1},
        "risk_per_trade": {"type": "float", "low": 0.002, "high": 0.02, "default": 0.005, "step": 0.001},
    },
    "session_reversal": {
        "min_wick_fraction": {"type": "float", "low": 0.1, "high": 0.8, "default": 0.25, "step": 0.05},
        "atr_period": {"type": "int", "low": 7, "high": 21, "default": 14, "step": 1},
        "atr_stop": {"type": "float", "low": 0.5, "high": 4.0, "default": 1.25, "step": 0.25},
        "take_profit_atr": {"type": "float", "low": 1.0, "high": 8.0, "default": 2.5, "step": 0.5},
        "max_bars": {"type": "int", "low": 3, "high": 30, "default": 10, "step": 1},
        "risk_per_trade": {"type": "float", "low": 0.002, "high": 0.02, "default": 0.005, "step": 0.001},
    },
    "adx_trend": {
        "adx_period": {"type": "int", "low": 7, "high": 30, "default": 14, "step": 1},
        "adx_threshold": {"type": "float", "low": 15.0, "high": 40.0, "default": 25.0, "step": 1.0},
        "atr_period": {"type": "int", "low": 7, "high": 21, "default": 14, "step": 1},
        "atr_stop": {"type": "float", "low": 1.0, "high": 4.0, "default": 2.0, "step": 0.25},
        "take_profit_atr": {"type": "float", "low": 1.0, "high": 8.0, "default": 3.0, "step": 0.5},
        "max_bars": {"type": "int", "low": 5, "high": 60, "default": 30, "step": 5},
        "risk_per_trade": {"type": "float", "low": 0.002, "high": 0.02, "default": 0.01, "step": 0.002},
    },
    "mean_reversion": {
        "rsi_period": {"type": "int", "low": 7, "high": 21, "default": 14, "step": 1},
        "oversold": {"type": "float", "low": 15.0, "high": 40.0, "default": 30.0, "step": 1.0},
        "overbought": {"type": "float", "low": 60.0, "high": 85.0, "default": 70.0, "step": 1.0},
        "ma_period": {"type": "int", "low": 20, "high": 100, "default": 50, "step": 5},
        "atr_period": {"type": "int", "low": 7, "high": 21, "default": 14, "step": 1},
        "atr_stop": {"type": "float", "low": 1.0, "high": 4.0, "default": 2.0, "step": 0.25},
        "take_profit_atr": {"type": "float", "low": 1.0, "high": 6.0, "default": 2.0, "step": 0.5},
        "max_bars": {"type": "int", "low": 5, "high": 40, "default": 15, "step": 5},
        "risk_per_trade": {"type": "float", "low": 0.002, "high": 0.02, "default": 0.01, "step": 0.002},
    },
}

FAMILY_TO_TEMPLATE = {
    "trend_following": "ema_cross",
    "momentum": "momentum",
    "breakout": "breakout",
    "mean_reversion": "mean_reversion",
    "asia_range_breakout": "asia_range",
    "price_action": "price_action",
    "price_action_structure": "price_action_structure",
    "session_adr": "session_adr",
    "london_momentum": "london_momentum",
    "new_york_continuation": "new_york_continuation",
    "session_reversal": "session_reversal",
    "adx_trend": "adx_trend",
}


def param_schema(template: str) -> dict[str, Any]:
    """JSON-Schema-like parameter schema from the approved ranges."""
    ranges = PARAM_RANGES[template]
    properties: dict[str, Any] = {}
    defaults: dict[str, Any] = {}
    for name, spec in ranges.items():
        properties[name] = {
            "type": "integer" if spec["type"] == "int" else "number",
            "minimum": spec["low"],
            "maximum": spec["high"],
        }
        defaults[name] = spec["default"]
    return {"type": "object", "properties": properties, "default": defaults, "additionalProperties": False}
