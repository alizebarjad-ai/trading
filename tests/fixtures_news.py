"""Synthetic RSS/FOMC fixtures and DB seeding for news tests (no network)."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any
from uuid import uuid4

from aat_news.rss import parse_rss
from sqlalchemy import Engine, text


def rss_xml(items: list[dict[str, str]]) -> str:
    from xml.sax.saxutils import escape

    parts = ['<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel><title>Test Feed</title>']
    for it in items:
        parts.append(
            "<item>"
            f"<title>{escape(it['title'])}</title>"
            f"<link>{escape(it.get('link', 'https://example.test/a'))}</link>"
            f"<description>{escape(it.get('description', ''))}</description>"
            f"<pubDate>{it['pubDate']}</pubDate>"
            "</item>"
        )
    parts.append("</channel></rss>")
    return "".join(parts)


def google_body(symbol: str, now: datetime) -> str:
    pub = (now - timedelta(hours=2)).strftime("%a, %d %b %Y %H:%M:%S GMT")
    pub_old = (now - timedelta(hours=30)).strftime("%a, %d %b %Y %H:%M:%S GMT")
    title_a = f"{symbol} earnings beat expectations"
    title_b = f"Analysts discuss {symbol} outlook"
    return rss_xml(
        [
            {
                "title": title_a,
                "description": f"<p>{symbol} reported strong revenue growth and raised guidance.</p>",
                "pubDate": pub,
                "link": f"https://example.test/{symbol}/1",
            },
            {
                "title": title_b,
                "description": f"<p>Market commentary on {symbol} after the move.</p>",
                "pubDate": pub_old,
                "link": f"https://example.test/{symbol}/2",
            },
        ]
    )


def sec_press_body(now: datetime) -> str:
    pub = (now - timedelta(hours=5)).strftime("%a, %d %b %Y %H:%M:%S GMT")
    return rss_xml(
        [
            {
                "title": "SEC charges firm with fraud in $100 million scheme",
                "description": "<p>The regulator announced an investigation and a fine.</p>",
                "pubDate": pub,
                "link": "https://example.test/sec/1",
            }
        ]
    )


def news_get(now: datetime) -> Any:
    from urllib.parse import parse_qs, unquote, urlparse

    def _get(url: str, params: dict[str, Any]) -> tuple[int, str]:
        if "sec.gov" in url:
            return 200, sec_press_body(now)
        if "news.google.com" in url:
            q = parse_qs(urlparse(url).query).get("q", [""])[0]
            symbol = unquote(q).split(" ")[0]
            return 200, google_body(symbol, now)
        return 404, ""

    return _get


def seed_news(engine: Engine, *, now: datetime, symbols: list[str], days_back: int = 1) -> None:
    """Insert analyzed news visible at `now` for each symbol (direct SQL, deterministic)."""
    published = now - timedelta(days=days_back, hours=1)
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM intel.news_analysis"))
        conn.execute(text("DELETE FROM intel.news_items"))
        conn.execute(text("DELETE FROM intel.event_impact_stats"))
        for idx, symbol in enumerate(symbols):
            for j, (sentiment, event_class, title) in enumerate(
                (
                    (
                        0.4,
                        "earnings",
                        f"{symbol} earnings beat expectations with strong revenue growth",
                    ),
                    (
                        -0.2,
                        "general",
                        f"{symbol} market commentary after the session",
                    ),
                )
            ):
                news_id = str(uuid4())
                conn.execute(
                    text(
                        "INSERT INTO intel.news_items "
                        "(news_id, source, source_url, title, body, published_at, received_at, "
                        "content_hash, language, trust_score) "
                        "VALUES (:id, 'test_feed', 'https://example.test/news', :title, :body, :pub, "
                        ":recv, :hash, 'en', 0.9)"
                    ),
                    {
                        "id": news_id,
                        "title": title,
                        "body": "Synthetic news for tests.",
                        "pub": published - timedelta(minutes=j),
                        "recv": now,
                        "hash": f"{symbol}-{idx}-{j}-{uuid4().hex}",
                    },
                )
                conn.execute(
                    text(
                        "INSERT INTO intel.news_analysis "
                        "(news_id, importance, instruments, topics, event_class, sentiment, "
                        "impact_horizon, contradictions, model_ref) "
                        "VALUES (:id, :imp, :inst, :topics, :ec, :sent, 'days', '{}'::uuid[], "
                        "'news_rules:v1+sentiment_lexicon:v1')"
                    ),
                    {
                        "id": news_id,
                        "imp": 0.7,
                        "inst": [symbol],
                        "topics": [event_class],
                        "ec": event_class,
                        "sent": sentiment,
                    },
                )


FOMC_HTML = """
<div class="panel panel-default">
    <div class="panel-heading"><h4><a id="1">2026 FOMC Meetings</a></h4></div>
    <div class="row fomc-meeting">
        <div class="fomc-meeting__month col-xs-5"><strong>January</strong></div>
        <div class="fomc-meeting__date col-xs-4">27-28</div>
    </div>
    <div class="row fomc-meeting">
        <div class="fomc-meeting__month col-xs-5"><strong>March</strong></div>
        <div class="fomc-meeting__date col-xs-4">17-18*</div>
    </div>
    <div class="row fomc-meeting">
        <div class="fomc-meeting__month col-xs-5"><strong>December</strong></div>
        <div class="fomc-meeting__date col-xs-4">8-9</div>
    </div>
</div>
<div class="panel panel-default">
    <div class="panel-heading"><h4><a id="2">2027 FOMC Meetings</a></h4></div>
    <div class="row fomc-meeting">
        <div class="fomc-meeting__month col-xs-5"><strong>January</strong></div>
        <div class="fomc-meeting__date col-xs-4">26-27</div>
    </div>
    <div class="row fomc-meeting">
        <div class="fomc-meeting__month col-xs-5"><strong>March</strong></div>
        <div class="fomc-meeting__date col-xs-4">16-17*</div>
    </div>
</div>
"""


def fomc_get(url: str, params: dict[str, Any]) -> tuple[int, str]:
    return 200, FOMC_HTML


def parse_fixture_items(now: datetime, symbol: str = "AAPL") -> list[Any]:
    return parse_rss(google_body(symbol, now), source="google_news", now=now)
