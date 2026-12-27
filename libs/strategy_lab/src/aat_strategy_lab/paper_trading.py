"""Paper trading: simulate trades without real execution.

Tracks positions, P&L, and performance metrics for paper-trading evaluation.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class PaperPosition:
    symbol: str
    side: str  # long/short
    entry_price: float
    qty: float
    entry_ts: str
    stop_loss: float | None = None
    take_profit: float | None = None


@dataclass
class PaperTrade:
    symbol: str
    side: str
    entry_price: float
    exit_price: float
    qty: float
    pnl: float
    return_pct: float
    entry_ts: str
    exit_ts: str
    exit_reason: str


@dataclass
class PaperPortfolio:
    cash: float = 10000.0
    positions: dict[str, PaperPosition] = field(default_factory=dict)
    trades: list[PaperTrade] = field(default_factory=list)
    equity: float = 10000.0

    def open_position(
        self,
        symbol: str,
        side: str,
        price: float,
        qty: float,
        ts: str,
        stop_loss: float | None = None,
        take_profit: float | None = None,
    ) -> bool:
        if symbol in self.positions:
            return False
        cost = price * qty
        if cost > self.cash:
            return False
        self.cash -= cost
        self.positions[symbol] = PaperPosition(
            symbol=symbol,
            side=side,
            entry_price=price,
            qty=qty,
            entry_ts=ts,
            stop_loss=stop_loss,
            take_profit=take_profit,
        )
        return True

    def close_position(
        self,
        symbol: str,
        price: float,
        ts: str,
        reason: str = "manual",
    ) -> PaperTrade | None:
        pos = self.positions.get(symbol)
        if pos is None:
            return None
        if pos.side == "long":
            pnl = (price - pos.entry_price) * pos.qty
        else:
            pnl = (pos.entry_price - price) * pos.qty
        return_pct = pnl / (pos.entry_price * pos.qty) if pos.entry_price * pos.qty > 0 else 0.0
        trade = PaperTrade(
            symbol=symbol,
            side=pos.side,
            entry_price=pos.entry_price,
            exit_price=price,
            qty=pos.qty,
            pnl=round(pnl, 6),
            return_pct=round(return_pct, 6),
            entry_ts=pos.entry_ts,
            exit_ts=ts,
            exit_reason=reason,
        )
        self.trades.append(trade)
        self.cash += price * pos.qty + pnl
        del self.positions[symbol]
        self.equity = self.cash + sum(
            p.entry_price * p.qty for p in self.positions.values()
        )
        return trade

    def update_prices(self, prices: dict[str, float]) -> list[PaperTrade]:
        """Check stop-loss/take-profit and auto-close."""
        closed: list[PaperTrade] = []
        for symbol in list(self.positions):
            pos = self.positions[symbol]
            price = prices.get(symbol)
            if price is None:
                continue
            if pos.side == "long":
                if pos.stop_loss is not None and price <= pos.stop_loss:
                    t = self.close_position(symbol, price, "", "stop_loss")
                    if t:
                        closed.append(t)
                elif pos.take_profit is not None and price >= pos.take_profit:
                    t = self.close_position(symbol, price, "", "take_profit")
                    if t:
                        closed.append(t)
            else:
                if pos.stop_loss is not None and price >= pos.stop_loss:
                    t = self.close_position(symbol, price, "", "stop_loss")
                    if t:
                        closed.append(t)
                elif pos.take_profit is not None and price <= pos.take_profit:
                    t = self.close_position(symbol, price, "", "take_profit")
                    if t:
                        closed.append(t)
        self.equity = self.cash + sum(
            prices.get(p.symbol, p.entry_price) * p.qty for p in self.positions.values()
        )
        return closed

    def performance(self) -> dict[str, Any]:
        """Compute performance metrics."""
        if not self.trades:
            return {
                "total_trades": 0,
                "win_rate": 0.0,
                "total_pnl": 0.0,
                "avg_pnl": 0.0,
                "max_drawdown": 0.0,
                "sharpe": 0.0,
            }
        pnls = [t.pnl for t in self.trades]
        wins = sum(1 for p in pnls if p > 0)
        total_pnl = sum(pnls)
        # Max drawdown from equity curve
        equity = self.cash - total_pnl  # starting equity approx
        peak = equity
        max_dd = 0.0
        for t in self.trades:
            equity += t.pnl
            if equity > peak:
                peak = equity
            dd = (peak - equity) / peak if peak > 0 else 0.0
            if dd > max_dd:
                max_dd = dd
        # Sharpe (simplified)
        if len(pnls) > 1:
            import statistics

            mean_pnl = statistics.mean(pnls)
            std_pnl = statistics.stdev(pnls)
            sharpe = mean_pnl / std_pnl if std_pnl > 0 else 0.0
        else:
            sharpe = 0.0
        return {
            "total_trades": len(self.trades),
            "win_rate": round(wins / len(self.trades), 4),
            "total_pnl": round(total_pnl, 6),
            "avg_pnl": round(total_pnl / len(self.trades), 6),
            "max_drawdown": round(max_dd, 6),
            "sharpe": round(sharpe, 4),
            "cash": round(self.cash, 6),
            "equity": round(self.equity, 6),
        }