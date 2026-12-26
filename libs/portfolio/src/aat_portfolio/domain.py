"""Pure portfolio domain: NAV arithmetic, PnL windows and role isolation. No I/O."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from uuid import UUID

ALL_SCOPE_ROLES = frozenset({"admin", "compliance"})
GLOBAL_SCOPE_ROLES = frozenset({"risk_admin"})
SCOPED_ROLES = frozenset({"viewer", "trader"})
INVESTOR_ROLES = frozenset({"admin", "compliance"})

PNL_WINDOWS: dict[str, timedelta] = {
    "daily": timedelta(days=1),
    "weekly": timedelta(days=7),
    "monthly": timedelta(days=30),
}


class AccessDenied(PermissionError):
    """The actor has no role binding that grants access to this portfolio."""


@dataclass(frozen=True)
class RoleBinding:
    role: str
    scope_portfolio: UUID | None


@dataclass(frozen=True)
class PortfolioInfo:
    portfolio_id: UUID
    investor_id: UUID
    name: str
    base_currency: str
    mode: str
    status: str


@dataclass(frozen=True)
class Snapshot:
    snapshot_id: UUID
    portfolio_id: UUID
    as_of: datetime
    nav: Decimal
    gross_exposure: Decimal
    source: str


@dataclass(frozen=True)
class PortfolioDetail:
    portfolio: PortfolioInfo
    as_of: datetime | None
    nav: Decimal | None
    gross_exposure: Decimal | None
    pnl_daily: Decimal | None
    pnl_weekly: Decimal | None
    pnl_monthly: Decimal | None


def nav_from_daily_state(start_equity: Decimal, realized_pnl: Decimal, unrealized_pnl: Decimal) -> Decimal:
    """NAV derived from the daily state fields (docs/06 §4)."""
    return start_equity + realized_pnl + unrealized_pnl


def can_view_portfolio(bindings: tuple[RoleBinding, ...], portfolio_id: UUID) -> bool:
    """Role-scoped visibility: a scoped user can never read another portfolio (docs/03 §6).

    - admin/compliance see every portfolio.
    - risk_admin with a global binding (scope None) sees every portfolio.
    - viewer/trader (and risk_admin with a scope) see only bound portfolios.
    - No binding means no access (fail-closed).
    """
    for binding in bindings:
        if binding.role in ALL_SCOPE_ROLES:
            return True
        if binding.role in GLOBAL_SCOPE_ROLES and binding.scope_portfolio is None:
            return True
        if binding.scope_portfolio == portfolio_id and (
            binding.role in SCOPED_ROLES or binding.role in GLOBAL_SCOPE_ROLES
        ):
            return True
    return False


def can_view_investors(bindings: tuple[RoleBinding, ...]) -> bool:
    """Investor data is visible only to compliance/admin (docs/03 §2.5)."""
    return any(binding.role in INVESTOR_ROLES for binding in bindings)


def visible_portfolios(
    bindings: tuple[RoleBinding, ...], portfolios: tuple[PortfolioInfo, ...]
) -> tuple[PortfolioInfo, ...]:
    return tuple(p for p in portfolios if can_view_portfolio(bindings, p.portfolio_id))


def ensure_can_view_portfolio(bindings: tuple[RoleBinding, ...], portfolio_id: UUID) -> None:
    if not can_view_portfolio(bindings, portfolio_id):
        raise AccessDenied(f"no role binding grants access to portfolio {portfolio_id}")


def latest_snapshot(snapshots: tuple[Snapshot, ...], now: datetime) -> Snapshot | None:
    """Latest snapshot visible at `now` (anti look-ahead: `as_of <= now`)."""
    candidates = [s for s in snapshots if s.as_of <= now]
    if not candidates:
        return None
    return max(candidates, key=lambda s: s.as_of)


def pnl_for_window(snapshots: tuple[Snapshot, ...], now: datetime, window: str) -> Decimal | None:
    """NAV change over a window: latest nav minus the newest nav at/before `now - window`.

    Returns None when either end is missing: no interpolated or invented numbers.
    """
    delta = PNL_WINDOWS[window]
    latest = latest_snapshot(snapshots, now)
    if latest is None:
        return None
    anchor_at = now - delta
    anchors = [s for s in snapshots if s.as_of <= anchor_at]
    if not anchors:
        return None
    anchor = max(anchors, key=lambda s: s.as_of)
    return latest.nav - anchor.nav


def build_portfolio_detail(
    portfolio: PortfolioInfo, snapshots: tuple[Snapshot, ...], now: datetime
) -> PortfolioDetail:
    latest = latest_snapshot(snapshots, now)
    return PortfolioDetail(
        portfolio=portfolio,
        as_of=latest.as_of if latest else None,
        nav=latest.nav if latest else None,
        gross_exposure=latest.gross_exposure if latest else None,
        pnl_daily=pnl_for_window(snapshots, now, "daily"),
        pnl_weekly=pnl_for_window(snapshots, now, "weekly"),
        pnl_monthly=pnl_for_window(snapshots, now, "monthly"),
    )
