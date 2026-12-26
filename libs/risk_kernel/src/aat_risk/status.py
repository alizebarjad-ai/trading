"""Pure computation of risk limit usage for status views (docs/03 §2.6)."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from aat_risk.policy import RiskPolicy

ZERO = Decimal("0")
HUNDRED = Decimal("100")


def _pct(used: Decimal, cap: Decimal) -> Decimal | None:
    if cap <= ZERO:
        return None
    return used / cap * HUNDRED


@dataclass(frozen=True)
class RiskUsage:
    equity: Decimal | None
    open_risk: Decimal | None
    max_open_risk: Decimal | None
    open_risk_utilization_pct: Decimal | None
    daily_pnl: Decimal | None
    daily_loss_limit: Decimal | None
    daily_loss_utilization_pct: Decimal | None
    drawdown_pct: Decimal | None
    drawdown_stop_pct: Decimal
    drawdown_warning_pct: Decimal
    drawdown_utilization_pct: Decimal | None
    halted: bool | None


def compute_usage(policy: RiskPolicy, daily: dict[str, Any] | None) -> RiskUsage:
    """Limit usage from a risk.daily_state row; missing values stay None (no fake data)."""
    if daily is None:
        return RiskUsage(
            equity=None,
            open_risk=None,
            max_open_risk=None,
            open_risk_utilization_pct=None,
            daily_pnl=None,
            daily_loss_limit=None,
            daily_loss_utilization_pct=None,
            drawdown_pct=None,
            drawdown_stop_pct=policy.drawdown_stop_pct,
            drawdown_warning_pct=policy.drawdown_warning_pct,
            drawdown_utilization_pct=None,
            halted=None,
        )
    start_equity = Decimal(str(daily["start_equity"]))
    realized = Decimal(str(daily["realized_pnl"]))
    unrealized = Decimal(str(daily["unrealized_pnl"]))
    peak = Decimal(str(daily["peak_equity"]))
    open_risk = Decimal(str(daily["open_risk"]))
    equity = start_equity + realized + unrealized
    daily_pnl = realized + unrealized
    max_open_risk = equity * policy.max_open_risk_pct / HUNDRED
    daily_loss_limit = start_equity * policy.daily_loss_limit_pct / HUNDRED
    drawdown_pct = ((peak - equity) / peak * HUNDRED) if peak > ZERO else None
    drawdown_stop = policy.drawdown_stop_pct
    return RiskUsage(
        equity=equity,
        open_risk=open_risk,
        max_open_risk=max_open_risk,
        open_risk_utilization_pct=_pct(open_risk, max_open_risk),
        daily_pnl=daily_pnl,
        daily_loss_limit=daily_loss_limit,
        # usage of the daily loss budget: how much of the allowed loss is used
        daily_loss_utilization_pct=(_pct(-daily_pnl, daily_loss_limit) if daily_loss_limit > ZERO else None),
        drawdown_pct=drawdown_pct,
        drawdown_stop_pct=drawdown_stop,
        drawdown_warning_pct=policy.drawdown_warning_pct,
        drawdown_utilization_pct=_pct(drawdown_pct, drawdown_stop) if drawdown_pct is not None else None,
        halted=bool(daily["halted"]),
    )
