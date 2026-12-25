"""Integration tests: forex/equity Yahoo sync, raw layer, no-lookahead, resume, until.

Needs a real PostgreSQL: AAT_TEST_DATABASE_URL=postgresql+psycopg://aat:aat@localhost:5432/aat_test
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from aat_data.gateway import DataGateway
from aat_yahoo.engine import sync_symbol
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, text

from tests.fixtures_yahoo import FakeYahooVenue, ms_series

TEST_DB_URL = os.environ.get("AAT_TEST_DATABASE_URL")

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not TEST_DB_URL, reason="AAT_TEST_DATABASE_URL is not set"),
]

FOREX = ("forex",)
EQUITIES = ("equity", "etf")


@pytest.fixture(scope="module")
def engine() -> Iterator[Engine]:
    assert TEST_DB_URL is not None
    os.environ["AAT_MIGRATION_DATABASE_URL"] = TEST_DB_URL
    command.upgrade(Config("infra/migrations/alembic.ini"), "head")
    from aat_core.db.session import make_engine

    eng = make_engine(TEST_DB_URL)
    with eng.begin() as conn:
        conn.execute(text("DELETE FROM market_data.bars WHERE timeframe IN ('1m', '5m', '15m')"))
        conn.execute(
            text("DELETE FROM market_data.bars WHERE instrument_id::text LIKE :p"),
            {"p": "0194a0b1-0000-7000-8000-0000000001%"},
        )
        conn.execute(
            text("DELETE FROM market_data.bars WHERE instrument_id::text LIKE :p"),
            {"p": "0194a0b1-0000-7000-8000-0000000002%"},
        )
    yield eng
    eng.dispose()


def test_seeded_forex_and_equity_instruments(engine: Engine) -> None:
    gw = DataGateway(engine)
    eur = gw.get_instrument("EUR-USD", "yahoo")
    assert eur is not None and eur.venue_symbol == "EURUSD=X" and eur.asset_class == "forex"
    assert gw.get_instrument("GBP-USD", "yahoo") is not None
    jpy = gw.get_instrument("USD-JPY", "yahoo")
    assert jpy is not None and jpy.quote_ccy == "JPY"
    aapl = gw.get_instrument("AAPL", "yahoo")
    assert aapl is not None and aapl.asset_class == "equity" and aapl.venue_symbol == "AAPL"
    spy = gw.get_instrument("SPY", "yahoo")
    assert spy is not None and spy.asset_class == "etf"


def test_forex_sync_writes_bars_raw_and_run(engine: Engine) -> None:
    tf = "15m"
    opens = ms_series(datetime(2026, 11, 2, 0, 0, tzinfo=UTC), 20, 900)
    venue = FakeYahooVenue(opens, symbol="EURUSD=X", base_price=1.1)
    now = datetime(2026, 11, 20, tzinfo=UTC)

    res = sync_symbol(engine, symbol="EUR-USD", timeframe=tf, allowed_asset_classes=FOREX, get=venue, now=now)
    # one 60-day window, plus a sliver window for the last 15 minutes before the lookback boundary
    assert res.pages == 2
    assert res.received == 20
    assert res.inserted == 20
    assert res.unclosed_dropped == 0
    assert res.exhausted is True  # 15m lookback is 60 days and the next window is empty
    assert res.oldest_ts == datetime(2026, 11, 2, 0, 15, tzinfo=UTC)
    assert len(res.data_version) == 32

    with engine.connect() as conn:
        run = conn.execute(
            text(
                "SELECT status, rows_written, source FROM market_data.ingest_runs WHERE ingest_run_id = :id"
            ),
            {"id": res.ingest_run_id},
        ).one()
        raws = conn.execute(
            text("SELECT url FROM market_data.raw_payloads WHERE ingest_run_id = :id"),
            {"id": res.ingest_run_id},
        ).all()
    assert run.status == "success" and run.rows_written == 20 and run.source == "yahoo"
    assert len(raws) == 2  # one raw payload per window
    assert all("EURUSD=X" in r[0] and "interval=15m" in r[0] for r in raws)


def test_repeat_sync_is_idempotent(engine: Engine) -> None:
    tf = "15m"
    opens = ms_series(datetime(2026, 11, 2, 0, 0, tzinfo=UTC), 20, 900)
    venue = FakeYahooVenue(opens, symbol="EURUSD=X")
    now = datetime(2026, 11, 20, tzinfo=UTC)
    with engine.begin() as conn:
        conn.execute(
            text(
                "DELETE FROM market_data.bars WHERE instrument_id = "
                "'0194a0b1-0000-7000-8000-000000000101' AND timeframe = :tf"
            ),
            {"tf": tf},
        )
    first = sync_symbol(
        engine, symbol="EUR-USD", timeframe=tf, allowed_asset_classes=FOREX, get=venue, now=now, resume=False
    )
    second = sync_symbol(
        engine, symbol="EUR-USD", timeframe=tf, allowed_asset_classes=FOREX, get=venue, now=now, resume=False
    )
    assert first.inserted == 20
    assert second.inserted == 0
    assert second.received == 20


def test_gateway_hides_future_daily_equity_bars(engine: Engine) -> None:
    tf = "1d"
    # three US sessions stamped at 14:30 UTC (like Yahoo)
    opens = [
        int(datetime(2026, 11, 9, 14, 30, tzinfo=UTC).timestamp() * 1000),
        int(datetime(2026, 11, 10, 14, 30, tzinfo=UTC).timestamp() * 1000),
        int(datetime(2026, 11, 11, 14, 30, tzinfo=UTC).timestamp() * 1000),
    ]
    venue = FakeYahooVenue(opens, symbol="AAPL", base_price=200.0)
    now = datetime(2026, 11, 15, tzinfo=UTC)
    res = sync_symbol(engine, symbol="AAPL", timeframe=tf, allowed_asset_classes=EQUITIES, get=venue, now=now)
    assert res.inserted == 3
    # daily bars close at next UTC midnight
    assert res.oldest_ts == datetime(2026, 11, 10, tzinfo=UTC)
    assert res.newest_ts == datetime(2026, 11, 12, tzinfo=UTC)

    gw = DataGateway(engine)
    aapl = gw.get_instrument("AAPL", "yahoo")
    assert aapl is not None
    # Batch history arrives all at once; pretend each bar arrived at its close time.
    with engine.begin() as conn:
        conn.execute(
            text("UPDATE market_data.bars SET received_at = ts WHERE instrument_id = :i AND timeframe = :tf"),
            {"i": aapl.instrument_id, "tf": tf},
        )
    # 23:59:59 on Nov 9 (UTC): the Nov 9 session (closes Nov 10 00:00) is not a fact yet
    assert (
        gw.get_bars(
            instrument_id=aapl.instrument_id,
            timeframe=tf,
            as_of=datetime(2026, 11, 9, 23, 59, 59, tzinfo=UTC),
        )
        == []
    )
    # exactly at midnight after Nov 9: exactly one bar is visible
    visible = gw.get_bars(
        instrument_id=aapl.instrument_id, timeframe=tf, as_of=datetime(2026, 11, 10, tzinfo=UTC)
    )
    assert len(visible) == 1
    assert visible[0].ts == datetime(2026, 11, 10, tzinfo=UTC)
    # 23:59:59 on Nov 11: the Nov 11 session (closes Nov 12 00:00) is not a fact yet
    two_days = gw.get_bars(
        instrument_id=aapl.instrument_id, timeframe=tf, as_of=datetime(2026, 11, 11, 23, 59, 59, tzinfo=UTC)
    )
    assert len(two_days) == 2


def test_sync_resumes_before_oldest_stored_bar(engine: Engine) -> None:
    tf = "15m"
    # bars sit inside the first 29-day window before `now`
    opens = ms_series(datetime(2026, 11, 19, 0, 0, tzinfo=UTC), 40, 900)
    venue = FakeYahooVenue(opens, symbol="GBPUSD=X")
    now = datetime(2026, 11, 20, tzinfo=UTC)
    with engine.begin() as conn:
        conn.execute(
            text(
                "DELETE FROM market_data.bars WHERE instrument_id = "
                "'0194a0b1-0000-7000-8000-000000000102' AND timeframe = :tf"
            ),
            {"tf": tf},
        )
    first = sync_symbol(
        engine, symbol="GBP-USD", timeframe=tf, allowed_asset_classes=FOREX, get=venue, now=now, max_pages=1
    )
    # first window ends at now (2026-11-20) and spans 60 days -> it sees everything we gave it
    assert first.inserted == 40

    # Simulate a partial history: remove the oldest 10 bars, then resume must fetch only older data
    gw = DataGateway(engine)
    gbp = gw.get_instrument("GBP-USD", "yahoo")
    assert gbp is not None
    with engine.begin() as conn:
        conn.execute(
            text(
                "DELETE FROM market_data.bars WHERE instrument_id = :i AND timeframe = :tf AND ts <= :cutoff"
            ),
            {"i": gbp.instrument_id, "tf": tf, "cutoff": first.oldest_ts + timedelta(minutes=135)},
        )
    second = sync_symbol(
        engine, symbol="GBP-USD", timeframe=tf, allowed_asset_classes=FOREX, get=venue, now=now
    )
    assert second.inserted == 10
    assert second.oldest_ts == first.oldest_ts


def test_sync_until_stops_at_requested_day(engine: Engine) -> None:
    tf = "1d"
    opens = [
        int((datetime(2026, 6, 1, tzinfo=UTC) + timedelta(days=i)).timestamp() * 1000) for i in range(90)
    ]
    venue = FakeYahooVenue(opens, symbol="MSFT", base_price=400.0)
    now = datetime(2026, 12, 1, tzinfo=UTC)
    until = datetime(2026, 7, 1, tzinfo=UTC)
    with engine.begin() as conn:
        conn.execute(
            text(
                "DELETE FROM market_data.bars WHERE instrument_id = "
                "'0194a0b1-0000-7000-8000-000000000202' AND timeframe = :tf"
            ),
            {"tf": tf},
        )
    res = sync_symbol(
        engine,
        symbol="MSFT",
        timeframe=tf,
        allowed_asset_classes=EQUITIES,
        until=until,
        get=venue,
        now=now,
    )
    assert res.exhausted is False
    assert res.oldest_ts is not None and res.oldest_ts <= until
    # bars strictly older than `until` were not requested
    assert res.received < 90
