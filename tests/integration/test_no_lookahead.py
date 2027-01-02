"""No-look-ahead test through the real DataGateway and strategy backtest (docs/08 §1)."""

from __future__ import annotations

import json
import math
import os
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from aat_data.canonical import Bar
from aat_data.gateway import DataGateway
from aat_data.ingest import RawCapture, ingest_bars
from aat_strategy_lab.data import load_dataset
from aat_strategy_lab.engine import result_fingerprint, run_backtest
from aat_strategy_lab.generator import generate_strategy_code, spec_from_family, validate_params
from aat_strategy_lab.market_context_factory import build_market_context_from_gateway
from sqlalchemy import Engine, text

TEST_DB_URL = os.environ.get("AAT_TEST_DATABASE_URL")

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not TEST_DB_URL, reason="AAT_TEST_DATABASE_URL is not set"),
]

TF = "1d"
AS_OF = datetime(2030, 10, 1, tzinfo=UTC)


def _bars(start: datetime, count: int) -> list[Bar]:
    price = 200.0
    out: list[Bar] = []
    for i in range(count):
        price *= 1.0 + 0.002 + 0.005 * math.sin(i / 7.0)
        out.append(
            Bar(
                ts=start + timedelta(days=i + 1),
                open=Decimal(str(round(price * 0.999, 4))),
                high=Decimal(str(round(price * 1.011, 4))),
                low=Decimal(str(round(price * 0.989, 4))),
                close=Decimal(str(round(price, 4))),
                volume=Decimal("1000"),
            )
        )
    return out


@pytest.fixture(scope="module")
def engine() -> Iterator[Engine]:
    assert TEST_DB_URL is not None
    from alembic import command
    from alembic.config import Config

    os.environ["AAT_MIGRATION_DATABASE_URL"] = TEST_DB_URL
    command.upgrade(Config("infra/migrations/alembic.ini"), "head")
    from aat_core.db.session import make_engine

    eng = make_engine(TEST_DB_URL)
    yield eng
    eng.dispose()


def test_future_bars_are_invisible_and_do_not_change_backtest(engine: Engine) -> None:
    gateway = DataGateway(engine)
    inst = gateway.get_instrument("BTC-USD", "bybit")
    assert inst is not None
    start = datetime(2030, 1, 1, tzinfo=UTC)
    with engine.begin() as conn:
        conn.execute(
            text(
                "DELETE FROM market_data.bars WHERE instrument_id = :i AND timeframe = :tf "
                "AND ts BETWEEN :a AND :b"
            ),
            {"i": inst.instrument_id, "tf": TF, "a": start, "b": datetime(2032, 1, 1, tzinfo=UTC)},
        )
    visible = _bars(start, 220)
    # Keep only bars closed before AS_OF (AS_OF is start + 300 days, so all 220 are visible).
    ingest_bars(
        engine,
        source="test",
        venue=inst.venue,
        instrument_id=inst.instrument_id,
        timeframe=TF,
        bars=visible,
        raw_captures=[RawCapture(url="test://no-lookahead", body="visible", fetched_at=visible[-1].ts)],
        now=visible[-1].ts + timedelta(seconds=1),
    )
    ds_before = load_dataset(engine, symbols=["BTC-USD"], timeframe=TF, as_of=AS_OF)

    spec = spec_from_family("no_lookahead", "breakout", "crypto")
    source = generate_strategy_code(spec)
    params = validate_params(
        spec.template, {"lookback": 12, "ema_exit": 12, "risk_per_trade": 0.01, "max_bars": 15}
    )
    params["strategy_family"] = spec.family
    market_config = json.loads(Path("configs/research/bybit_crypto_spot_1h.json").read_text(encoding="utf-8"))
    market_config["instrument_venues"] = {"BTC-USD": "bybit"}
    market_config["cost_models"] = [
        item for item in market_config["cost_models"] if item["symbol"] == "BTC-USD"
    ]
    market_context = build_market_context_from_gateway(
        gateway,
        symbols=("BTC-USD",),
        timeframe=TF,
        as_of=AS_OF,
        config=market_config,
    )
    before = run_backtest(
        ds_before.bars_by_symbol,
        source,
        params,
        market_context.cost_for("BTC-USD"),
        market_context=market_context,
        data_version=ds_before.data_version,
    )

    # Ingest poisoned future bars after AS_OF; they must stay invisible at AS_OF.
    future = _bars(AS_OF, 60)
    ingest_bars(
        engine,
        source="test",
        venue=inst.venue,
        instrument_id=inst.instrument_id,
        timeframe=TF,
        bars=future,
        raw_captures=[RawCapture(url="test://future", body="future", fetched_at=future[-1].ts)],
        now=future[-1].ts + timedelta(seconds=1),
    )
    ds_after = load_dataset(engine, symbols=["BTC-USD"], timeframe=TF, as_of=AS_OF)
    assert ds_after.data_version == ds_before.data_version
    after = run_backtest(
        ds_after.bars_by_symbol,
        source,
        params,
        market_context.cost_for("BTC-USD"),
        market_context=market_context,
        data_version=ds_after.data_version,
    )
    assert result_fingerprint(after) == result_fingerprint(before)
