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
    portfolio_currency_exposure,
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


def test_portfolio_currency_exposure_reads_open_fx_positions_point_in_time(
    engine: Engine,
) -> None:
    ids = _seed(engine)
    portfolio_id = UUID(ids["a1"])
    instrument_id = uuid4()
    position_id = uuid4()
    ingest_run_id = uuid4()
    spec_id = uuid4()
    account_id = uuid4()
    strategy_id = uuid4()
    bar_ts = NOW - timedelta(minutes=1)
    received_at = NOW - timedelta(seconds=30)

    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO market_data.instruments "
                "(instrument_id, symbol, asset_class, venue, base_ccy, quote_ccy, contract_size, "
                "tick_size, lot_step, min_notional, tradable, venue_symbol) "
                "VALUES (:iid, 'EUR-USD-EXPOSURE-FIXTURE', 'forex', 'forexer_exposure_fixture', 'EUR', 'USD', 100000, "
                "0.00001, 0.01, 1000, TRUE, 'EURUSD')"
            ),
            {"iid": str(instrument_id)},
        )
        conn.execute(
            text(
                "INSERT INTO market_data.instrument_specs "
                "(spec_id, instrument_id, source, effective_from, effective_to, observed_at, received_at, "
                "tick_size, volume_step, contract_size, verified) "
                "VALUES (:sid, :iid, 'synthetic_fixture', :effective, NULL, :observed, :received, "
                "0.00001, 0.01, 100000, TRUE)"
            ),
            {
                "sid": str(spec_id),
                "iid": str(instrument_id),
                "effective": NOW - timedelta(days=1),
                "observed": NOW - timedelta(minutes=2),
                "received": received_at,
            },
        )
        conn.execute(
            text(
                "INSERT INTO market_data.ingest_runs "
                "(ingest_run_id, dataset, source, started_at, finished_at, rows_written, data_version, status) "
                "VALUES (:rid, 'bars', 'synthetic_fixture', :started, :finished, 1, 'fixture-v1', 'success')"
            ),
            {
                "rid": str(ingest_run_id),
                "started": NOW - timedelta(minutes=2),
                "finished": received_at,
            },
        )
        conn.execute(
            text(
                "INSERT INTO market_data.bars "
                "(instrument_id, timeframe, ts, open, high, low, close, volume, source, ingest_run_id, received_at) "
                "VALUES (:iid, '1h', :ts, 1.09, 1.11, 1.08, 1.10, 100, "
                "'synthetic_fixture', :rid, :received)"
            ),
            {
                "iid": str(instrument_id),
                "ts": bar_ts,
                "rid": str(ingest_run_id),
                "received": received_at,
            },
        )
        conn.execute(
            text(
                "INSERT INTO trading.positions "
                "(position_id, portfolio_id, account_id, instrument_id, strategy_id, strategy_version, "
                "side, quantity, avg_entry_price, stop_price, take_profit_price, trailing_config, "
                "state, opened_at, closed_at, realized_pnl) "
                "VALUES (:pid, :portfolio, :account, :instrument, :strategy, 1, 'long', 1, "
                "1.09, 1.08, NULL, NULL, 'OPEN_PROTECTED', :opened, NULL, 0)"
            ),
            {
                "pid": str(position_id),
                "portfolio": str(portfolio_id),
                "account": str(account_id),
                "instrument": str(instrument_id),
                "strategy": str(strategy_id),
                "opened": NOW - timedelta(days=1),
            },
        )

    exposure = portfolio_currency_exposure(
        engine,
        portfolio_id=portfolio_id,
        bindings=COMPLIANCE,
        as_of=NOW,
        conversion_venue="forexer_exposure_fixture",
    )
    assert exposure["status"] == "complete"
    assert exposure["portfolio_id"] == str(portfolio_id)
    assert exposure["position_count"] == 1
    assert Decimal(exposure["currencies"]["EUR"]["net_amount"]) == Decimal("100000")
    assert Decimal(exposure["currencies"]["EUR"]["converted_net"]) == Decimal("110000")
    assert Decimal(exposure["currencies"]["USD"]["net_amount"]) == Decimal("-110000")
    assert exposure["currencies"]["EUR"]["conversion_provenance"]["venue"] == "forexer_exposure_fixture"

    with pytest.raises(AccessDenied):
        portfolio_currency_exposure(
            engine,
            portfolio_id=portfolio_id,
            bindings=(RoleBinding(role="trader", scope_portfolio=UUID(ids["a2"])),),
            as_of=NOW,
        )
