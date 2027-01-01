"""Integration tests: LLM gateway limits, news pipeline, Event Impact Learning, calendar.

Needs a real PostgreSQL: AAT_TEST_DATABASE_URL=postgresql+psycopg://aat:aat@localhost:5432/aat_test
No network: fake providers and fake HTTP getters.
"""

from __future__ import annotations

import math
import os
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import ClassVar
from uuid import UUID, uuid4

import pytest
from aat_core.config.constants import AgentStatus
from aat_data.canonical import Bar
from aat_data.gateway import DataGateway
from aat_data.ingest import RawCapture, ingest_bars
from aat_fred.calendar import sync_calendar
from aat_fred.sync import sync_series
from aat_intel.agents.base import AgentContext
from aat_intel.agents.fundamental import FundamentalAgent
from aat_intel.agents.macro import MacroAgent
from aat_intel.agents.news import NewsAgent
from aat_intel.agents.sentiment import SentimentAgent
from aat_intel.llm_gateway import (
    LLMBudgetExceeded,
    LLMConfig,
    LLMGateway,
    LLMUnavailable,
)
from aat_intel.news.event_impact import compute_event_impact
from aat_intel.service import resolve_instrument
from aat_news.rss import FeedItem, parse_rss
from aat_news.sync import analyze_pending, mark_contradictions, sync_news
from aat_sec.sync import sync_company
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, text

from tests.fixtures_news import fomc_get, news_get, rss_xml, seed_news
from tests.fixtures_releases import fred_get, sec_get, seed_releases

TEST_DB_URL = os.environ.get("AAT_TEST_DATABASE_URL")

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not TEST_DB_URL, reason="AAT_TEST_DATABASE_URL is not set"),
]

NOW = datetime(2026, 12, 26, 12, 0, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _isolate(engine: Engine) -> None:
    _clean(engine)


@pytest.fixture(scope="module")
def engine() -> Iterator[Engine]:
    assert TEST_DB_URL is not None
    os.environ["AAT_MIGRATION_DATABASE_URL"] = TEST_DB_URL
    command.upgrade(Config("infra/migrations/alembic.ini"), "head")
    from aat_core.db.session import make_engine

    eng = make_engine(TEST_DB_URL)
    _clean(eng)
    yield eng
    _clean(eng)
    eng.dispose()


def _clean(eng: Engine) -> None:
    with eng.begin() as conn:
        conn.execute(text("DELETE FROM intel.news_analysis"))
        conn.execute(text("UPDATE intel.news_items SET superseded_by_news_id = NULL"))
        conn.execute(text("DELETE FROM intel.news_items"))
        conn.execute(text("DELETE FROM intel.event_impact_stats"))
        conn.execute(text("DELETE FROM ops.llm_usage"))
        conn.execute(
            text(
                "DELETE FROM market_data.releases WHERE kind IN ('fred_series','sec_fundamentals','macro_calendar')"
            )
        )
        conn.execute(
            text("DELETE FROM market_data.raw_payloads WHERE source IN ('sec','google_news','sec_press')")
        )


class FakeClock:
    def __init__(self, start: datetime) -> None:
        self.now = start

    def __call__(self) -> datetime:
        return self.now


class FakeProvider:
    name = "fake"

    def __init__(self, *, text: str = '{"ok": true}', fail: bool = False) -> None:
        self.text = text
        self.fail = fail
        self.calls = 0

    def complete(
        self, *, model: str, system: str | None, prompt: str, max_tokens: int
    ) -> tuple[str, int, int]:
        self.calls += 1
        if self.fail:
            raise RuntimeError("provider down")
        return self.text, 100, 50


def _gateway(engine: Engine, **overrides: object) -> LLMGateway:
    config = LLMConfig(
        allowed_models=("m1",),
        default_model="m1",
        daily_budget_usd=10.0,
        breaker_threshold=2,
        breaker_cooldown_s=60,
        prices_per_mtok={"m1": (1000.0, 1000.0)},
    )
    if overrides:
        config = LLMConfig(
            **{
                "allowed_models": config.allowed_models,
                "default_model": config.default_model,
                "daily_budget_usd": config.daily_budget_usd,
                "breaker_threshold": config.breaker_threshold,
                "breaker_cooldown_s": config.breaker_cooldown_s,
                "prices_per_mtok": config.prices_per_mtok,
                **overrides,
            }
        )
    return LLMGateway(engine, config, FakeProvider())


def test_llm_gateway_enforces_models_budget_and_logs_usage(engine: Engine) -> None:
    gw = _gateway(engine, daily_budget_usd=0.1)
    assert gw.available() is True
    result = gw.chat(agent="test_agent", prompt="hello")
    assert result.model == "m1" and result.provider == "fake"
    assert result.cost_usd == pytest.approx(0.15, abs=1e-9)
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT agent, model, prompt_tokens, completion_tokens, cost_usd, ok, latency_ms FROM ops.llm_usage"
            )
        ).all()
    assert len(rows) == 1
    assert rows[0][0] == "test_agent" and rows[0][5] is True and rows[0][6] >= 0

    # cost 0.15 per call, budget 0.2 -> the second call exceeds the daily budget
    with pytest.raises(LLMBudgetExceeded):
        gw.chat(agent="test_agent", prompt="hello again")
    assert gw.available() is False

    with pytest.raises(LLMUnavailable, match="allowed list"):
        gw.chat(agent="test_agent", prompt="x", model="not-allowed")

    no_provider = LLMGateway(engine, LLMConfig(allowed_models=("m1",), default_model="m1"))
    assert no_provider.available() is False
    with pytest.raises(LLMUnavailable):
        no_provider.chat(agent="a", prompt="p")


def test_llm_gateway_circuit_breaker_opens_and_recovers(engine: Engine) -> None:
    clock = FakeClock(datetime(2026, 12, 26, 10, 0, tzinfo=UTC))
    provider = FakeProvider(fail=True)
    config = LLMConfig(
        allowed_models=("m1",),
        default_model="m1",
        daily_budget_usd=10.0,
        breaker_threshold=2,
        breaker_cooldown_s=60,
        prices_per_mtok={"m1": (0.0, 0.0)},
    )
    gw = LLMGateway(engine, config, provider, clock=clock)
    for _ in range(2):
        with pytest.raises(LLMUnavailable):
            gw.chat(agent="breaker_agent", prompt="p")
    assert provider.calls == 2
    assert gw.available() is False
    with pytest.raises(LLMUnavailable, match="circuit breaker"):
        gw.chat(agent="breaker_agent", prompt="p")
    assert provider.calls == 2  # fail fast, provider not called
    with engine.connect() as conn:
        failed = conn.execute(
            text("SELECT count(*) FROM ops.llm_usage WHERE agent = 'breaker_agent' AND ok = FALSE")
        ).scalar_one()
    assert failed == 2

    provider.fail = False
    clock.now = clock.now + timedelta(seconds=61)
    assert gw.available() is True
    ok = gw.chat(agent="breaker_agent", prompt="p")
    assert ok.text == '{"ok": true}'


def test_news_pipeline_sync_analysis_and_dedupe(engine: Engine) -> None:
    # First feed: one normal item + a near-duplicate inside the same batch.
    body = rss_xml(
        [
            {
                "title": "AAPL earnings beat expectations",
                "description": "<p>Strong revenue growth and raised guidance.</p>",
                "pubDate": "Sat, 26 Dec 2026 08:00:00 GMT",
            },
            {
                "title": "AAPL earnings beat expectations!",
                "description": "<p>Strong revenue growth and raised guidance.</p>",
                "pubDate": "Sat, 26 Dec 2026 08:01:00 GMT",
            },
        ]
    )

    def get(url: str, params: dict[str, object]) -> tuple[int, str]:
        if "sec.gov" in url or any(
            host in url
            for host in (
                "federalreserve.gov",
                "ecb.europa.eu",
                "bankofengland.co.uk",
                "boj.or.jp",
            )
        ):
            return 200, rss_xml([])
        return 200, body

    class FakeFinBERT:
        def score(self, title: str, text: str):
            from types import SimpleNamespace

            return SimpleNamespace(sentiment=0.72, confidence=0.94, model_ref="finbert:fixture:v1")

    res = sync_news(engine, symbols=["AAPL"], now=NOW, get=get, finbert=FakeFinBERT())
    assert res.feeds == 7
    assert res.inserted == 1
    # Punctuation is normalized, so the second title is an exact duplicate.
    assert res.duplicates_exact == 1
    assert res.analyzed == 1

    with engine.connect() as conn:
        row = (
            conn.execute(
                text(
                    "SELECT n.title, n.trust_score, a.instruments, a.event_class, a.sentiment, a.importance, "
                    "a.impact_horizon, a.sentiment_confidence FROM intel.news_items n "
                    "JOIN intel.news_analysis a ON a.news_id = n.news_id"
                )
            )
            .mappings()
            .one()
        )
    assert row["title"] in {"AAPL earnings beat expectations", "AAPL earnings beat expectations!"}
    assert float(row["trust_score"]) == 0.5
    assert row["instruments"] == ["AAPL"]
    assert row["event_class"] == "earnings"
    assert float(row["sentiment"]) > 0
    assert float(row["importance"]) == 0.75
    assert row["impact_horizon"] == "days"
    assert float(row["sentiment_confidence"]) == 0.94
    visible = DataGateway(engine).get_news(as_of=NOW, symbol="AAPL")
    assert visible and visible[0].sentiment_confidence == pytest.approx(0.94)

    # Re-running the same feed inserts nothing (exact content_hash duplicate).
    again = sync_news(engine, symbols=["AAPL"], now=NOW, get=get)
    assert again.inserted == 0
    assert again.duplicates_exact >= 1

    # Raw RSS bodies are stored for traceability.
    with engine.connect() as conn:
        raw = conn.execute(
            text("SELECT count(*) FROM market_data.raw_payloads WHERE source = 'google_news'")
        ).scalar_one()
    assert raw >= 1


def test_licensed_provider_headlines_are_stored_without_raw_payloads(engine: Engine) -> None:
    class FakeProvider:
        name = "bloomberg"
        queries: ClassVar[dict[str, str]] = {"AAPL": "AAPL"}

        def fetch_for_instrument(
            self, symbol: str, *, start: datetime | None, end: datetime, limit: int
        ) -> list[FeedItem]:
            assert symbol == "AAPL"
            return [
                FeedItem(
                    source="bloomberg",
                    source_url="bloomberg://fixture-story-1",
                    title="AAPL earnings outlook improves",
                    body="",
                    published_at=end - timedelta(minutes=2),
                    trust_score=0.9,
                    provider_item_id="bloomberg-item-1",
                    provider_version="2026-12-26T11:58:00Z",
                    language="en",
                    provider_metadata={"provider": "bloomberg"},
                )
            ]

    def empty_get(url: str, params: dict[str, object]) -> tuple[int, str]:
        return 200, rss_xml([])

    result = sync_news(
        engine,
        symbols=["AAPL"],
        now=NOW,
        get=empty_get,
        providers=[FakeProvider()],
        throttle_s=0,
    )
    assert result.feeds == 8
    assert result.inserted == 1
    with engine.connect() as conn:
        item = conn.execute(
            text(
                "SELECT source, source_url, body, trust_score, provider_item_id, provider_version, "
                "language, content_type, provider_metadata FROM intel.news_items "
                "WHERE source = 'bloomberg'"
            )
        ).one()
        raw_count = conn.execute(
            text("SELECT count(*) FROM market_data.raw_payloads WHERE source = 'bloomberg'")
        ).scalar_one()
    assert item[0] == "bloomberg"
    assert item[1] == "bloomberg://fixture-story-1"
    assert item[2] == ""
    assert float(item[3]) == 0.9
    assert item[4] == "bloomberg-item-1"
    assert item[5] == "2026-12-26T11:58:00Z"
    assert item[6] == "en"
    assert item[7] == "headline"
    assert item[8]["provider"] == "bloomberg"
    assert item[8]["provider_observations"][0]["provider_item_id"] == "bloomberg-item-1"
    gateway_item = DataGateway(engine).get_news(as_of=NOW, symbol="AAPL")[0]
    assert gateway_item.provider_item_id == "bloomberg-item-1"
    assert gateway_item.provider_version == "2026-12-26T11:58:00Z"
    assert gateway_item.provider_metadata["provider"] == "bloomberg"
    assert raw_count == 0


def test_higher_trust_licensed_source_replaces_public_duplicate_attribution(engine: Engine) -> None:
    title = "AAPL earnings outlook improves"
    body = rss_xml(
        [
            {
                "title": title,
                "description": "",
                "pubDate": "Sat, 26 Dec 2026 11:58:00 GMT",
            }
        ]
    )

    class FakeProvider:
        name = "bloomberg"
        queries: ClassVar[dict[str, str]] = {"AAPL": "AAPL"}

        def fetch_for_instrument(
            self, symbol: str, *, start: datetime | None, end: datetime, limit: int
        ) -> list[FeedItem]:
            return [
                FeedItem(
                    source="bloomberg",
                    source_url="bloomberg://same-story",
                    title=title,
                    body="",
                    published_at=end - timedelta(minutes=2),
                    trust_score=0.9,
                    provider_item_id="bloomberg-same-story",
                    provider_version="2026-12-26T11:58:00Z",
                    provider_metadata={"provider": "bloomberg"},
                )
            ]

    def get(url: str, params: dict[str, object]) -> tuple[int, str]:
        return 200, body if "news.google.com" in url else rss_xml([])

    result = sync_news(
        engine,
        symbols=["AAPL"],
        now=NOW,
        get=get,
        providers=[FakeProvider()],
        throttle_s=0,
    )
    assert result.inserted == 1
    assert result.duplicates_exact == 1
    with engine.connect() as conn:
        row = conn.execute(
            text(
                "SELECT source, source_url, trust_score, provider_item_id, provider_version, provider_metadata FROM intel.news_items"
            )
        ).one()
    assert row[0] == "bloomberg"
    assert row[1] == "bloomberg://same-story"
    assert float(row[2]) == 0.9
    assert row[3] == "bloomberg-same-story"
    assert row[4] == "2026-12-26T11:58:00Z"
    assert row[5]["provider_observations"][0]["source"] == "bloomberg"


def test_revised_provider_story_supersedes_old_version_in_agent_reads(engine: Engine) -> None:
    provider_item_id = "urn:newsml:reuters.com:20261226:story-42"

    class FakeProvider:
        name = "reuters"
        queries: ClassVar[dict[str, str]] = {"EUR-USD": "EUR/USD"}

        def fetch_for_instrument(
            self, symbol: str, *, start: datetime | None, end: datetime, limit: int
        ) -> list[FeedItem]:
            initial = FeedItem(
                source="reuters",
                source_url=provider_item_id,
                title="EUR/USD rises after ECB decision",
                body="Initial headline text.",
                published_at=NOW - timedelta(minutes=5),
                trust_score=0.9,
                provider_item_id=provider_item_id,
                provider_version="2026-12-26T11:55:00Z",
                language="en",
            )
            if end < NOW:
                return [initial]
            revised = FeedItem(
                source="reuters",
                source_url=provider_item_id,
                title="EUR/USD rises after revised ECB guidance",
                body="Updated headline text.",
                published_at=NOW - timedelta(minutes=4),
                trust_score=0.9,
                provider_item_id=provider_item_id,
                provider_version="2026-12-26T11:56:00Z",
                language="en",
            )
            return [initial, revised]

    def empty_get(url: str, params: dict[str, object]) -> tuple[int, str]:
        return 200, rss_xml([])

    first_received_at = NOW - timedelta(minutes=2)
    first = sync_news(
        engine,
        symbols=["EUR-USD"],
        now=first_received_at,
        get=empty_get,
        providers=[FakeProvider()],
        throttle_s=0,
    )
    assert first.inserted == 1
    assert first.analyzed == 1

    # A decision made before the provider revision must continue to see the old version.
    before_revision = DataGateway(engine).get_news(as_of=first_received_at + timedelta(seconds=1))
    assert len(before_revision) == 1
    assert before_revision[0].provider_version == "2026-12-26T11:55:00Z"
    assert before_revision[0].title == "EUR/USD rises after ECB decision"

    revised = sync_news(
        engine,
        symbols=["EUR-USD"],
        now=NOW,
        get=empty_get,
        providers=[FakeProvider()],
        throttle_s=0,
    )
    assert revised.inserted == 1
    assert revised.analyzed == 1

    with engine.connect() as conn:
        versions = conn.execute(
            text(
                "SELECT news_id, title, provider_version, superseded_by_news_id "
                "FROM intel.news_items WHERE provider_item_id = :provider_id "
                "ORDER BY provider_version"
            ),
            {"provider_id": provider_item_id},
        ).all()
    assert len(versions) == 2
    assert versions[0][3] == versions[1][0]
    assert versions[1][3] is None

    # After the revision arrives, only the replacement version is visible.
    visible = DataGateway(engine).get_news(as_of=NOW)
    assert len(visible) == 1
    assert visible[0].provider_version == "2026-12-26T11:56:00Z"
    assert visible[0].title == "EUR/USD rises after revised ECB guidance"

    # Receipt alone cannot supersede a story before the replacement's publication time.
    with engine.begin() as conn:
        conn.execute(
            text("UPDATE intel.news_items SET published_at = :published WHERE news_id = :news_id"),
            {"published": NOW + timedelta(minutes=1), "news_id": versions[1][0]},
        )

    before_replacement_publication = DataGateway(engine).get_news(as_of=NOW)
    assert len(before_replacement_publication) == 1
    assert before_replacement_publication[0].provider_version == "2026-12-26T11:55:00Z"

    after_replacement_publication = DataGateway(engine).get_news(
        as_of=NOW + timedelta(minutes=1)
    )
    assert len(after_replacement_publication) == 1
    assert after_replacement_publication[0].provider_version == "2026-12-26T11:56:00Z"


def test_news_near_duplicate_is_skipped_by_simhash(engine: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    import aat_news.sync as sync_mod

    def fake_simhash(text_value: str) -> int:
        return 42

    monkeypatch.setattr(sync_mod, "simhash", fake_simhash)
    body = rss_xml(
        [
            {
                "title": "MSFT quarterly results improve",
                "description": "<p>Margins grew in the cloud segment.</p>",
                "pubDate": "Sat, 26 Dec 2026 09:00:00 GMT",
            },
            {
                "title": "MSFT quarter results improve",
                "description": "<p>Margins grew in the cloud unit.</p>",
                "pubDate": "Sat, 26 Dec 2026 09:05:00 GMT",
            },
        ]
    )

    def get(url: str, params: dict[str, object]) -> tuple[int, str]:
        if "sec.gov" in url or any(
            host in url
            for host in (
                "federalreserve.gov",
                "ecb.europa.eu",
                "bankofengland.co.uk",
                "boj.or.jp",
            )
        ):
            return 200, rss_xml([])
        return 200, body

    res = sync_news(engine, symbols=["MSFT"], now=NOW + timedelta(minutes=5), get=get)
    assert res.inserted == 1
    assert res.duplicates_near == 1


def test_news_llm_enrichment_is_validated_and_logged(engine: Engine) -> None:
    provider = FakeProvider(
        text=(
            '{"event_class":"regulation","importance":0.9,"sentiment":-0.5,'
            '"impact_horizon":"weeks","instruments":["MSFT","UNKNOWN"]}'
        )
    )
    clock = FakeClock(NOW)
    config = LLMConfig(
        allowed_models=("m1",),
        default_model="m1",
        daily_budget_usd=10.0,
        prices_per_mtok={"m1": (0.0, 0.0)},
    )
    gw = LLMGateway(engine, config, provider, clock=clock)
    res = sync_news(engine, symbols=["MSFT"], now=NOW + timedelta(minutes=1), get=news_get(NOW), llm=gw)
    assert res.inserted >= 1
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT a.event_class, a.instruments, a.model_ref FROM intel.news_analysis a "
                "JOIN intel.news_items n ON n.news_id = a.news_id WHERE 'MSFT' = ANY(a.instruments)"
            )
        ).all()
        usage = conn.execute(
            text("SELECT agent, ok, model FROM ops.llm_usage WHERE agent = 'news_pipeline'")
        ).all()
    assert rows and all(r[0] == "regulation" for r in rows)
    assert all(r[1] == ["MSFT"] for r in rows)  # unknown instruments dropped
    assert all(r[2].endswith("+llm:m1") for r in rows)
    assert usage and all(u[1] is True and u[2] == "m1" for u in usage)


def test_news_contradictions_are_marked(engine: Engine) -> None:
    seed_news(engine, now=NOW, symbols=["AAPL"])
    marked = mark_contradictions(engine)
    assert marked >= 2
    with engine.connect() as conn:
        rows = conn.execute(
            text("SELECT contradictions FROM intel.news_analysis WHERE cardinality(contradictions) > 0")
        ).all()
        pending = conn.execute(
            text(
                "SELECT count(*) FROM intel.news_items n LEFT JOIN intel.news_analysis a "
                "ON a.news_id = n.news_id WHERE a.news_id IS NULL"
            )
        ).scalar_one()
    assert len(rows) == 2
    assert pending == 0
    assert analyze_pending(engine) == 0


def test_event_impact_learning_stores_stats_and_gateway_reads_them(engine: Engine) -> None:
    ref = resolve_instrument(engine, "AAPL")
    assert ref is not None
    aapl_id = ref.instrument_id
    # 1h bars over 10 days with a steady uptrend so forward returns are positive.
    start = NOW - timedelta(days=10)
    bars: list[Bar] = []
    for i in range(240):
        ts = start + timedelta(hours=i + 1)
        price = 100.0 * (1.0 + 0.0005 * i) + 0.05 * math.sin(i)
        bars.append(
            Bar(
                ts=ts,
                open=Decimal(str(round(price - 0.02, 6))),
                high=Decimal(str(round(price + 0.2, 6))),
                low=Decimal(str(round(price - 0.2, 6))),
                close=Decimal(str(round(price, 6))),
                volume=Decimal("1000"),
            )
        )
    ingest_bars(
        engine,
        source="test",
        venue="yahoo",
        instrument_id=aapl_id,
        timeframe="1h",
        bars=bars,
        raw_captures=[RawCapture(url="test://bars", body="AAPL", fetched_at=bars[0].ts)],
        now=bars[-1].ts + timedelta(seconds=1),
    )
    with engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE market_data.bars SET received_at = ts WHERE instrument_id = :i AND timeframe = '1h'"
            ),
            {"i": aapl_id},
        )
        # 40 hourly events 9 days ago (all have 5d forward bars).
        for k in range(40):
            published = NOW - timedelta(days=9) + timedelta(hours=k)
            news_id = f"00000000-0000-4000-8000-{k:012d}"
            conn.execute(
                text(
                    "INSERT INTO intel.news_items (news_id, source, title, body, published_at, received_at, "
                    "content_hash, trust_score) VALUES (:id, 'test', :t, 'body', :pub, :pub, :h, 0.9) "
                    "ON CONFLICT (news_id) DO NOTHING"
                ),
                {
                    "id": news_id,
                    "t": f"AAPL earnings event {k}",
                    "pub": published,
                    "h": f"event-impact-{k}",
                },
            )
            conn.execute(
                text(
                    "INSERT INTO intel.news_analysis (news_id, importance, instruments, topics, event_class, "
                    "sentiment, impact_horizon, contradictions, model_ref, created_at) "
                    "VALUES (:id, 0.8, ARRAY['AAPL'], ARRAY['earnings'], 'earnings', 0.5, 'days', "
                    "'{}'::uuid[], 'test', :pub) ON CONFLICT (news_id) DO NOTHING"
                ),
                {"id": news_id, "pub": published},
            )
    result = compute_event_impact(engine, now=NOW)
    assert result["stored"] >= 3
    gw = DataGateway(engine)
    for horizon in ("1h", "1d", "5d"):
        impact = gw.get_event_impact(
            event_class="earnings", instrument_id=aapl_id, horizon=horizon, as_of=NOW
        )
        assert impact is not None, horizon
        assert impact.sample_size == 40  # cleaned state: exactly the 40 inserted events
        assert impact.mean_return > 0
        assert 0.9 <= impact.hit_rate <= 1.0
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT count(*) FROM intel.event_impact_stats WHERE instrument_id = :i AND sample_size >= 30"
            ),
            {"i": aapl_id},
        ).scalar_one()
    assert rows >= 3

    # Snapshot writes are idempotent for the same computation cutoff.
    repeated = compute_event_impact(engine, now=NOW)
    assert repeated["stored"] == 0

    # A historical decision cannot see snapshots computed later.
    assert (
        gw.get_event_impact(
            event_class="earnings", instrument_id=aapl_id, horizon="1d", as_of=NOW - timedelta(days=1)
        )
        is None
    )

    # Recompute at an earlier cutoff: forward horizons without a fully observed exit are excluded.
    historical_cutoff = NOW - timedelta(days=4)
    historical = compute_event_impact(engine, now=historical_cutoff)
    assert historical["stored"] >= 2
    assert (
        gw.get_event_impact(
            event_class="earnings", instrument_id=aapl_id, horizon="5d", as_of=historical_cutoff
        )
        is None
    )

    # With a high min_sample the job stores nothing (sample_size < threshold).
    strict = compute_event_impact(engine, now=NOW, min_sample=1000)
    assert strict["stored"] == 0


def test_calendar_sync_feeds_macro_upcoming_events(engine: Engine) -> None:
    seed_releases(engine, now=NOW)
    res = sync_calendar(engine, get=fomc_get, now=NOW)
    assert res["upcoming"] == 2  # 2027-01-27, 2027-03-17 (2026 dates are past)
    assert res["inserted"] == 2
    again = sync_calendar(engine, get=fomc_get, now=NOW)
    assert again["inserted"] == 0

    ref = resolve_instrument(engine, "AAPL")
    assert ref is not None
    ctx = AgentContext(
        graph_run_id=uuid4(),
        instrument_id=UUID(ref.instrument_id),
        timeframe="1h",
        as_of=NOW,
        stale_bars=0,
        gateway=DataGateway(engine),
        asset_class="equity",
        symbol="AAPL",
    )
    msg = MacroAgent()(ctx)
    assert msg.status is AgentStatus.OK
    dates = [e["date"] for e in msg.payload["upcoming_events"]]
    assert dates == ["2027-01-27", "2027-03-17"]
    assert all(e["impact"] == "high" for e in msg.payload["upcoming_events"])


def test_fundamental_sector_rank_uses_synced_peers(engine: Engine) -> None:
    seed_releases(engine, now=NOW)
    for symbol in ("MSFT", "NVDA"):
        sync_company(engine, symbol, get=sec_get, now=NOW)
    ref = resolve_instrument(engine, "AAPL")
    assert ref is not None
    gw = DataGateway(engine)
    ctx = AgentContext(
        graph_run_id=uuid4(),
        instrument_id=UUID(ref.instrument_id),
        timeframe="1h",
        as_of=NOW,
        stale_bars=0,
        gateway=gw,
        asset_class="equity",
        symbol="AAPL",
    )
    msg = FundamentalAgent()(ctx)
    assert msg.status is AgentStatus.OK
    assert msg.payload["sector_rank"] in {1, 2, 3}

    # No peers visible before the SEC releases -> sector_rank stays null.
    early_ctx = AgentContext(
        graph_run_id=ctx.graph_run_id,
        instrument_id=ctx.instrument_id,
        timeframe="1h",
        as_of=datetime(2026, 10, 1, tzinfo=UTC),
        stale_bars=0,
        gateway=gw,
        asset_class="equity",
        symbol="AAPL",
    )
    assert FundamentalAgent()(early_ctx).status is AgentStatus.DEGRADED


def test_news_sources_do_not_leak_future_items(engine: Engine) -> None:
    # Sync at a later time, then read at NOW: received_at > NOW makes the items invisible.
    seed_news(engine, now=NOW + timedelta(days=1), symbols=["AAPL"])
    ref = resolve_instrument(engine, "AAPL")
    assert ref is not None
    gw = DataGateway(engine)
    assert gw.get_news(as_of=NOW, symbol="AAPL") == []
    ctx = AgentContext(
        graph_run_id=uuid4(),
        instrument_id=UUID(ref.instrument_id),
        timeframe="1h",
        as_of=NOW,
        stale_bars=0,
        gateway=gw,
        asset_class="equity",
        symbol="AAPL",
    )
    assert NewsAgent()(ctx).status is AgentStatus.DEGRADED
    assert SentimentAgent()(ctx).status is AgentStatus.DEGRADED


def test_fred_sync_still_works_with_news_tables(engine: Engine) -> None:
    # Slight regression check that the new migration did not break the FRED release flow.
    res = sync_series(engine, "T10Y2Y", get=fred_get, now=NOW, api_key="fixture-key")
    assert res.observations == 24
    assert res.inserted == 24
    assert res.duplicates == 0


def test_fixture_rss_items_parse() -> None:
    items = parse_rss(
        rss_xml(
            [
                {
                    "title": "AAPL earnings beat expectations",
                    "description": "strong growth",
                    "pubDate": "Sat, 26 Dec 2026 08:00:00 GMT",
                }
            ]
        ),
        source="google_news",
        now=NOW,
    )
    assert len(items) == 1
    assert items[0].title == "AAPL earnings beat expectations"
