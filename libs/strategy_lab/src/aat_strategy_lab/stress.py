"""Stress scenarios: volatility x2, spread x3, data gap and price gap (docs/07 §5 G7)."""

from __future__ import annotations

import math
from dataclasses import replace
from datetime import datetime
from decimal import Decimal
from typing import Any

from aat_data.canonical import Bar

from aat_strategy_lab.costs import CostModel, stress_cost_model
from aat_strategy_lab.engine import run_backtest
from aat_strategy_lab.market_context import BacktestMarketContext


def scale_volatility(bars_by_symbol: dict[str, list[Bar]], factor: float = 2.0) -> dict[str, list[Bar]]:
    """Scale candle log-returns around the previous close without fabricating prices.

    A linear shock can cross zero and the old implementation hid that failure by
    clamping OHLC values, changing the candle geometry. Log-return scaling keeps
    every transformed price positive and preserves OHLC ordering.
    """
    if not math.isfinite(factor) or factor <= 0:
        raise ValueError("factor must be finite and positive")
    out: dict[str, list[Bar]] = {}
    for symbol, bars in bars_by_symbol.items():
        new_bars: list[Bar] = []
        if not bars:
            out[symbol] = []
            continue
        reference_close = float(bars[0].open)
        stressed_reference_close = reference_close
        for bar in bars:
            o, h, low, c = float(bar.open), float(bar.high), float(bar.low), float(bar.close)
            if min(reference_close, stressed_reference_close, o, h, low, c) <= 0 or not all(
                math.isfinite(value) for value in (reference_close, stressed_reference_close, o, h, low, c)
            ):
                raise ValueError(f"volatility stress requires finite positive OHLC prices for {symbol}")

            def shock(
                price: float,
                base: float = reference_close,
                stressed_base: float = stressed_reference_close,
            ) -> float:
                return stressed_base * math.exp(factor * math.log(price / base))

            new_o, new_h, new_l, new_c = (shock(value) for value in (o, h, low, c))
            new_h = max(new_h, new_o, new_c)
            new_l = min(new_l, new_o, new_c)
            if not all(math.isfinite(value) and value > 0 for value in (new_o, new_h, new_l, new_c)):
                raise ValueError(f"volatility stress produced an invalid price for {symbol}")
            new_bars.append(
                Bar(
                    ts=bar.ts,
                    open=Decimal(str(round(new_o, 8))),
                    high=Decimal(str(round(new_h, 8))),
                    low=Decimal(str(round(new_l, 8))),
                    close=Decimal(str(round(new_c, 8))),
                    volume=bar.volume,
                )
            )
            reference_close = c
            stressed_reference_close = new_c
        out[symbol] = new_bars
    return out


def drop_data_gap(bars_by_symbol: dict[str, list[Bar]], fraction: float = 0.1) -> dict[str, list[Bar]]:
    out: dict[str, list[Bar]] = {}
    for symbol, bars in bars_by_symbol.items():
        n = len(bars)
        if n < 10:
            out[symbol] = list(bars)
            continue
        gap = max(1, int(n * fraction))
        start = int(n * 0.45)
        out[symbol] = bars[:start] + bars[start + gap :]
    return out


def inject_price_gap(bars_by_symbol: dict[str, list[Bar]], fraction: float = 0.05) -> dict[str, list[Bar]]:
    """Apply an adverse gap at 50% of the series (prices multiplied by 1 - fraction)."""
    out: dict[str, list[Bar]] = {}
    for symbol, bars in bars_by_symbol.items():
        n = len(bars)
        start = int(n * 0.5)
        new_bars: list[Bar] = []
        for i, bar in enumerate(bars):
            if i < start:
                new_bars.append(bar)
                continue
            factor = Decimal(str(round(1.0 - fraction, 6)))
            new_bars.append(
                Bar(
                    ts=bar.ts,
                    open=(bar.open * factor).quantize(Decimal("0.00000001")),
                    high=(bar.high * factor).quantize(Decimal("0.00000001")),
                    low=(bar.low * factor).quantize(Decimal("0.00000001")),
                    close=(bar.close * factor).quantize(Decimal("0.00000001")),
                    volume=bar.volume,
                )
            )
        out[symbol] = new_bars
    return out


def run_stress(
    bars_by_symbol: dict[str, list[Bar]],
    *,
    source: str,
    params: dict[str, Any],
    cost_model: CostModel,
    tolerance: float = 0.15,
    initial_equity: float = 10000.0,
    market_context: BacktestMarketContext | None = None,
    session_context_by_symbol: dict[str, dict[datetime | str, dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    scenarios: dict[str, dict[str, Any]] = {}
    baseline = run_backtest(
        bars_by_symbol,
        source,
        params,
        cost_model,
        initial_equity=initial_equity,
        market_context=market_context,
        session_context_by_symbol=session_context_by_symbol,
    )
    baseline_trades = int(baseline.metrics["num_trades"])

    def _eval(
        name: str,
        bars: dict[str, list[Bar]],
        cost: CostModel,
        context: BacktestMarketContext | None = None,
    ) -> None:
        result = run_backtest(
            bars,
            source,
            params,
            cost,
            initial_equity=initial_equity,
            market_context=market_context if context is None else context,
            session_context_by_symbol=session_context_by_symbol,
        )
        loss = max(0.0, -float(result.metrics["total_return"]))
        max_dd = float(result.metrics["max_drawdown"])
        safe_mode = result.halted or max_dd <= tolerance
        num_trades = int(result.metrics["num_trades"])
        exercised = baseline_trades > 0 and num_trades > 0
        passed = exercised and loss <= tolerance and max_dd <= tolerance and safe_mode
        scenarios[name] = {
            "loss": loss,
            "max_drawdown": max_dd,
            "halted": result.halted,
            "safe_mode": safe_mode,
            "passed": passed,
            "num_trades": num_trades,
            "baseline_trades": baseline_trades,
            "exercised": exercised,
            "status": "valid" if exercised else "insufficient_data",
        }

    stressed_context = None
    if market_context is not None:
        stressed_context = replace(
            market_context,
            cost_models={
                key: stress_cost_model(model, spread_mult=3.0)
                for key, model in market_context.cost_models.items()
            },
        )
    _eval("volatility_x2", scale_volatility(bars_by_symbol, 2.0), cost_model)
    _eval(
        "spread_x3",
        bars_by_symbol,
        stress_cost_model(cost_model, spread_mult=3.0),
        context=stressed_context,
    )
    _eval("data_gap", drop_data_gap(bars_by_symbol), cost_model)
    _eval("price_gap", inject_price_gap(bars_by_symbol), cost_model)
    max_loss = max(s["loss"] for s in scenarios.values())
    all_passed = all(s["passed"] for s in scenarios.values())
    return {
        "scenarios": scenarios,
        "max_loss": max_loss,
        "tolerance": tolerance,
        "safe_mode_all": all(s["safe_mode"] for s in scenarios.values()),
        "all_scenarios_exercised": all(s["exercised"] for s in scenarios.values()),
        "passed": all_passed,
        "scenario_timestamps": {k: datetime.now().isoformat() for k in scenarios},
    }
