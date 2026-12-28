"""Deterministic G1-G12 gate evaluator (docs/07 §5).

The LLM/strategy agent may explain a decision, but gate pass/fail is computed here
from metrics only. All G1-G12 must pass before paper activation is allowed.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from aat_strategy_lab.models import Trade


def load_policy(path: Path | None = None) -> dict[str, Any]:
    policy_path = path or Path(__file__).resolve().parent / "policy.yaml"
    data = yaml.safe_load(policy_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("gate policy must be a mapping")
    return data


def _gate(
    passed: bool, value: Any, threshold: Any, evidence: list[str], status: str | None = None
) -> dict[str, Any]:
    return {
        "passed": bool(passed),
        "status": status or ("passed" if passed else "failed"),
        "value": value,
        "threshold": threshold,
        "evidence_run_ids": evidence,
    }


def _concentration(trades: list[Trade], asset_max: float, year_max: float) -> dict[str, Any]:
    total_profit = sum(t.pnl for t in trades if t.pnl > 0)
    if total_profit <= 0:
        return {
            "passed": False,
            "max_asset_share": 1.0,
            "max_year_share": 1.0,
            "threshold": [asset_max, year_max],
        }
    by_asset: dict[str, float] = {}
    by_year: dict[int, float] = {}
    for t in trades:
        if t.pnl > 0:
            by_asset[t.symbol] = by_asset.get(t.symbol, 0.0) + t.pnl
            by_year[t.year] = by_year.get(t.year, 0.0) + t.pnl
    max_asset = max((v / total_profit for v in by_asset.values()), default=0.0)
    max_year = max((v / total_profit for v in by_year.values()), default=0.0)
    return {
        "passed": max_asset <= asset_max and max_year <= year_max,
        "max_asset_share": max_asset,
        "max_year_share": max_year,
        "threshold": [asset_max, year_max],
    }


def evaluate_regime_stability(trades: list[Trade], min_count: int, max_loss_share: float) -> dict[str, Any]:
    by_regime: dict[str, float] = {}
    counts: dict[str, int] = {}
    for t in trades:
        by_regime[t.regime] = by_regime.get(t.regime, 0.0) + t.pnl
        counts[t.regime] = counts.get(t.regime, 0) + 1
    total_profit = sum(t.pnl for t in trades if t.pnl > 0)
    regimes = sorted(counts)
    worst_share = 0.0
    if total_profit > 0:
        losses = [(-pnl) / total_profit for pnl in by_regime.values() if pnl < 0]
        worst_share = max(losses, default=0.0)
    passed = len(regimes) >= min_count and total_profit > 0 and worst_share <= max_loss_share
    return {
        "passed": passed,
        "regimes": regimes,
        "counts": counts,
        "worst_loss_share": worst_share,
        "threshold": {"min_count": min_count, "max_loss_share": max_loss_share},
    }


def evaluate_gates(
    *,
    policy: dict[str, Any],
    train_metrics: dict[str, Any],
    oos_metrics: dict[str, Any],
    oos_trades: list[Trade],
    walk_forward: dict[str, Any],
    monte_carlo: dict[str, Any],
    stress: dict[str, Any],
    sensitivity: dict[str, Any],
    technical_checks: dict[str, bool],
    evidence_run_ids: list[str] | None = None,
) -> dict[str, Any]:
    evidence = evidence_run_ids or []
    p = policy
    gates: dict[str, dict[str, Any]] = {}

    data_years = float(oos_metrics.get("data_years", 0.0))
    total_years = float(train_metrics.get("data_years", 0.0)) + data_years
    regime_labels = set(train_metrics.get("regimes_traded", [])) | set(oos_metrics.get("regimes_traded", []))
    regime_cycles = len(regime_labels) or max(
        int(oos_metrics.get("regime_cycles", 0)),
        int(train_metrics.get("regime_cycles", 0)),
    )
    train_trades = int(train_metrics.get("num_trades", 0))
    oos_trades_n = int(oos_metrics.get("num_trades", 0))
    g1_ok = (
        train_trades >= int(p["min_train_trades"])
        and oos_trades_n >= int(p["min_oos_trades"])
        and total_years >= float(p["min_data_years"])
        and regime_cycles >= int(p["min_regime_cycles"])
    )
    gates["G1"] = _gate(
        g1_ok,
        {
            "train_trades": train_trades,
            "oos_trades": oos_trades_n,
            "data_years": total_years,
            "regime_cycles": regime_cycles,
        },
        {
            "min_train_trades": p["min_train_trades"],
            "min_oos_trades": p["min_oos_trades"],
            "min_data_years": p["min_data_years"],
            "min_regime_cycles": p["min_regime_cycles"],
        },
        evidence,
        status="insufficient_data"
        if not g1_ok
        and (
            train_trades < int(p["min_train_trades"])
            or oos_trades_n < int(p["min_oos_trades"])
            or total_years < float(p["min_data_years"])
            or regime_cycles < int(p["min_regime_cycles"])
        )
        else None,
    )

    net_return = float(oos_metrics.get("total_return", 0.0))
    pf = float(oos_metrics.get("profit_factor", 0.0))
    gates["G2"] = _gate(
        net_return > float(p["min_net_return"]) and pf > float(p["min_profit_factor"]),
        {"net_return": net_return, "profit_factor": pf},
        {"min_net_return": p["min_net_return"], "min_profit_factor": p["min_profit_factor"]},
        evidence,
        status="insufficient_data" if oos_trades_n == 0 else None,
    )

    sharpe = float(oos_metrics.get("sharpe", 0.0))
    sortino = float(oos_metrics.get("sortino", 0.0))
    calmar = float(oos_metrics.get("calmar", 0.0))
    gates["G3"] = _gate(
        sharpe >= float(p["min_sharpe"])
        and sortino >= float(p["min_sortino"])
        and calmar >= float(p["min_calmar"]),
        {"sharpe": sharpe, "sortino": sortino, "calmar": calmar},
        {"min_sharpe": p["min_sharpe"], "min_sortino": p["min_sortino"], "min_calmar": p["min_calmar"]},
        evidence,
        status="insufficient_data" if oos_trades_n == 0 or data_years <= 0 else None,
    )

    max_dd = float(oos_metrics.get("max_drawdown", 0.0))
    train_dd = float(train_metrics.get("max_drawdown", 0.0))
    gates["G4"] = _gate(
        max_dd <= float(p["max_drawdown"]) and max_dd <= float(p["max_dd_vs_train"]) * max(train_dd, 1e-9),
        {"max_drawdown": max_dd, "train_max_drawdown": train_dd},
        {"max_drawdown": p["max_drawdown"], "max_dd_vs_train": p["max_dd_vs_train"]},
        evidence,
        status="insufficient_data" if train_trades == 0 or oos_trades_n == 0 else None,
    )

    wfo_eff = float(walk_forward.get("efficiency", 0.0))
    wfo_pos = float(walk_forward.get("positive_fraction", 0.0))
    gates["G5"] = _gate(
        bool(walk_forward.get("efficiency_valid", False))
        and int(walk_forward.get("no_trade_windows", 0)) == 0
        and int(walk_forward.get("invalid_windows", 0)) == 0
        and wfo_eff >= float(p["min_wfo_efficiency"])
        and wfo_pos >= float(p["min_wfo_positive_windows"]),
        {"efficiency": wfo_eff, "positive_fraction": wfo_pos},
        {"min_efficiency": p["min_wfo_efficiency"], "min_positive_windows": p["min_wfo_positive_windows"]},
        evidence,
        status="insufficient_data"
        if not bool(walk_forward.get("efficiency_valid", False))
        or int(walk_forward.get("invalid_windows", 0)) > 0
        else None,
    )

    mc_p5 = float(monte_carlo.get("p5_annual_return", -1.0))
    mc_dd = float(monte_carlo.get("p95_max_drawdown", 1.0))
    gates["G6"] = _gate(
        monte_carlo.get("status", "valid") == "valid"
        and mc_p5 > float(p["mc_p5_annual_return_min"])
        and mc_dd <= float(p["mc_p95_max_dd_max"]),
        {"p5_annual_return": mc_p5, "p95_max_drawdown": mc_dd},
        {"p5_min": p["mc_p5_annual_return_min"], "p95_max_dd": p["mc_p95_max_dd_max"]},
        evidence,
        status="insufficient_data" if monte_carlo.get("status") == "insufficient_data" else None,
    )

    stress_ok = (
        bool(stress.get("passed", False))
        and bool(stress.get("all_scenarios_exercised", True))
        and float(stress.get("max_loss", 1.0)) <= float(p["stress_max_loss"])
    )
    gates["G7"] = _gate(
        stress_ok,
        {
            "max_loss": float(stress.get("max_loss", 1.0)),
            "safe_mode_all": bool(stress.get("safe_mode_all", False)),
        },
        {"max_loss": p["stress_max_loss"], "requires_safe_mode": True},
        evidence,
        status="insufficient_data" if not bool(stress.get("all_scenarios_exercised", True)) else None,
    )

    gates["G8"] = _gate(
        bool(sensitivity.get("passed", False)),
        {
            "base_expectancy": float(sensitivity.get("base_expectancy", 0.0)),
            "all_positive": bool(sensitivity.get("all_positive", False)),
            "cliff": bool(sensitivity.get("cliff", True)),
        },
        {"max_drop": p["sensitivity_max_drop"], "requires_positive_expectancy": True},
        evidence,
        status="insufficient_data" if sensitivity.get("status") == "insufficient_data" else None,
    )

    conc = _concentration(oos_trades, float(p["concentration_asset_max"]), float(p["concentration_year_max"]))
    gates["G9"] = _gate(
        bool(conc["passed"]),
        {"max_asset_share": conc["max_asset_share"], "max_year_share": conc["max_year_share"]},
        conc["threshold"],
        evidence,
        status="insufficient_data"
        if not oos_trades or len({trade.year for trade in oos_trades}) < 2
        else None,
    )

    cvar = float(oos_metrics.get("cvar_95", 0.0))
    worst_trade = float(oos_metrics.get("worst_trade_pnl_pct", 0.0))
    worst_limit = float(p["worst_trade_vs_risk"]) * float(p["risk_per_trade_nominal"])
    gates["G10"] = _gate(
        cvar >= -float(p["cvar_95_max"]) and worst_trade >= -worst_limit,
        {"cvar_95": cvar, "worst_trade_pnl_pct": worst_trade},
        {"cvar_95_min": -p["cvar_95_max"], "worst_trade_min": -worst_limit},
        evidence,
        status="insufficient_data" if oos_trades_n == 0 else None,
    )

    regime = evaluate_regime_stability(
        oos_trades, int(p["regime_min_count"]), float(p["regime_max_loss_share"])
    )
    gates["G11"] = _gate(
        bool(regime["passed"]),
        regime,
        regime["threshold"],
        evidence,
        status="insufficient_data"
        if not oos_trades or len(regime["regimes"]) < int(p["regime_min_count"])
        else None,
    )

    required_checks = ("ast_scan", "strategy_contract_checks", "no_lookahead", "reproducible")
    tech_ok = all(bool(technical_checks.get(k, False)) for k in required_checks)
    gates["G12"] = _gate(tech_ok, dict(technical_checks), list(required_checks), evidence)

    passed = all(g["passed"] for g in gates.values())
    return {
        "gates": gates,
        "passed": passed,
        "passed_count": sum(1 for g in gates.values() if g["passed"]),
        "failed_gates": [k for k, g in gates.items() if not g["passed"]],
        "policy_version": "gates_policy:v2",
    }
