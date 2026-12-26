"""Integration tests for portfolio core: snapshots, NAV, role isolation (docs/08 phase 4)."""

from __future__ import annotations

import os
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from aat_portfolio.domain import AccessDenied, RoleBinding
from aat_portfolio.store import (
    create_snapshot,
    get_portfolio,
    list_portfolios,
    portfolio_detail,
    snapshot_from_daily_state,
)
from sqlalchemy import Engine, text

TEST_DB_URL = os.environ.get("AAT_TEST_DATABASE_URL")

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not TEST_DB_URL, reason="AAT_TEST_DATABASE_URL is not set"),
]

NOW = datetime(2026, 12, 24, 15, 0, 0, tzinfo=UTC)
COMPLIANCE = (RoleBinding(role="compliance", scope_portfolio=None),)


@pytest.fixture(scope="module")
def engine() -> Iterator[Engine]:
    assert TEST_DB_URL is not None
    from aat_core.db.session import make_engine
    from alembic import command
    from alembic.config import Config

    os.environ["AAT_MIGRATION_DATABASE_URL"] = TEST_DB_URL
    command.upgrade(Config("infra/migrations/alembic.ini"), "head")
    eng = make_engine(TEST_DB_URL)
    yield eng
    eng.dispose()


def _seed(engine: Engine) -> dict[str, str]:
    """One investor with two portfolios, a second investor with one portfolio."""
    ids = {
        "investor": str(uuid4()),
        "other_investor": str(uuid4()),
        "a1": str(uuid4()),
        "a2": str(uuid4()),
        "b1": str(uuid4()),
    }
    with engine.begin() as conn:
        for key, name in (("investor", "Inv A"), ("other_investor", "Inv B")):
            conn.execute(
                text(
                    "INSERT INTO core.investors (investor_id, kind, display_name, country) "
                    "VALUES (:id, 'self', :name, 'DE')"
                ),
                {"id": ids[key], "name": name},
            )
        for key, investor, name in (
            ("a1", "investor", "Portfolio A1"),
            ("a2", "investor", "Portfolio A2"),
            ("b1", "other_investor", "Portfolio B1"),
        ):
            conn.execute(
                text(
                    "INSERT INTO core.portfolios (portfolio_id, investor_id, name, mode, status) "
                    "VALUES (:pid, :iid, :name, 'paper', 'active')"
                ),
                {"pid": ids[key], "iid": ids[investor], "name": name},
            )
    return ids


def test_multi_portfolio_snapshots_nav_and_pnl_windows(engine: Engine) -> None:
    ids = _seed(engine)
    a1, a2, b1 = UUID(ids["a1"]), UUID(ids["a2"]), UUID(ids["b1"])

    older = create_snapshot(
        engine,
        portfolio_id=a1,
        as_of=NOW - timedelta(days=2),
        nav=Decimal("100000"),
        gross_exposure=Decimal("30000"),
        source="test",
    )
    again = create_snapshot(
        engine,
        portfolio_id=a1,
        as_of=NOW - timedelta(days=2),
        nav=Decimal("999999"),
        gross_exposure=Decimal("0"),
        source="test",
    )
    assert again == older  # idempotent per (portfolio, as_of)
    create_snapshot(
        engine,
        portfolio_id=a1,
        as_of=NOW - timedelta(hours=1),
        nav=Decimal("102000"),
        gross_exposure=Decimal("35000"),
        source="test",
    )
    create_snapshot(
        engine,
        portfolio_id=a2,
        as_of=NOW,
        nav=Decimal("50000"),
        gross_exposure=Decimal("10000"),
        source="test",
    )
    create_snapshot(
        engine,
        portfolio_id=b1,
        as_of=NOW + timedelta(minutes=5),  # future row: must not be visible at NOW
        nav=Decimal("777777"),
        gross_exposure=Decimal("0"),
        source="test",
    )

    detail = portfolio_detail(engine, portfolio_id=a1, bindings=COMPLIANCE, now=NOW)
    assert detail.nav == Decimal("102000")
    assert detail.gross_exposure == Decimal("35000")
    assert detail.as_of == NOW - timedelta(hours=1)
    assert detail.pnl_daily == Decimal("2000")
    assert detail.pnl_weekly is None  # no snapshot at/before now - 7 days
    assert detail.pnl_monthly is None

    b_detail = portfolio_detail(engine, portfolio_id=b1, bindings=COMPLIANCE, now=NOW)
    assert b_detail.nav is None  # only a future snapshot exists: no invented data

    with engine.connect() as conn:
        audit_count = conn.execute(
            text(
                "SELECT count(*) FROM audit.events WHERE action = 'portfolio.snapshot.recorded' "
                "AND payload->>'portfolio_id' = :pid"
            ),
            {"pid": ids["a1"]},
        ).scalar()
    assert int(audit_count or 0) == 2


def test_role_isolation_between_portfolios(engine: Engine) -> None:
    ids = _seed(engine)
    a1, a2, b1 = UUID(ids["a1"]), UUID(ids["a2"]), UUID(ids["b1"])

    trader_bindings = (RoleBinding(role="trader", scope_portfolio=a1),)
    visible = {p.portfolio_id for p in list_portfolios(engine, trader_bindings)}
    assert a1 in visible
    assert a2 not in visible
    assert b1 not in visible

    assert get_portfolio(engine, portfolio_id=a1, bindings=trader_bindings).portfolio_id == a1
    with pytest.raises(AccessDenied):
        get_portfolio(engine, portfolio_id=b1, bindings=trader_bindings)
    with pytest.raises(AccessDenied):
        portfolio_detail(engine, portfolio_id=a2, bindings=trader_bindings, now=NOW)

    unscoped_viewer = (RoleBinding(role="viewer", scope_portfolio=None),)
    assert list_portfolios(engine, unscoped_viewer) == ()

    all_visible = {p.portfolio_id for p in list_portfolios(engine, COMPLIANCE)}
    assert {a1, a2, b1} <= all_visible


def test_snapshot_from_daily_state_uses_nav_formula(engine: Engine) -> None:
    ids = _seed(engine)
    a1 = UUID(ids["a1"])
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO risk.daily_state (portfolio_id, trading_day, start_equity, realized_pnl, "
                "unrealized_pnl, peak_equity, open_risk, halted) "
                "VALUES (:pid, :day, 100000, 500, -200, 100000, 0, FALSE)"
            ),
            {"pid": ids["a1"], "day": NOW.date()},
        )
    snapshot_id = snapshot_from_daily_state(
        engine,
        portfolio_id=a1,
        trading_day=NOW.date(),
        as_of=NOW,
        gross_exposure=Decimal("1234.5"),
    )
    detail = portfolio_detail(engine, portfolio_id=a1, bindings=COMPLIANCE, now=NOW)
    assert detail.nav == Decimal("100300")
    assert detail.gross_exposure == Decimal("1234.5")
    with engine.connect() as conn:
        stored = conn.execute(
            text("SELECT nav FROM core.portfolio_snapshots WHERE snapshot_id = :sid"),
            {"sid": str(snapshot_id)},
        ).scalar()
    assert Decimal(str(stored)) == Decimal("100300")

    missing = uuid4()
    with pytest.raises(LookupError):
        snapshot_from_daily_state(engine, portfolio_id=missing, trading_day=NOW.date(), as_of=NOW)
