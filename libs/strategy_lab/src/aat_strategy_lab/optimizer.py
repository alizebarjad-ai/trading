"""Optuna optimization with strict parameter bounds (docs/07 §6)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import optuna
from aat_data.canonical import Bar
from aat_strategy_runtime.blocks import FAMILY_TO_TEMPLATE

from aat_strategy_lab.blocks import PARAM_RANGES
from aat_strategy_lab.costs import CostModel
from aat_strategy_lab.engine import run_backtest
from aat_strategy_lab.generator import validate_params
from aat_strategy_lab.market_context import BacktestMarketContext


@dataclass(frozen=True)
class OptimizeResult:
    best_params: dict[str, Any]
    best_score: float
    median_score: float
    n_trials: int
    overfit_flag: bool
    top_trials: list[dict[str, Any]]


def _suggest(trial: optuna.Trial, template: str, name: str, spec: dict[str, Any]) -> int | float:
    if spec["type"] == "int":
        return int(trial.suggest_int(name, int(spec["low"]), int(spec["high"]), step=int(spec["step"])))
    return float(trial.suggest_float(name, float(spec["low"]), float(spec["high"]), step=float(spec["step"])))


def suggest_params(trial: optuna.Trial, template: str) -> dict[str, Any]:
    ranges = PARAM_RANGES[template]
    params: dict[str, Any] = {}
    for name, spec in ranges.items():
        if name == "slow" and "fast" in params:
            low = max(int(spec["low"]), int(params["fast"]) + 1)
            high = int(spec["high"])
            params[name] = int(trial.suggest_int(name, low, high, step=int(spec["step"])))
        else:
            params[name] = _suggest(trial, template, name, spec)
    return validate_params(template, params)


def optimize_params(
    bars_by_symbol: dict[str, list[Bar]],
    source: str,
    template: str,
    cost_model: CostModel,
    *,
    n_trials: int = 20,
    seed: int = 42,
    initial_equity: float = 10000.0,
    strategy_family: str,
    market_context: BacktestMarketContext | None = None,
    session_context_by_symbol: dict[str, dict[Any, dict[str, Any]]] | None = None,
) -> OptimizeResult:
    if not isinstance(strategy_family, str) or not strategy_family.strip():
        raise ValueError("strategy_family is required for optimization")
    if FAMILY_TO_TEMPLATE.get(strategy_family) != template:
        raise ValueError(f"strategy family {strategy_family!r} does not match template {template!r}")
    optuna.logging.set_verbosity(optuna.logging.WARNING)
    study = optuna.create_study(
        direction="maximize",
        sampler=optuna.samplers.TPESampler(seed=seed),
        study_name=f"aat_{template}",
    )

    def objective(trial: optuna.Trial) -> float:
        params = suggest_params(trial, template)
        params["strategy_family"] = strategy_family
        result = run_backtest(
            bars_by_symbol,
            source,
            params,
            cost_model,
            initial_equity=initial_equity,
            market_context=market_context,
            session_context_by_symbol=session_context_by_symbol,
        )
        m = result.metrics
        sharpe = float(m.get("sharpe", 0.0))
        max_dd = float(m.get("max_drawdown", 0.0))
        pf = min(float(m.get("profit_factor", 0.0)), 3.0)
        trades = int(m.get("num_trades", 0))
        if trades < 5:
            return -10.0
        score = sharpe - 1.5 * max_dd + 0.1 * pf
        return float(score)

    study.optimize(objective, n_trials=n_trials)
    completed = [
        t for t in study.trials if t.value is not None and t.state == optuna.trial.TrialState.COMPLETE
    ]
    values = sorted(float(t.value) for t in completed if t.value is not None)
    median = values[len(values) // 2] if values else 0.0
    best_trial = study.best_trial
    best_score = float(best_trial.value) if best_trial.value is not None else -10.0
    best_params = validate_params(
        template, {k: v for k, v in best_trial.params.items() if k in PARAM_RANGES[template]}
    )
    best_params["strategy_family"] = strategy_family
    spread = (values[-1] - values[0]) if len(values) > 1 else 0.0
    overfit_flag = bool(
        len(values) > 4 and spread > 0 and (best_score - median) > 0.6 * spread and best_score > 0
    )
    top = [
        {"number": t.number, "value": float(t.value if t.value is not None else -10.0), "params": t.params}
        for t in sorted(completed, key=lambda x: x.value if x.value is not None else -1e9, reverse=True)[:3]
    ]
    return OptimizeResult(
        best_params=best_params,
        best_score=best_score,
        median_score=median,
        n_trials=len(completed),
        overfit_flag=overfit_flag,
        top_trials=top,
    )
