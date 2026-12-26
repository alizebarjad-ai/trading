"""Unit tests for portfolio domain: NAV, PnL windows, role isolation (docs/08 phase 4)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from aat_portfolio.domain import (
    AccessDenied,
    PortfolioInfo,
    RoleBinding,
    Snapshot,
    build_portfolio_detail,
    can_view_investors,
    can_view_portfolio,
    ensure_can_view_portfolio,
    latest_snapshot,
    nav_from_daily_state,
    pnl_for_window,
    visible_portfolios,
)

NOW = datetime(2026, 12, 24, 15, 0, 0, tzinfo=UTC)
A = uuid4()
B = uuid4()


def _snapshot(portfolio_id: object, days_ago: float, nav: str, gross: str = "0") -> Snapshot:
    from uuid import UUID

    assert isinstance(portfolio_id, UUID)
    return Snapshot(
        snapshot_id=uuid4(),
        portfolio_id=portfolio_id,
        as_of=NOW - timedelta(days=days_ago),
        nav=Decimal(nav),
        gross_exposure=Decimal(gross),
        source="test",
    )


def _portfolio(portfolio_id: object, investor: object) -> PortfolioInfo:
    from uuid import UUID

    assert isinstance(portfolio_id, UUID) and isinstance(investor, UUID)
    return PortfolioInfo(
        portfolio_id=portfolio_id,
        investor_id=investor,
        name="P",
        base_currency="USD",
        mode="paper",
        status="active",
    )


def test_nav_from_daily_state() -> None:
    assert nav_from_daily_state(Decimal("100000"), Decimal("-250"), Decimal("120.5")) == Decimal("99870.5")


def test_latest_snapshot_ignores_future_rows() -> None:
    past = _snapshot(A, 1, "100")
    future = Snapshot(
        snapshot_id=uuid4(),
        portfolio_id=A,
        as_of=NOW + timedelta(seconds=1),
        nav=Decimal("999"),
        gross_exposure=Decimal("0"),
        source="test",
    )
    assert latest_snapshot((past, future), NOW) == past
    assert latest_snapshot((), NOW) is None


def test_pnl_windows_use_latest_and_anchor_visible_at_now() -> None:
    snapshots = (
        _snapshot(A, 30, "1000"),
        _snapshot(A, 7, "1050"),
        _snapshot(A, 1, "1100"),
        _snapshot(A, 0, "1125"),
    )
    assert pnl_for_window(snapshots, NOW, "daily") == Decimal("25")
    assert pnl_for_window(snapshots, NOW, "weekly") == Decimal("75")
    assert pnl_for_window(snapshots, NOW, "monthly") == Decimal("125")


def test_pnl_window_is_none_when_anchor_is_missing() -> None:
    snapshots = (
        _snapshot(A, 8, "1000"),
        _snapshot(A, 2, "1040", "250"),
        _snapshot(A, 0, "1100", "300"),
    )
    assert pnl_for_window(snapshots, NOW, "daily") == Decimal("60")
    assert pnl_for_window(snapshots, NOW, "weekly") == Decimal("100")
    assert pnl_for_window(snapshots, NOW, "monthly") is None


def test_detail_exposes_nav_gross_and_pnl_without_inventing_values() -> None:
    detail = build_portfolio_detail(_portfolio(A, uuid4()), (), NOW)
    assert detail.as_of is None
    assert detail.nav is None
    assert detail.gross_exposure is None
    assert detail.pnl_daily is None
    assert detail.pnl_weekly is None
    assert detail.pnl_monthly is None

    snapshots = (_snapshot(A, 8, "1000"), _snapshot(A, 2, "1040", "250"), _snapshot(A, 0, "1100", "300"))
    detail = build_portfolio_detail(_portfolio(A, uuid4()), snapshots, NOW)
    assert detail.nav == Decimal("1100")
    assert detail.gross_exposure == Decimal("300")
    assert detail.pnl_daily == Decimal("60")
    assert detail.pnl_weekly == Decimal("100")
    assert detail.pnl_monthly is None


def test_scoped_trader_cannot_see_another_portfolio() -> None:
    bindings = (RoleBinding(role="trader", scope_portfolio=A),)
    assert can_view_portfolio(bindings, A) is True
    assert can_view_portfolio(bindings, B) is False
    with pytest.raises(AccessDenied):
        ensure_can_view_portfolio(bindings, B)


def test_unscoped_viewer_or_trader_sees_nothing() -> None:
    for role in ("viewer", "trader"):
        bindings = (RoleBinding(role=role, scope_portfolio=None),)
        assert can_view_portfolio(bindings, A) is False
        assert can_view_portfolio(bindings, B) is False


def test_admin_and_compliance_see_all_but_investors_need_privileged_role() -> None:
    admin = (RoleBinding(role="admin", scope_portfolio=None),)
    compliance = (RoleBinding(role="compliance", scope_portfolio=None),)
    trader = (RoleBinding(role="trader", scope_portfolio=A),)
    assert can_view_portfolio(admin, A) and can_view_portfolio(admin, B)
    assert can_view_portfolio(compliance, A) and can_view_portfolio(compliance, B)
    assert can_view_investors(admin) and can_view_investors(compliance)
    assert not can_view_investors(trader)
    assert not can_view_investors(())


def test_visible_portfolios_filters_by_scope() -> None:
    portfolios = (_portfolio(A, uuid4()), _portfolio(B, uuid4()))
    scoped = visible_portfolios((RoleBinding(role="viewer", scope_portfolio=B),), portfolios)
    assert [p.portfolio_id for p in scoped] == [B]
    assert len(visible_portfolios((RoleBinding(role="compliance", scope_portfolio=None),), portfolios)) == 2
    assert visible_portfolios((), portfolios) == ()
