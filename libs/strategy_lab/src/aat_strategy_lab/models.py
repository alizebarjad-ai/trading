"""Core value objects for the strategy lab (pure, no I/O)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any


@dataclass(frozen=True)
class Signal:
    direction: str  # "long" | "short"
    stop_distance: float  # price units
    take_profit_distance: float | None
    rationale_code: str


@dataclass(frozen=True)
class Trade:
    symbol: str
    side: str  # long | short
    entry_ts: datetime
    exit_ts: datetime
    entry_price: float
    exit_price: float
    qty: float
    pnl: float
    return_pct: float
    pnl_pct_equity: float
    bars_held: int
    exit_reason: str  # signal | stop | take_profit | time | end
    regime: str
    year: int
    fx_rate: float = 1.0

    def as_dict(self) -> dict[str, Any]:
        return {
            "symbol": self.symbol,
            "side": self.side,
            "entry_ts": self.entry_ts.isoformat(),
            "exit_ts": self.exit_ts.isoformat(),
            "entry_price": self.entry_price,
            "exit_price": self.exit_price,
            "qty": self.qty,
            "pnl": self.pnl,
            "return_pct": self.return_pct,
            "pnl_pct_equity": self.pnl_pct_equity,
            "bars_held": self.bars_held,
            "exit_reason": self.exit_reason,
            "regime": self.regime,
            "year": self.year,
            "fx_rate": self.fx_rate,
        }


@dataclass
class BacktestResult:
    trades: list[Trade]
    equity_curve: list[tuple[datetime, float]]
    metrics: dict[str, Any]
    data_version: str
    symbols: list[str]
    start: datetime
    end: datetime
    cost_model: dict[str, Any]
    params: dict[str, Any]
    halted: bool
    initial_equity: float
    code_hash: str
    state: dict[str, Any] = field(default_factory=dict)
