"""Parameter sensitivity: ±10% and ±1 ATR unit, with cliff detection (docs/07 §5 G8)."""

from __future__ import annotations

from typing import Any

from aat_data.canonical import Bar

from aat_strategy_lab.blocks import PARAM_RANGES
from aat_strategy_lab.costs import CostModel
from aat_strategy_lab.engine import run_backtest
from aat_strategy_lab.generator import validate_params
from aat_strategy_lab.market_context import BacktestMarketContext


def _perturb(template: str, params: dict[str, Any], name: str, delta: float) -> dict[str, Any] | None:
    spec = PARAM_RANGES[template][name]
    if name == "risk_per_trade":
        return None  # risk sizing is not a strategy signal parameter
    base = float(params[name])
    if delta == 0:
        return None
    candidate = base * (1.0 + delta)
    if name == "atr_stop":
        candidate = base + (1.0 if delta > 0 else -1.0)
    lo, hi = float(spec["low"]), float(spec["high"])
    if candidate < lo or candidate > hi:
        return None
    value: int | float = round(candidate) if spec["type"] == "int" else round(candidate, 6)
    if value == params[name]:
        return None
    trial = dict(params)
    trial[name] = value
    try:
        validated = validate_params(template, trial)
        if "strategy_family" in params:
            validated["strategy_family"] = params["strategy_family"]
        return validated
    except ValueError:
        return None


def run_sensitivity(
    bars_by_symbol: dict[str, list[Bar]],
    *,
    source: str,
    template: str,
    base_params: dict[str, Any],
    cost_model: CostModel,
    base_expectancy: float,
    initial_equity: float = 10000.0,
    max_drop: float = 0.5,
    market_context: BacktestMarketContext | None = None,
) -> dict[str, Any]:
    base = run_backtest(
        bars_by_symbol,
        source,
        base_params,
        cost_model,
        initial_equity=initial_equity,
        market_context=market_context,
    )
    base_exp = float(base.metrics["expectancy"]) if base_expectancy == 0.0 else base_expectancy
    variations: list[dict[str, Any]] = []
    all_positive = True
    cliff = False
    for name, _spec in PARAM_RANGES[template].items():
        deltas = (-1.0, 1.0) if name == "atr_stop" else (-0.10, 0.10)
        for delta in deltas:
            trial_params = _perturb(template, base_params, name, delta)
            if trial_params is None:
                continue
            result = run_backtest(
                bars_by_symbol,
                source,
                trial_params,
                cost_model,
                initial_equity=initial_equity,
                market_context=market_context,
            )
            exp = float(result.metrics["expectancy"])
            positive = exp > 0
            if not positive:
                all_positive = False
            if base_exp > 0 and exp < (1.0 - max_drop) * base_exp:
                cliff = True
            variations.append(
                {
                    "param": name,
                    "delta": delta,
                    "value": trial_params[name],
                    "expectancy": exp,
                    "positive": positive,
                }
            )
    passed = bool(base_exp > 0 and variations and all_positive and not cliff)
    return {
        "base_expectancy": base_exp,
        "variations": variations,
        "all_positive": all_positive,
        "cliff": cliff,
        "max_drop": max_drop,
        "passed": passed,
        "status": "valid" if variations else "insufficient_data",
    }
