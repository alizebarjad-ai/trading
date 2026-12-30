from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from urllib.parse import parse_qs, urlparse
from uuid import uuid4

from aat_data.gateway import Release
from aat_intel.agents.macro import compute_asset_context
from aat_news.analysis import analyze_text
from aat_news.rss import CENTRAL_BANK_FEEDS, TRUST, fetch_central_bank_feed, google_news_url, parse_rss


def _release(series_id: str, day: date, value: float) -> Release:
    published = datetime.combine(day + timedelta(days=1), datetime.min.time(), tzinfo=UTC)
    return Release(
        release_id=str(uuid4()),
        instrument_id=None,
        kind="fred_series",
        published_at=published,
        received_at=published,
        source="fred",
        source_url=None,
        payload={
            "series_id": series_id,
            "observation_date": day.isoformat(),
            "value": value,
        },
    )


def test_gold_news_query_is_asset_specific_not_stock_search() -> None:
    query = parse_qs(urlparse(google_news_url("XAU-USD")).query)["q"][0].lower()
    assert "gold" in query
    assert "bullion" in query
    assert "stock" not in query


def test_gold_news_is_attributed_to_xau_usd_and_classified() -> None:
    result = analyze_text(
        "Central bank gold purchases increase as bullion demand surges",
        "Gold reserves and gold ETF flows remain strong.",
        symbols=["EUR-USD", "GBP-USD", "USD-JPY", "XAU-USD"],
        trust_score=0.5,
    )
    assert result.instruments == ["XAU-USD"]
    assert result.event_class == "gold_demand"
    assert result.sentiment > 0


def test_gold_macro_context_uses_real_yields_dollar_and_volatility() -> None:
    old = date(2026, 10, 1)
    new = date(2026, 10, 22)
    releases = [
        _release("DFII10", old, 2.0),
        _release("DFII10", new, 1.5),
        _release("DTWEXBGS", old, 120.0),
        _release("DTWEXBGS", new, 118.0),
        _release("VIXCLS", old, 18.0),
        _release("VIXCLS", new, 22.0),
    ]
    context, used = compute_asset_context(releases, "XAU-USD")
    assert context["bias"] == "bullish"
    assert context["coverage"] == 3
    assert context["context_score"] is not None
    assert context["is_trade_signal"] is False
    assert len(used) == 6


def test_fx_relative_rate_context_is_explicitly_not_a_trade_signal() -> None:
    day = date(2026, 10, 22)
    releases = [
        _release("FEDFUNDS", day, 4.0),
        _release("IRSTCI01JPM156N", day, 0.5),
    ]
    context, used = compute_asset_context(releases, "USD-JPY")
    assert context["bias"] == "base_rate_advantage"
    assert context["drivers"]["base_minus_quote_rate_pp"] == 3.5
    assert context["is_trade_signal"] is False
    assert len(used) == 2


def test_gold_macro_context_includes_cftc_managed_money_positioning() -> None:
    report = Release(
        release_id=str(uuid4()),
        instrument_id=None,
        kind="cftc_gold_cot",
        published_at=datetime(2026, 10, 24, tzinfo=UTC),
        received_at=datetime(2026, 10, 25, tzinfo=UTC),
        source="cftc",
        source_url="https://publicreporting.cftc.gov/resource/kh3c-gbw2.json",
        payload={
            "report_date": "2026-10-20",
            "managed_money_net": 105651,
            "managed_money_net_pct_open_interest": 0.285,
            "managed_money_long": 129294,
            "managed_money_short": 23643,
            "weekly_change_long": -1937,
            "weekly_change_short": -678,
            "open_interest": 370718,
            "publication_time_estimated": True,
        },
    )
    context, used = compute_asset_context([], "XAU-USD", [report])
    assert context["positioning"]["managed_money_net_contracts"] == 105651
    assert context["positioning"]["is_directional_signal"] is False
    assert report in used


def test_official_central_bank_feeds_are_configured_with_higher_trust() -> None:
    assert CENTRAL_BANK_FEEDS["boj_press"] == "https://www.boj.or.jp/en/rss/whatsnew.xml"
    assert CENTRAL_BANK_FEEDS["boj_statistics"] == "https://www.boj.or.jp/en/rss/statistics.xml"
    for source, expected_url in CENTRAL_BANK_FEEDS.items():
        url, body = fetch_central_bank_feed(
            source,
            get=lambda requested_url, params: (200, "<rss><channel /></rss>"),
        )
        assert url == expected_url
        assert body.startswith("<rss>")
        assert TRUST[source] > TRUST["google_news"]


def test_boj_official_rss_preserves_published_release_timestamp() -> None:
    body = """<rss version="2.0"><channel><item>
<title>Statistics: Monetary Base (November 2026)</title>
<link>https://www.boj.or.jp/en/statistics/boj/other/mb/mb2611.htm</link>
<pubDate>Tue, 01 Dec 2026 08:50:00 +0900</pubDate>
<description>Monthly monetary base statistics.</description>
</item></channel></rss>"""
    items = parse_rss(
        body,
        source="boj_statistics",
        now=datetime(2026, 12, 2, tzinfo=UTC),
        source_url=CENTRAL_BANK_FEEDS["boj_statistics"],
    )
    assert len(items) == 1
    assert items[0].published_at == datetime(2026, 11, 30, 23, 50, tzinfo=UTC)
    assert items[0].trust_score == 0.95
