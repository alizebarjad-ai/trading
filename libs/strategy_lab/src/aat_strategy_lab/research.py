"""Autonomous research cycle: hypothesis -> coded -> backtested -> optimized -> validated."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, cast
from uuid import uuid4

from aat_data.canonical import Bar, to_utc
from sqlalchemy import Engine

from aat_strategy_lab.blocks import ALLOWED_FAMILIES
from aat_strategy_lab.costs import CostModel, load_cost_model
from aat_strategy_lab.data import Dataset, load_dataset, slice_dataset
from aat_strategy_lab.engine import result_fingerprint, run_backtest
from aat_strategy_lab.gates.evaluator import evaluate_gates, load_policy
from aat_strategy_lab.generator import (
    StrategySpec,
    generate_strategy_code,
    write_artifact,
)
from aat_strategy_lab.market_context import BacktestMarketContext
from aat_strategy_lab.models import BacktestResult, Trade
from aat_strategy_lab.montecarlo import run_monte_carlo
from aat_strategy_lab.optimizer import optimize_params
from aat_strategy_lab.research_agent import ChatGateway, fallback_spec, propose_strategy
from aat_strategy_lab.sandbox import instantiate_strategy, scan_source
from aat_strategy_lab.sensitivity import run_sensitivity
from aat_strategy_lab.store import (
    create_strategy,
    record_backtest,
    record_validation,
    transition,
)
from aat_strategy_lab.stress import run_stress
from aat_strategy_lab.walkforward import run_walk_forward


@dataclass(frozen=True)
class ResearchConfig:
    symbols: tuple[str, ...]
    timeframe: str
    as_of: datetime
    family: str | None = None
    trials: int = 20
    walk_forward_folds: int = 3
    seed: int = 42
    initial_equity: float = 10000.0
    root: Path = Path("strategies")
    reports_root: Path = Path("reports/strategy_runs")
    persist: bool = True
    llm: ChatGateway | None = None
    use_llm: bool = True
    market_context: BacktestMarketContext | None = None
    data_venues: dict[str, str] | None = None


def hypothesize(dataset: Dataset) -> tuple[str, dict[str, Any]]:
    """Deterministic hypothesis from simple statistics of the dataset (no LLM, no look-ahead)."""
    rets: list[float] = []
    trend_fracs: list[float] = []
    vols: list[float] = []
    for bars in dataset.bars_by_symbol.values():
        closes = [float(b.close) for b in bars]
        if len(closes) < 60:
            continue
        rets.append(closes[-1] / closes[0] - 1.0)
        sma50 = sum(closes[-50:]) / 50.0
        trend_fracs.append(sum(1 for c in closes[-100:] if c > sma50) / max(min(len(closes), 100), 1))
        simple = [closes[i] / closes[i - 1] - 1.0 for i in range(1, len(closes))]
        mean = sum(simple) / len(simple)
        vols.append((sum((r - mean) ** 2 for r in simple) / len(simple)) ** 0.5)
    avg_ret = sum(rets) / len(rets) if rets else 0.0
    avg_trend = sum(trend_fracs) / len(trend_fracs) if trend_fracs else 0.5
    avg_vol = sum(vols) / len(vols) if vols else 0.0
    if avg_ret > 0.05 and avg_trend > 0.5:
        family = "trend_following"
    elif abs(avg_ret) < 0.02 or avg_vol < 0.01:
        family = "mean_reversion"
    else:
        family = "breakout"
    stats = {
        "avg_total_return": avg_ret,
        "avg_trend_fraction": avg_trend,
        "avg_volatility": avg_vol,
        "chosen_family": family,
    }
    return family, stats


def _split_is_oos(dataset: Dataset, fraction: float = 0.7) -> tuple[Dataset, Dataset]:
    all_ts = sorted({b.ts for bars in dataset.bars_by_symbol.values() for b in bars})
    if len(all_ts) < 30:
        raise ValueError("not enough bars for an IS/OOS split")
    cut = min(max(int(len(all_ts) * fraction), 10), len(all_ts) - 5)
    train = slice_dataset(dataset, all_ts[0], all_ts[cut - 1])
    oos = slice_dataset(dataset, all_ts[cut], all_ts[-1])
    return train, oos


def check_no_lookahead(
    bars_by_symbol: dict[str, list[Bar]],
    source: str,
    params: dict[str, Any],
    cost_model: CostModel,
    *,
    initial_equity: float = 10000.0,
    market_context: BacktestMarketContext | None = None,
) -> bool:
    """Poison the future: truncating bars must not change already-closed trades/equity."""
    all_ts = sorted({b.ts for bars in bars_by_symbol.values() for b in bars})
    if len(all_ts) < 40:
        return False
    cutoff = all_ts[int(len(all_ts) * 0.85)]
    truncated = {s: [b for b in bars if b.ts <= cutoff] for s, bars in bars_by_symbol.items()}
    if any(len(bars) < 20 for bars in truncated.values()):
        return False
    full = run_backtest(
        bars_by_symbol,
        source,
        params,
        cost_model,
        initial_equity=initial_equity,
        market_context=market_context,
    )
    part = run_backtest(
        truncated,
        source,
        params,
        cost_model,
        initial_equity=initial_equity,
        market_context=market_context,
    )
    full_trades = [
        (
            t.symbol,
            t.entry_ts,
            t.exit_ts,
            t.side,
            round(t.entry_price, 8),
            round(t.exit_price, 8),
            round(t.pnl, 8),
        )
        for t in full.trades
        if t.exit_ts <= cutoff and t.exit_reason != "end"
    ]
    part_trades = [
        (
            t.symbol,
            t.entry_ts,
            t.exit_ts,
            t.side,
            round(t.entry_price, 8),
            round(t.exit_price, 8),
            round(t.pnl, 8),
        )
        for t in part.trades
        if t.exit_reason != "end"
    ]
    if full_trades != part_trades:
        return False
    # Compare marks strictly before the cutoff bar: the truncated run force-closes any
    # open position on the cutoff bar itself (reason "end"), which adds exit cost.
    full_eq = [v for ts, v in full.equity_curve if ts < cutoff]
    part_eq = [v for ts, v in part.equity_curve if ts < cutoff]
    return (
        bool(full_eq)
        and len(full_eq) == len(part_eq)
        and all(abs(a - b) < 1e-6 for a, b in zip(full_eq, part_eq, strict=True))
    )


def _write_curve(path: Path, result: BacktestResult, run_id: str) -> None:
    path.mkdir(parents=True, exist_ok=True)
    payload = {
        "run_id": run_id,
        "metrics": result.metrics,
        "trades": [t.as_dict() for t in result.trades],
        "equity_curve": [[ts.isoformat(), value] for ts, value in result.equity_curve],
    }
    (path / f"{run_id}.json").write_text(json.dumps(payload, default=str), encoding="utf-8")


def _trades_from_dicts(rows: list[dict[str, Any]]) -> list[Trade]:
    return [
        Trade(
            symbol=str(r["symbol"]),
            side=str(r["side"]),
            entry_ts=datetime.fromisoformat(str(r["entry_ts"])),
            exit_ts=datetime.fromisoformat(str(r["exit_ts"])),
            entry_price=float(r["entry_price"]),
            exit_price=float(r["exit_price"]),
            qty=float(r["qty"]),
            pnl=float(r["pnl"]),
            return_pct=float(r["return_pct"]),
            pnl_pct_equity=float(r["pnl_pct_equity"]),
            bars_held=int(r["bars_held"]),
            exit_reason=str(r["exit_reason"]),
            regime=str(r["regime"]),
            year=int(r["year"]),
        )
        for r in rows
    ]


def _serialize_json(obj: Any) -> Any:
    if hasattr(obj, "isoformat"):
        return obj.isoformat()
    if isinstance(obj, dict):
        return {str(k): _serialize_json(v) for k, v in obj.items()}
    if isinstance(obj, list | tuple):
        return [_serialize_json(v) for v in obj]
    return obj


def _resolve_research_cost_model(
    asset_class: str,
    symbols: tuple[str, ...],
    market_context: BacktestMarketContext | None,
) -> CostModel:
    """Resolve explicit venue costs for any asset class, including gold."""
    if not symbols:
        raise ValueError("research requires at least one symbol")
    if market_context is not None:
        # The execution engine resolves each symbol's own model from the context.
        # This first model is the run-level compatibility model for optimizers.
        return market_context.cost_for(symbols[0])
    if asset_class.lower() in {"forex", "gold", "crypto"}:
        raise ValueError(
            f"{asset_class.title()} research requires --market-config with explicit account currency, "
            "venue allowlist and per-symbol cost models"
        )
    return load_cost_model(asset_class)


def run_research_cycle(engine: Engine, config: ResearchConfig) -> dict[str, Any]:
    as_of = to_utc(config.as_of)
    venue_by_symbol: dict[str, str] | None = (
        {symbol: config.market_context.instrument_for(symbol).venue for symbol in config.symbols}
        if config.market_context is not None
        else None
    )
    if config.data_venues:
        venue_by_symbol = {**(venue_by_symbol or {}), **config.data_venues}
    dataset = load_dataset(
        engine,
        symbols=list(config.symbols),
        timeframe=config.timeframe,
        as_of=as_of,
        venue_by_symbol=venue_by_symbol,
    )
    asset_class = dataset.asset_class
    cost_model = _resolve_research_cost_model(asset_class, config.symbols, config.market_context)
    train_ds, oos_ds = _split_is_oos(dataset)
    det_family, stats = hypothesize(train_ds)
    if config.family is not None:
        if config.family not in ALLOWED_FAMILIES:
            raise ValueError(f"unknown family: {config.family}")
        family = config.family
        spec: StrategySpec = fallback_spec(stats, asset_class, family, source="explicit")
        proposal_info: dict[str, Any] = {"source": "explicit", "model_ref": None, "llm_error": None}
    else:
        gateway: ChatGateway | None = config.llm
        if gateway is None and config.use_llm:
            try:
                # Load the optional Intelligence gateway only when LLM use is enabled.
                # This keeps deterministic research independent of aat-intel.
                from aat_strategy_lab.llm import gateway_from_env

                gateway = cast("ChatGateway | None", gateway_from_env(engine))
            except Exception:
                gateway = None
        proposal = propose_strategy(
            gateway, stats=stats, asset_class=asset_class, deterministic_family=det_family
        )
        spec = proposal.spec
        proposal_info = {
            "source": proposal.source,
            "model_ref": proposal.model_ref,
            "llm_error": proposal.llm_error,
        }
    family = spec.family
    template = spec.template
    source = generate_strategy_code(spec)
    ast_violations = scan_source(source)
    if ast_violations:
        raise RuntimeError("generated strategy failed AST scan: " + "; ".join(ast_violations))

    planned_strategy_id = str(uuid4())
    artifact = write_artifact(config.root, planned_strategy_id, 1, spec)
    if config.persist:
        strategy_id, version = create_strategy(
            engine,
            strategy_id=planned_strategy_id,
            name=spec.name,
            family=family,
            asset_class=asset_class,
            origin="generated",
            code_hash=artifact["code_hash"],
            entrypoint=str(artifact["manifest"]["entrypoint"]),
            params_schema=artifact["params_schema"],
            manifest=artifact["manifest"],
            created_by="strategy_research_agent",
        )
        transition(
            engine,
            strategy_id=strategy_id,
            version=version,
            to_status="hypothesis",
            actor="strategy_research_agent",
        )
    else:
        # Dry-run mode reads market data but does not mutate strategy or run tables.
        strategy_id, version = planned_strategy_id, 1

    opt = optimize_params(
        train_ds.bars_by_symbol,
        source,
        template,
        cost_model,
        n_trials=config.trials,
        seed=config.seed,
        initial_equity=config.initial_equity,
        strategy_family=family,
        market_context=config.market_context,
    )
    best_params = opt.best_params
    if config.persist:
        transition(
            engine,
            strategy_id=strategy_id,
            version=version,
            to_status="coded",
            actor="strategy_research_agent",
        )

    train_result = run_backtest(
        train_ds.bars_by_symbol,
        source,
        best_params,
        cost_model,
        initial_equity=config.initial_equity,
        data_version=train_ds.data_version,
        strategy_id=strategy_id,
        version=version,
        market_context=config.market_context,
    )
    oos_result = run_backtest(
        oos_ds.bars_by_symbol,
        source,
        best_params,
        cost_model,
        initial_equity=config.initial_equity,
        data_version=oos_ds.data_version,
        strategy_id=strategy_id,
        version=version,
        market_context=config.market_context,
    )
    if config.persist:
        transition(
            engine, strategy_id=strategy_id, version=version, to_status="backtested", actor="backtest_worker"
        )
        transition(
            engine, strategy_id=strategy_id, version=version, to_status="optimized", actor="optimizer_worker"
        )

    train_run_id = str(uuid4())
    oos_run_id = str(uuid4())
    _write_curve(config.reports_root, train_result, train_run_id)
    _write_curve(config.reports_root, oos_result, oos_run_id)
    if config.persist:
        recorded_train_id = record_backtest(
            engine,
            strategy_id=strategy_id,
            version=version,
            result=train_result,
            universe=list(config.symbols),
            timeframes=[config.timeframe],
            is_oos=False,
            equity_curve_ref=str(config.reports_root / f"{train_run_id}.json"),
            run_id=train_run_id,
        )
        recorded_oos_id = record_backtest(
            engine,
            strategy_id=strategy_id,
            version=version,
            result=oos_result,
            universe=list(config.symbols),
            timeframes=[config.timeframe],
            is_oos=True,
            equity_curve_ref=str(config.reports_root / f"{oos_run_id}.json"),
            run_id=oos_run_id,
        )
    else:
        recorded_train_id, recorded_oos_id = train_run_id, oos_run_id

    policy = load_policy()
    wf = run_walk_forward(
        train_ds,
        source=source,
        template=template,
        cost_model=cost_model,
        n_folds=config.walk_forward_folds,
        trials_per_fold=max(3, config.trials // 3),
        seed=config.seed,
        initial_equity=config.initial_equity,
        max_holding_period=int(best_params.get("max_bars", 0)),
        embargo_bars=int(best_params.get("max_bars", 0)),
        family=family,
        market_context=config.market_context,
    )
    wf_public = {k: v for k, v in wf.items() if k != "oos_trades"}
    mc = run_monte_carlo(
        oos_result.trades,
        initial_equity=config.initial_equity,
        data_years=max(float(oos_result.metrics.get("data_years", 1.0)), 0.01),
        n_samples=int(policy["mc_samples"]),
        seed=config.seed,
        equity_curve=oos_result.equity_curve,
    )
    stress = run_stress(
        oos_ds.bars_by_symbol,
        source=source,
        params=best_params,
        cost_model=cost_model,
        tolerance=float(policy["stress_max_loss"]),
        initial_equity=config.initial_equity,
        market_context=config.market_context,
    )
    sensitivity = run_sensitivity(
        oos_ds.bars_by_symbol,
        source=source,
        template=template,
        base_params=best_params,
        cost_model=cost_model,
        base_expectancy=float(oos_result.metrics.get("expectancy", 0.0)),
        initial_equity=config.initial_equity,
        max_drop=float(policy["sensitivity_max_drop"]),
        market_context=config.market_context,
    )

    unit_tests_ok = False
    try:
        cls = instantiate_strategy(source, best_params)
        unit_tests_ok = (
            cls.manifest().get("entrypoint") == "strategy.py:TradingStrategy"
            and callable(getattr(cls, "on_bar", None))
            and callable(getattr(cls, "on_position", None))
        )
    except Exception:
        unit_tests_ok = False
    no_lookahead = check_no_lookahead(
        oos_ds.bars_by_symbol,
        source,
        best_params,
        cost_model,
        initial_equity=config.initial_equity,
        market_context=config.market_context,
    )
    repeat = run_backtest(
        oos_ds.bars_by_symbol,
        source,
        best_params,
        cost_model,
        initial_equity=config.initial_equity,
        data_version=oos_ds.data_version,
        market_context=config.market_context,
    )
    reproducible = result_fingerprint(oos_result) == result_fingerprint(repeat)
    technical_checks = {
        "ast_scan": not ast_violations,
        "strategy_contract_checks": unit_tests_ok,
        "no_lookahead": no_lookahead,
        "reproducible": reproducible,
    }
    gates = evaluate_gates(
        policy=policy,
        train_metrics=train_result.metrics,
        oos_metrics=oos_result.metrics,
        oos_trades=oos_result.trades,
        walk_forward=wf,
        monte_carlo=mc,
        stress=stress,
        sensitivity=sensitivity,
        technical_checks=technical_checks,
        evidence_run_ids=[recorded_train_id, recorded_oos_id],
    )
    if config.persist:
        record_validation(
            engine,
            strategy_id=strategy_id,
            version=version,
            kind="walk_forward",
            input_runs=[recorded_train_id],
            result=wf_public,
            passed=bool(gates["gates"]["G5"]["passed"]),
        )
        record_validation(
            engine,
            strategy_id=strategy_id,
            version=version,
            kind="monte_carlo",
            input_runs=[recorded_oos_id],
            result=mc,
            passed=bool(gates["gates"]["G6"]["passed"]),
        )
        record_validation(
            engine,
            strategy_id=strategy_id,
            version=version,
            kind="stress",
            input_runs=[recorded_oos_id],
            result=stress,
            passed=bool(gates["gates"]["G7"]["passed"]),
        )
        record_validation(
            engine,
            strategy_id=strategy_id,
            version=version,
            kind="sensitivity",
            input_runs=[recorded_oos_id],
            result=sensitivity,
            passed=bool(gates["gates"]["G8"]["passed"]),
        )
        record_validation(
            engine,
            strategy_id=strategy_id,
            version=version,
            kind="combined",
            input_runs=[recorded_train_id, recorded_oos_id],
            result=gates,
            passed=bool(gates["passed"]),
        )
        if gates["passed"]:
            transition(
                engine,
                strategy_id=strategy_id,
                version=version,
                to_status="validated",
                actor="strategy_evaluation_agent",
            )

    result: dict[str, Any] = _serialize_json(
        {
            "strategy_id": strategy_id,
            "version": version,
            "name": spec.name,
            "family": family,
            "template": template,
            "asset_class": asset_class,
            "data_quality": dataset.data_quality,
            "status": "validated" if gates["passed"] else "optimized",
            "code_hash": artifact["code_hash"],
            "strategy_dir": str(config.root / strategy_id / str(version)),
            "hypothesis": stats,
            "proposal": proposal_info,
            "optimization": {
                "n_trials": opt.n_trials,
                "best_score": opt.best_score,
                "median_score": opt.median_score,
                "overfit_flag": opt.overfit_flag,
                "best_params": best_params,
            },
            "train": {"run_id": recorded_train_id, "metrics": train_result.metrics},
            "oos": {"run_id": recorded_oos_id, "metrics": oos_result.metrics},
            "walk_forward": wf_public,
            "monte_carlo": mc,
            "stress": stress,
            "sensitivity": sensitivity,
            "technical_checks": technical_checks,
            "gates": gates,
        }
    )
    return result
