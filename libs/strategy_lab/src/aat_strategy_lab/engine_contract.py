"""Standard backtest engine contract (Phase 3 of integrated backtest plan).

This module defines the minimal, engine-agnostic contract that every backtest
engine must implement so that AAT can run the same strategy on multiple engines
(AAT, LEAN, ...) and compare results on identical data, assumptions and costs.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol

from aat_data.canonical import Bar

from aat_strategy_lab.costs import CostModel
from aat_strategy_lab.engine import run_backtest
from aat_strategy_lab.models import BacktestResult


@dataclass(frozen=True)
class ExecutionAssumptions:
    """Documented execution assumptions shared across engines."""

    signal_to_fill: str = "next_bar_open"
    stop_before_take_profit: bool = True
    include_costs: bool = True
    allow_lookahead: bool = False


@dataclass(frozen=True)
class EngineCapabilities:
    multi_symbol: bool = True
    intrabar_stop_tp: bool = True
    financing: bool = True
    fx_conversion: bool = True
    walk_forward: bool = False


@dataclass
class BacktestRequest:
    bars_by_symbol: dict[str, list[Bar]]
    strategy_code: str
    params: dict[str, Any]
    cost_model: CostModel
    initial_equity: float = 10000.0
    data_version: str = ""
    max_dd_halt: float = 0.25
    fx_rate: float | dict[str, float] | None = None
    assumptions: ExecutionAssumptions = field(default_factory=ExecutionAssumptions)


@dataclass(frozen=True)
class PerformanceMetrics:
    total_return: float = 0.0
    sharpe: float = 0.0
    sortino: float = 0.0
    max_drawdown: float = 0.0
    win_rate: float = 0.0
    profit_factor: float = 0.0
    num_trades: int = 0
    expectancy: float = 0.0


class BacktestEngine(Protocol):
    name: str

    def capabilities(self) -> EngineCapabilities: ...

    def run(self, request: BacktestRequest) -> BacktestResult: ...


class AATBacktestAdapter:
    """Adapter exposing the AAT engine through the standard contract."""

    name: str = "aat"

    def capabilities(self) -> EngineCapabilities:
        return EngineCapabilities()

    def run(self, request: BacktestRequest) -> BacktestResult:
        return run_backtest(
            request.bars_by_symbol,
            request.strategy_code,
            request.params,
            request.cost_model,
            initial_equity=request.initial_equity,
            data_version=request.data_version,
            max_dd_halt=request.max_dd_halt,
            fx_rate=request.fx_rate,
        )


__all__ = [
    "AATBacktestAdapter",
    "BacktestEngine",
    "BacktestRequest",
    "EngineCapabilities",
    "ExecutionAssumptions",
    "PerformanceMetrics",
]
