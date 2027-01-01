"""Integration tests: crypto ingest pipeline, raw layer, no-lookahead, feature store.

Needs a real PostgreSQL: AAT_TEST_DATABASE_URL=postgresql+psycopg://aat:aat@localhost:5432/aat_test
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import uuid4

import pytest
from aat_crypto.backfill import backfill_symbol
from aat_crypto.derivatives_ingest import ingest_derivatives_for_instrument
from aat_crypto.ingest import ingest_symbol
from aat_data.features import compute_technical_features, get_features, write_features
from aat_data.gateway import DataGateway
from aat_data.ingest import (
    DerivativeObservationCapture,
    OrderBookCapture,
    RawCapture,
    ingest_derivative_observations,
)
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, text

from tests.fixtures_bybit import FakeBybitVenue, make_bybit_payload

TEST_DB_URL = os.environ.get("AAT_TEST_DATABASE_URL")

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not TEST_DB_URL, reason="AAT_TEST_DATABASE_URL is not set"),
]

TF = "15m"
STEP_MS = 15 * 60 * 1000
N_BARS = 30
BASE_OPEN_MS = int(datetime(2026, 11, 1, 0, 0, 0, tzinfo=UTC).timestamp() * 1000)
# candles close at 00:15 .. 07:30 on 2026-11-01
LAST_CLOSE = datetime(2026, 11, 1, 7, 30, tzinfo=UTC)
NOW = LAST_CLOSE + timedelta(minutes=1)


@pytest.fixture(scope="module")
def engine() -> Iterator[Engine]:
    assert TEST_DB_URL is not None
    os.environ["AAT_MIGRATION_DATABASE_URL"] = TEST_DB_URL
    command.upgrade(Config("infra/migrations/alembic.ini"), "head")
    from aat_core.db.session import make_engine

    eng = make_engine(TEST_DB_URL)
    with eng.begin() as conn:
        conn.execute(text("DELETE FROM market_data.bars WHERE timeframe = :tf"), {"tf": TF})
        conn.execute(
            text(
                "DELETE FROM market_data.derivatives_observations WHERE instrument_id = "
                "'0194a0b1-0000-7000-8000-000000000001'"
            )
        )
        conn.execute(
            text(
                "DELETE FROM market_data.order_book_snapshots WHERE instrument_id = "
                "'0194a0b1-0000-7000-8000-000000000001'"
            )
        )
        conn.execute(
            text(
                "DELETE FROM feature_store.feature_values WHERE instrument_id = "
                "'0194a0b1-0000-7000-8000-000000000001'"
            )
        )
    yield eng
    eng.dispose()


def fake_get(payload: dict[str, Any]) -> Any:
    body = json.dumps(payload)

    def _get(url: str, params: dict[str, Any]) -> tuple[int, str]:
        return 200, body

    return _get


def test_seeded_crypto_instruments(engine: Engine) -> None:
    gw = DataGateway(engine)
    btc = gw.get_instrument("BTC-USD", "bybit")
    eth = gw.get_instrument("ETH-USD", "bybit")
    assert btc is not None and btc.venue_symbol == "BTCUSDT"
    assert eth is not None and eth.venue_symbol == "ETHUSDT"
    assert btc.asset_class == "crypto"


def test_ingest_writes_raw_bars_and_run(engine: Engine) -> None:
    payload = make_bybit_payload(N_BARS + 1, start_open_ms=BASE_OPEN_MS, step_ms=STEP_MS)
    reports = ingest_symbol(engine, symbol="BTC-USD", timeframes=[TF], get=fake_get(payload), now=NOW)
    assert len(reports) == 1
    rep = reports[0]
    assert rep.unclosed_dropped == 1  # the candle still open at NOW
    assert rep.result.received == N_BARS
    assert rep.result.inserted == N_BARS
    assert rep.result.duplicates == 0
    assert len(rep.result.data_version) == 32

    with engine.connect() as conn:
        run = conn.execute(
            text(
                "SELECT status, rows_written, source FROM market_data.ingest_runs WHERE ingest_run_id = :id"
            ),
            {"id": rep.result.ingest_run_id},
        ).one()
        raw = conn.execute(
            text("SELECT url, length(body) FROM market_data.raw_payloads WHERE ingest_run_id = :id"),
            {"id": rep.result.ingest_run_id},
        ).one()
        bar = conn.execute(
            text("SELECT ts, close FROM market_data.bars WHERE timeframe = :tf ORDER BY ts LIMIT 1"),
            {"tf": TF},
        ).one()
    assert run.status == "success"
    assert run.rows_written == N_BARS
    assert run.source == "bybit"
    assert "category=spot" in raw.url and raw[1] > 100
    # first bar opened 00:00 and closed 00:15 -> stored close time
    assert bar.ts == datetime(2026, 11, 1, 0, 15, tzinfo=UTC)
    assert bar.close == Decimal("50010.0")


def test_reingest_is_idempotent_and_version_stable(engine: Engine) -> None:
    payload = make_bybit_payload(N_BARS + 1, start_open_ms=BASE_OPEN_MS, step_ms=STEP_MS)
    first = ingest_symbol(engine, symbol="BTC-USD", timeframes=[TF], get=fake_get(payload), now=NOW)[0]
    second = ingest_symbol(engine, symbol="BTC-USD", timeframes=[TF], get=fake_get(payload), now=NOW)[0]
    assert second.result.inserted == 0
    assert second.result.duplicates == N_BARS
    assert second.result.data_version == first.result.data_version
    with engine.connect() as conn:
        count = conn.execute(
            text("SELECT count(*) FROM market_data.bars WHERE timeframe = :tf"), {"tf": TF}
        ).scalar_one()
    assert count == N_BARS


def test_gateway_hides_future_and_unreceived_bars(engine: Engine) -> None:
    gw = DataGateway(engine)
    instrument = gw.get_instrument("BTC-USD", "bybit")
    assert instrument is not None
    future = LAST_CLOSE + timedelta(days=1)

    all_bars = gw.get_bars(instrument_id=instrument.instrument_id, timeframe=TF, as_of=future)
    assert len(all_bars) == N_BARS

    # as_of one second before the ingest time: nothing was known yet
    before_ingest = gw.get_bars(
        instrument_id=instrument.instrument_id, timeframe=TF, as_of=NOW - timedelta(seconds=1)
    )
    assert before_ingest == []

    # Simulate realtime arrival: each bar became known at its close time.
    # (Batch history always has received_at > ts, so the ts filter is tested separately.)
    with engine.begin() as conn:
        conn.execute(text("UPDATE market_data.bars SET received_at = ts WHERE timeframe = :tf"), {"tf": TF})

    # as_of between bar 10 close and bar 11 close: exactly the first 10 bars are visible
    cutoff = all_bars[9].ts
    visible = gw.get_bars(
        instrument_id=instrument.instrument_id, timeframe=TF, as_of=cutoff + timedelta(minutes=1)
    )
    assert len(visible) == 10
    assert max(b.ts for b in visible) == cutoff

    # one second before bar 10 closes: that bar is not a fact yet
    earlier = gw.get_bars(
        instrument_id=instrument.instrument_id, timeframe=TF, as_of=cutoff - timedelta(seconds=1)
    )
    assert len(earlier) == 9


def test_feature_store_write_read_and_as_of(engine: Engine) -> None:
    gw = DataGateway(engine)
    instrument = gw.get_instrument("BTC-USD", "bybit")
    assert instrument is not None
    future = LAST_CLOSE + timedelta(days=1)
    bars = gw.get_bars(instrument_id=instrument.instrument_id, timeframe=TF, as_of=future)
    rows = compute_technical_features(bars)
    assert len(rows) > 0

    stored_as_of = LAST_CLOSE + timedelta(minutes=2)
    written = write_features(
        engine, instrument_id=instrument.instrument_id, timeframe=TF, rows=rows, as_of=stored_as_of
    )
    assert written == len(rows)
    # second write does nothing (insert-only)
    assert (
        write_features(
            engine, instrument_id=instrument.instrument_id, timeframe=TF, rows=rows, as_of=stored_as_of
        )
        == 0
    )
    # a different timeframe keeps its own rows (no key collision)
    assert write_features(
        engine, instrument_id=instrument.instrument_id, timeframe="1h", rows=rows, as_of=stored_as_of
    ) == len(rows)

    # before features were stored, nothing is visible
    assert (
        get_features(
            engine,
            instrument_id=instrument.instrument_id,
            timeframe=TF,
            as_of=stored_as_of - timedelta(seconds=1),
        )
        == []
    )

    visible = get_features(engine, instrument_id=instrument.instrument_id, timeframe=TF, as_of=future)
    assert len(visible) == len(rows)
    assert set(visible[-1]["values"]) == {"return_1", "sma_20", "ema_20", "atr_14", "vol_20"}


def test_paginated_ingest_stores_all_pages_and_raw_responses(engine: Engine) -> None:
    opens = [BASE_OPEN_MS - 2 * 86_400_000 + i * STEP_MS for i in range(25)]
    venue = FakeBybitVenue(opens)
    now = datetime(2026, 11, 5, tzinfo=UTC)

    reports = ingest_symbol(engine, symbol="ETH-USD", timeframes=[TF], pages=5, limit=10, get=venue, now=now)
    rep = reports[0]
    assert rep.pages_fetched == 3  # 10 + 10 + 5 (short page ends the walk)
    assert rep.history_exhausted is True
    assert rep.result.received == 25
    assert rep.result.inserted == 25
    assert len(venue.calls) == 3
    assert "end" not in venue.calls[0]
    assert venue.calls[1]["end"] == str(opens[15] - 1)

    with engine.connect() as conn:
        raw_count = conn.execute(
            text("SELECT count(*) FROM market_data.raw_payloads WHERE ingest_run_id = :id"),
            {"id": rep.result.ingest_run_id},
        ).scalar_one()
        bar_count = conn.execute(
            text(
                "SELECT count(*) FROM market_data.bars b JOIN market_data.instruments i USING (instrument_id) "
                "WHERE i.symbol = 'ETH-USD' AND b.timeframe = :tf"
            ),
            {"tf": TF},
        ).scalar_one()
    assert raw_count == 3
    assert bar_count == 25

    # newest 10 bars are already stored; re-ingesting the first page inserts nothing new
    recent_only = ingest_symbol(
        engine, symbol="ETH-USD", timeframes=[TF], pages=1, limit=10, get=venue, now=now
    )[0]
    assert recent_only.result.inserted == 0
    assert recent_only.result.duplicates == 10
    assert recent_only.history_exhausted is False


def test_backfill_streams_pages_into_one_run(engine: Engine) -> None:
    tf = "5m"
    step_ms = 300_000
    opens = [BASE_OPEN_MS + i * step_ms for i in range(55)]
    venue = FakeBybitVenue(opens)
    now = datetime(2026, 11, 2, tzinfo=UTC)
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM market_data.bars WHERE timeframe = :tf"), {"tf": tf})

    res = backfill_symbol(engine, symbol="ETH-USD", timeframe=tf, limit=10, throttle_s=0, get=venue, now=now)
    assert res.pages == 6  # 10 + 10 + 10 + 10 + 10 + 5
    assert res.received == 55
    assert res.inserted == 55
    assert res.exhausted is True
    # candles close one step after open: first close 00:05, last close 04:35
    assert res.oldest_ts == datetime(2026, 11, 1, 0, 5, tzinfo=UTC)
    assert res.newest_ts == datetime(2026, 11, 1, 4, 35, tzinfo=UTC)
    assert len(res.data_version) == 32

    with engine.connect() as conn:
        run = conn.execute(
            text(
                "SELECT status, rows_written, data_version FROM market_data.ingest_runs WHERE ingest_run_id = :id"
            ),
            {"id": res.ingest_run_id},
        ).one()
        raw_count = conn.execute(
            text("SELECT count(*) FROM market_data.raw_payloads WHERE ingest_run_id = :id"),
            {"id": res.ingest_run_id},
        ).scalar_one()
        bar_count = conn.execute(
            text(
                "SELECT count(*) FROM market_data.bars b JOIN market_data.instruments i USING (instrument_id) "
                "WHERE i.symbol = 'ETH-USD' AND b.timeframe = :tf"
            ),
            {"tf": tf},
        ).scalar_one()
    assert run.status == "success"
    assert run.rows_written == 55
    assert run.data_version == res.data_version
    assert raw_count == 6
    assert bar_count == 55

    # re-running the same backfill stores no new bars
    again = backfill_symbol(
        engine, symbol="ETH-USD", timeframe=tf, limit=10, throttle_s=0, get=venue, now=now
    )
    assert again.inserted == 0
    assert again.received == 55


def test_backfill_until_stops_at_requested_day(engine: Engine) -> None:
    tf = "5m"
    step_ms = 300_000
    opens = [BASE_OPEN_MS + i * step_ms for i in range(55)]
    venue = FakeBybitVenue(opens)
    now = datetime(2026, 11, 2, tzinfo=UTC)
    until = datetime(2026, 11, 1, 1, 40, tzinfo=UTC)  # 20 * 5m

    res = backfill_symbol(
        engine, symbol="BTC-USD", timeframe=tf, until=until, limit=10, throttle_s=0, get=venue, now=now
    )
    assert res.pages == 4  # page 4 brings the first candle at or before `until`
    assert res.received == 40
    assert res.exhausted is False
    assert res.oldest_ts is not None and res.oldest_ts <= until


def test_backfill_retries_transient_venue_errors(engine: Engine) -> None:
    tf = "5m"
    opens = [BASE_OPEN_MS + i * 300_000 for i in range(12)]
    venue = FakeBybitVenue(opens)
    calls = {"n": 0}

    def flaky_get(url: str, params: dict[str, Any]) -> tuple[int, str]:
        calls["n"] += 1
        if calls["n"] <= 2:
            return 200, json.dumps({"retCode": 10016, "retMsg": "internal error", "result": {}})
        return venue(url, params)

    slept: list[float] = []
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM market_data.bars WHERE timeframe = :tf"), {"tf": tf})
    res = backfill_symbol(
        engine,
        symbol="BTC-USD",
        timeframe=tf,
        limit=5,
        throttle_s=0,
        get=flaky_get,
        now=datetime(2026, 11, 2, tzinfo=UTC),
        sleep=slept.append,
    )
    assert calls["n"] >= 4  # two failures, then pages 5 + 5 + 2
    assert res.received == 12
    assert res.inserted == 12
    assert res.exhausted is True
    assert slept[:2] == [2.0, 4.0]


def test_derivatives_ingest_is_idempotent_and_point_in_time(engine: Engine) -> None:
    gateway = DataGateway(engine)
    instrument = gateway.get_instrument("BTC-USD", "bybit")
    assert instrument is not None
    observed_at = datetime(2026, 11, 2, 0, 0, tzinfo=UTC)
    received_at = observed_at + timedelta(minutes=1)
    observation = DerivativeObservationCapture(
        kind="open_interest",
        observed_at=observed_at,
        value=Decimal("123.5"),
        unit="BTC",
        metadata={"category": "linear", "symbol": "BTCUSDT"},
    )
    order_book = OrderBookCapture(
        observed_at=observed_at,
        bids=[(Decimal("100"), Decimal("2"))],
        asks=[(Decimal("101"), Decimal("1"))],
        bid_depth_quote=Decimal("200"),
        ask_depth_quote=Decimal("101"),
        imbalance=Decimal("99") / Decimal("301"),
        spread_bps=Decimal("10000") / Decimal("100.5"),
        update_id=9001,
        cross_sequence=10001,
        metadata={"depth_levels": 1},
    )
    raw = RawCapture(
        url="https://api.bybit.com/v5/market/open-interest?fixture=1",
        body='{"fixture": "synthetic"}',
        fetched_at=received_at,
    )
    first = ingest_derivative_observations(
        engine,
        source="bybit",
        venue="bybit",
        instrument_id=instrument.instrument_id,
        observations=[observation],
        order_books=[order_book],
        raw_captures=[raw],
        now=received_at,
    )
    assert first.received == 2
    assert first.inserted == 2
    assert first.duplicates == 0

    before_receipt = gateway.get_derivative_observations(
        instrument_id=instrument.instrument_id,
        venue="bybit",
        as_of=received_at - timedelta(seconds=1),
        kind="open_interest",
    )
    assert before_receipt == []
    after_receipt = gateway.get_derivative_observations(
        instrument_id=instrument.instrument_id,
        venue="bybit",
        as_of=received_at,
        kind="open_interest",
    )
    assert len(after_receipt) == 1
    assert after_receipt[0].value == Decimal("123.5")
    assert after_receipt[0].unit == "BTC"

    snapshot = gateway.get_order_book_snapshot(
        instrument_id=instrument.instrument_id,
        venue="bybit",
        as_of=received_at,
        max_age_seconds=60,
    )
    assert snapshot is not None
    assert snapshot.update_id == 9001
    assert snapshot.imbalance == Decimal("0.3289036545")
    assert snapshot.bids == [["100", "2"]]

    second = ingest_derivative_observations(
        engine,
        source="bybit",
        venue="bybit",
        instrument_id=instrument.instrument_id,
        observations=[observation],
        order_books=[order_book],
        raw_captures=[raw],
        now=received_at,
    )
    assert second.inserted == 0
    assert second.duplicates == 2
    assert (
        gateway.get_order_book_snapshot(
            instrument_id=instrument.instrument_id,
            venue="bybit",
            as_of=received_at,
            max_age_seconds=30,
        )
        is None
    )


def test_derivatives_orchestrator_uses_explicit_contract_mapping_and_fake_transport(
    engine: Engine,
) -> None:
    instrument_id = str(uuid4())
    instrument_symbol = f"BTC-USD-PERP-{uuid4().hex[:8].upper()}"
    venue_symbol = "BTCUSDT"
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO market_data.instruments "
                "(instrument_id, symbol, asset_class, venue, base_ccy, quote_ccy, "
                "contract_size, tick_size, lot_step, min_notional, tradable, venue_symbol) "
                "VALUES (:id, :symbol, 'crypto', 'bybit_linear', 'BTC', 'USDT', "
                "1, 0.1, 0.001, 5, TRUE, :venue_symbol)"
            ),
            {"id": instrument_id, "symbol": instrument_symbol, "venue_symbol": venue_symbol},
        )

    observed_at = datetime(2026, 11, 1, 7, 30, tzinfo=UTC)
    received_at = observed_at + timedelta(minutes=1)
    timestamp_ms = int(observed_at.timestamp() * 1000)
    responses = {
        "/v5/market/open-interest": {
            "retCode": 0,
            "retMsg": "OK",
            "result": {
                "symbol": venue_symbol,
                "category": "linear",
                "list": [{"openInterest": "100.25", "timestamp": str(timestamp_ms)}],
            },
        },
        "/v5/market/account-ratio": {
            "retCode": 0,
            "retMsg": "OK",
            "result": {
                "symbol": venue_symbol,
                "period": "1h",
                "list": [
                    {
                        "symbol": venue_symbol,
                        "buyRatio": "0.55",
                        "sellRatio": "0.45",
                        "timestamp": str(timestamp_ms),
                    }
                ],
            },
        },
        "/v5/market/funding/history": {
            "retCode": 0,
            "retMsg": "OK",
            "result": {
                "symbol": venue_symbol,
                "category": "linear",
                "list": [
                    {
                        "symbol": venue_symbol,
                        "fundingRate": "0.0001",
                        "fundingRateTimestamp": str(timestamp_ms),
                    }
                ],
            },
        },
        "/v5/market/recent-trade": {
            "retCode": 0,
            "retMsg": "OK",
            "result": {
                "category": "linear",
                "list": [
                    {
                        "execId": "trade-1",
                        "symbol": venue_symbol,
                        "price": "100",
                        "size": "0.2",
                        "side": "Buy",
                        "time": str(timestamp_ms),
                    },
                    {
                        "execId": "trade-2",
                        "symbol": venue_symbol,
                        "price": "101",
                        "size": "0.1",
                        "side": "Sell",
                        "time": str(timestamp_ms + 1000),
                    },
                ],
            },
        },
        "/v5/market/orderbook": {
            "retCode": 0,
            "retMsg": "OK",
            "result": {
                "s": venue_symbol,
                "b": [["100", "2"]],
                "a": [["101", "1"]],
                "ts": str(timestamp_ms),
                "u": 9001,
                "seq": 10001,
            },
        },
    }

    def get(url: str, params: dict[str, Any]) -> tuple[int, str]:
        for endpoint, payload in responses.items():
            if endpoint in url:
                return 200, json.dumps(payload)
        raise AssertionError(f"unexpected Bybit endpoint: {url}")

    liquidation_message = {
        "topic": "allLiquidation.BTCUSDT",
        "ts": timestamp_ms,
        "data": {
            "T": timestamp_ms,
            "s": venue_symbol,
            "S": "Sell",
            "v": "0.25",
            "p": "99.5",
        },
    }
    report = ingest_derivatives_for_instrument(
        engine,
        instrument_symbol=instrument_symbol,
        venue="bybit_linear",
        category="linear",
        open_interest_unit="BTC",
        liquidation_quantity_unit="BTC",
        taker_flow_quantity_unit="BTC",
        get=get,
        now=received_at,
        liquidation_messages=[liquidation_message],
    )
    assert report.venue_symbol == venue_symbol
    assert report.open_interest_rows == 1
    assert report.long_short_rows == 1
    assert report.funding_rows == 1
    assert report.taker_flow_rows == 1
    assert report.taker_trade_count == 2
    assert report.liquidation_rows == 1
    assert report.order_book_levels == 1
    assert report.result.received == 6
    assert report.result.inserted == 6

    gateway = DataGateway(engine)
    visible = gateway.get_derivative_observations(
        instrument_id=instrument_id,
        venue="bybit_linear",
        as_of=received_at,
    )
    assert {row.kind for row in visible} == {
        "open_interest",
        "long_short_ratio",
        "funding_rate",
        "taker_flow_imbalance",
        "liquidation",
    }
    assert (
        gateway.get_derivative_observations(
            instrument_id=instrument_id,
            venue="bybit_linear",
            as_of=received_at - timedelta(seconds=1),
        )
        == []
    )
    with pytest.raises(ValueError, match="bybit_linear"):
        ingest_derivatives_for_instrument(
            engine,
            instrument_symbol="BTC-USD",
            venue="bybit",
            category="linear",
            open_interest_unit="BTC",
            liquidation_quantity_unit="BTC",
            taker_flow_quantity_unit="BTC",
            get=get,
            now=received_at,
        )
