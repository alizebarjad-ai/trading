"""Integration tests: FRED/SEC sync into market_data.releases, agents and graph wiring.

Needs a real PostgreSQL: AAT_TEST_DATABASE_URL=postgresql+psycopg://aat:aat@localhost:5432/aat_test
No network: fake HTTP getters feed the real sync code.
"""

from __future__ import annotations

import math
import os
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from aat_core.config.constants import AgentName, AgentStatus
from aat_core.contracts.agent import FundamentalPayload, MacroPayload
from aat_data.canonical import Bar
from aat_data.gateway import DataGateway
from aat_data.ingest import (
    EconomicReleaseCapture,
    RawCapture,
    ingest_bars,
    ingest_economic_release_results,
)
from aat_fred.sync import sync_series
from aat_intel.agents.base import AgentContext
from aat_intel.agents.fundamental import FundamentalAgent
from aat_intel.agents.macro import MacroAgent
from aat_intel.graph.checkpoint import postgres_checkpointer
from aat_intel.service import analyze, resolve_instrument
from aat_sec.sync import sync_company
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, text

from tests.fixtures_releases import fred_get, sec_get, seed_releases

TEST_DB_URL = os.environ.get("AAT_TEST_DATABASE_URL")

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not TEST_DB_URL, reason="AAT_TEST_DATABASE_URL is not set"),
]

AS_OF = datetime(2026, 11, 10, 12, 30, 0, tzinfo=UTC)
TF = "15m"
N_BARS = 300


@pytest.fixture(scope="module")
def engine() -> Iterator[Engine]:
    assert TEST_DB_URL is not None
    os.environ["AAT_MIGRATION_DATABASE_URL"] = TEST_DB_URL
    command.upgrade(Config("infra/migrations/alembic.ini"), "head")
    from aat_core.db.session import make_engine

    eng = make_engine(TEST_DB_URL)
    with postgres_checkpointer(TEST_DB_URL):
        pass
    _clean(eng)
    yield eng
    _clean(eng)
    eng.dispose()


def _clean(eng: Engine) -> None:
    with eng.begin() as conn:
        conn.execute(
            text(
                "DELETE FROM market_data.releases WHERE kind IN ('fred_series','sec_fundamentals','macro_release_result')"
            )
        )
        conn.execute(text("DELETE FROM market_data.raw_payloads WHERE source IN ('sec','economic_fixture')"))
        conn.execute(
            text("DELETE FROM market_data.bars WHERE timeframe = :tf AND ts BETWEEN :a AND :b"),
            {"tf": TF, "a": AS_OF - timedelta(days=10), "b": AS_OF + timedelta(days=1)},
        )
        conn.execute(
            text(
                "DELETE FROM intel.agent_runs WHERE graph_run_id IN "
                "(SELECT graph_run_id FROM intel.graph_runs WHERE timeframe = :tf)"
            ),
            {"tf": TF},
        )
        conn.execute(text("DELETE FROM intel.graph_runs WHERE timeframe = :tf"), {"tf": TF})


def _aapl(engine: Engine) -> str:
    ref = resolve_instrument(engine, "AAPL")
    assert ref is not None
    return ref.instrument_id


def test_fred_sync_is_idempotent_and_respects_publication_time(engine: Engine) -> None:
    # Keep this test independent of releases left by other integration tests.
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM market_data.releases WHERE kind = 'fred_series' AND source = 'fred'"))
    first = sync_series(engine, "FEDFUNDS", get=fred_get, now=AS_OF, api_key="fixture-key")
    assert first.observations == 23
    assert first.inserted == 23
    assert first.duplicates == 0
    second = sync_series(engine, "FEDFUNDS", get=fred_get, now=AS_OF, api_key="fixture-key")
    assert second.inserted == 0
    assert second.duplicates == 23

    gw = DataGateway(engine)
    visible = gw.get_releases(kind="fred_series", as_of=AS_OF, instrument_id=None)
    assert len(visible) == 23
    assert all(r.instrument_id is None and r.source == "fred" for r in visible)
    assert all(r.published_at <= AS_OF for r in visible)
    # Test fixture supplies explicit ALFRED vintage dates; estimated fallback rows are not PIT-visible.
    from datetime import date

    oldest = visible[0]
    vintage_day = date.fromisoformat(str(oldest.payload["vintage_date"]))
    assert oldest.payload["publication_source"] == "alfred"
    assert oldest.payload["usable_for_point_in_time"] is True
    assert oldest.published_at.date() == vintage_day + timedelta(days=1)
    # Simulate real-time arrival (received_at = published_at) and check the
    # publication-time filter: the newest observation is not visible 1 minute early.
    with engine.begin() as conn:
        conn.execute(
            text("UPDATE market_data.releases SET received_at = published_at WHERE kind = 'fred_series'")
        )
    early = gw.get_releases(
        kind="fred_series", as_of=visible[-1].published_at - timedelta(minutes=1), instrument_id=None
    )
    assert len(early) == len(visible) - 1
    assert all(r.published_at <= visible[-1].published_at - timedelta(minutes=1) for r in early)


def test_sec_sync_is_idempotent_and_scoped_to_instrument(engine: Engine) -> None:
    aapl_id = _aapl(engine)
    first = sync_company(engine, "AAPL", get=sec_get, now=AS_OF)
    assert first.inserted == 1
    assert first.metrics >= 7
    second = sync_company(engine, "AAPL", get=sec_get, now=AS_OF)
    assert second.inserted == 0

    gw = DataGateway(engine)
    visible = gw.get_releases(kind="sec_fundamentals", as_of=AS_OF, instrument_id=aapl_id)
    assert len(visible) == 1
    assert visible[0].published_at <= AS_OF
    assert "revenue" in visible[0].payload["metrics"]
    # other instruments have no SEC release
    btc = resolve_instrument(engine, "BTC-USD")
    assert btc is not None
    assert gw.get_releases(kind="sec_fundamentals", as_of=AS_OF, instrument_id=btc.instrument_id) == []


def test_agents_read_real_releases_from_database(engine: Engine) -> None:
    seed_releases(engine, now=AS_OF)
    aapl_id = _aapl(engine)
    gw = DataGateway(engine)
    ctx = AgentContext(
        graph_run_id=uuid4(),
        instrument_id=UUID(aapl_id),
        timeframe=TF,
        as_of=AS_OF,
        stale_bars=0,
        gateway=gw,
        asset_class="equity",
    )
    macro = MacroAgent()(ctx)
    assert macro.status is AgentStatus.OK
    macro_payload = MacroPayload.model_validate(macro.payload)
    assert macro_payload.regime_bias in {"risk_on", "risk_off", "neutral"}
    assert "fed" in macro_payload.policy_stance
    assert macro_payload.key_rates["fed_funds"] == 3.93
    assert macro.input_refs.release_ids and macro.evidence[0].kind == "macro_release"

    fund = FundamentalAgent()(ctx)
    assert fund.status is AgentStatus.OK
    fund_payload = FundamentalPayload.model_validate(fund.payload)
    assert fund_payload.valuation.fair_value is not None
    assert fund_payload.growth["revenue_yoy"] is not None
    assert fund_payload.sector_rank is None
    assert fund.input_refs.release_ids and fund.evidence[0].kind == "filing"

    # Before the SEC filing became public the fundamental agent degrades.
    early = AgentContext(
        graph_run_id=ctx.graph_run_id,
        instrument_id=ctx.instrument_id,
        timeframe=TF,
        as_of=datetime(2026, 10, 1, tzinfo=UTC),
        stale_bars=0,
        gateway=gw,
        asset_class="equity",
    )
    assert FundamentalAgent()(early).status is AgentStatus.DEGRADED
    # Non-equity assets never run fundamental analysis.
    crypto_ctx = AgentContext(
        graph_run_id=ctx.graph_run_id,
        instrument_id=ctx.instrument_id,
        timeframe=TF,
        as_of=AS_OF,
        stale_bars=0,
        gateway=gw,
        asset_class="crypto",
    )
    assert FundamentalAgent()(crypto_ctx).status is AgentStatus.DEGRADED


def _bars() -> list[Bar]:
    first_open = AS_OF - timedelta(minutes=15 * N_BARS)
    out: list[Bar] = []
    for i in range(N_BARS):
        ts = first_open + timedelta(minutes=15 * (i + 1))
        price = 200.0 + i * 0.05 + 0.1 * math.sin(i)
        out.append(
            Bar(
                ts=ts,
                open=Decimal(str(round(price - 0.02, 6))),
                high=Decimal(str(round(price + 0.2, 6))),
                low=Decimal(str(round(price - 0.2, 6))),
                close=Decimal(str(round(price, 6))),
                volume=Decimal("1000"),
            )
        )
    return out


def test_graph_wires_macro_and_fundamental_for_equities(engine: Engine) -> None:
    aapl_id = _aapl(engine)
    seed_releases(engine, now=AS_OF)
    bars = _bars()
    ingest_bars(
        engine,
        source="test",
        venue="yahoo",
        instrument_id=aapl_id,
        timeframe=TF,
        bars=bars,
        raw_captures=[RawCapture(url="test://synthetic", body="AAPL", fetched_at=bars[0].ts)],
        now=bars[-1].ts + timedelta(seconds=1),
    )
    with engine.begin() as conn:
        conn.execute(
            text("UPDATE market_data.bars SET received_at = ts WHERE instrument_id = :i AND timeframe = :tf"),
            {"i": aapl_id, "tf": TF},
        )

    report = analyze(engine, instrument_id=aapl_id, symbol="AAPL", timeframe=TF, as_of=AS_OF)
    assert report.messages[AgentName.MACRO.value].status is AgentStatus.OK
    assert report.messages[AgentName.FUNDAMENTAL.value].status is AgentStatus.OK
    assert report.chief_message is not None
    assert report.chief_message.payload["macro"]["regime_bias"] in {"risk_on", "risk_off", "neutral"}
    assert report.chief_message.payload["fundamental"]["valuation"]["fair_value"] is not None
    with engine.connect() as conn:
        rows = conn.execute(
            text("SELECT agent, status FROM intel.agent_runs WHERE graph_run_id = :id ORDER BY agent"),
            {"id": report.graph_run_id},
        ).all()
    agents = {str(r[0]): str(r[1]) for r in rows}
    assert agents[AgentName.MACRO.value] == "ok"
    assert agents[AgentName.FUNDAMENTAL.value] == "ok"
    assert agents[AgentName.TECHNICAL.value] == "ok"


def test_economic_release_result_ingest_is_idempotent_and_point_in_time(engine: Engine) -> None:
    published_at = AS_OF
    fetched_at = AS_OF + timedelta(seconds=10)
    received_at = AS_OF + timedelta(seconds=30)
    capture = EconomicReleaseCapture(
        event_key="bls:US_CPI:2026-10",
        event_code="US_CPI",
        name="Consumer Price Index",
        reference_period="2026-10",
        actual=Decimal("3.2"),
        consensus=Decimal("3.1"),
        previous=Decimal("3.0"),
        revised_previous=Decimal("2.9"),
        unit="percent_yoy",
        currency="USD",
        published_at=published_at,
        source_url="https://fixture.invalid/cpi",
    )
    raw = RawCapture(
        url="https://fixture.invalid/economic-results",
        body='{"event":"US_CPI","actual":"3.2","consensus":"3.1"}',
        fetched_at=fetched_at,
    )
    first = ingest_economic_release_results(
        engine,
        source="economic_fixture",
        captures=[capture],
        raw_captures=[raw],
        now=received_at,
    )
    second = ingest_economic_release_results(
        engine,
        source="economic_fixture",
        captures=[capture],
        raw_captures=[raw],
        now=received_at + timedelta(minutes=1),
    )
    assert (first.received, first.inserted, first.duplicates) == (1, 1, 0)
    assert (second.received, second.inserted, second.duplicates) == (1, 0, 1)

    gateway = DataGateway(engine)
    early = gateway.get_releases(
        kind="macro_release_result",
        as_of=received_at - timedelta(seconds=1),
        instrument_id=None,
    )
    visible = gateway.get_releases(
        kind="macro_release_result",
        as_of=received_at,
        instrument_id=None,
    )
    assert early == []
    assert len(visible) == 1
    assert visible[0].published_at == published_at
    assert visible[0].received_at == received_at
    assert visible[0].payload["actual"] == "3.2"
    assert visible[0].payload["consensus"] == "3.1"
    assert visible[0].payload["revised_previous"] == "2.9"


def test_economic_release_result_ingest_rejects_missing_units_and_naive_time() -> None:
    invalid = EconomicReleaseCapture(
        event_key="bls:US_CPI:2026-10",
        name="Consumer Price Index",
        reference_period="2026-10",
        actual=Decimal("3.2"),
        unit=" ",
        published_at=AS_OF,
    )
    with pytest.raises(ValueError, match="unit must be explicit"):
        ingest_economic_release_results(
            None,  # type: ignore[arg-type]
            source="fixture",
            captures=[invalid],
            raw_captures=[RawCapture("fixture://source", "{}", AS_OF)],
            now=AS_OF,
        )
    naive = EconomicReleaseCapture(
        event_key="bls:US_CPI:2026-10",
        name="Consumer Price Index",
        reference_period="2026-10",
        actual=Decimal("3.2"),
        unit="percent_yoy",
        published_at=datetime(2026, 11, 10, 12, 30),
    )
    with pytest.raises(ValueError, match="timezone-aware"):
        ingest_economic_release_results(
            None,  # type: ignore[arg-type]
            source="fixture",
            captures=[naive],
            raw_captures=[RawCapture("fixture://source", "{}", AS_OF)],
            now=AS_OF,
        )


def test_economic_release_publication_cannot_postdate_source_capture() -> None:
    fetched_at = AS_OF + timedelta(seconds=10)
    received_at = AS_OF + timedelta(minutes=1)
    capture = EconomicReleaseCapture(
        event_key="bls:US_CPI:2026-10",
        name="Consumer Price Index",
        reference_period="2026-10",
        actual=Decimal("3.2"),
        consensus=Decimal("3.1"),
        unit="percent_yoy",
        published_at=fetched_at + timedelta(seconds=5),
    )
    raw = RawCapture(
        url="https://fixture.invalid/economic-results",
        body='{"event":"US_CPI","actual":"3.2","consensus":"3.1"}',
        fetched_at=fetched_at,
    )

    with pytest.raises(ValueError, match="publication timestamp cannot be later than raw capture time"):
        ingest_economic_release_results(
            None,  # type: ignore[arg-type]
            source="economic_fixture",
            captures=[capture],
            raw_captures=[raw],
            now=received_at,
        )
