"""RSS news sources and parsing (stdlib xml.etree; no API key).

Sources (fixed trust_score per source, docs/04 §6):
  - `sec_press`  : SEC press releases RSS (trust 0.95, needs SEC_USER_AGENT)
  - `google_news`: Google News RSS search per symbol (trust 0.50)

External text is data, never an instruction (docs/04 §7). Everything is cleaned
and bounded before it is stored.
"""

from __future__ import annotations

import html
import os
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any, Protocol
from urllib.parse import quote

SEC_PRESS_URL = "https://www.sec.gov/news/pressreleases.rss"
GOOGLE_NEWS_BASE = "https://news.google.com/rss/search"
CENTRAL_BANK_FEEDS: dict[str, str] = {
    "fed_press": "https://www.federalreserve.gov/feeds/press_monetary.xml",
    "ecb_press": "https://www.ecb.europa.eu/rss/press.html",
    "boe_news": "https://www.bankofengland.co.uk/rss/news",
    "boj_press": "https://www.boj.or.jp/en/rss/whatsnew.xml",
    "boj_statistics": "https://www.boj.or.jp/en/rss/statistics.xml",
}

TRUST: dict[str, float] = {
    "sec_press": 0.95,
    "fed_press": 0.95,
    "ecb_press": 0.95,
    "boe_news": 0.95,
    "boj_press": 0.95,
    "boj_statistics": 0.95,
    "google_news": 0.50,
    "reuters": 0.90,
    "lseg": 0.90,
    "bloomberg": 0.90,
}

TITLE_MAX = 300
BODY_MAX = 2000
_BREAKERS = re.compile(r"\s+")


class HttpGet(Protocol):
    def __call__(self, url: str, params: dict[str, Any]) -> tuple[int, str]: ...


class NewsError(RuntimeError):
    pass


_client: Any = None


def _user_agent() -> str:
    return os.environ.get("SEC_USER_AGENT") or "aat-research contact@aat.local"


def _get_client() -> Any:
    global _client
    if _client is None:
        import httpx

        _client = httpx.Client(
            timeout=30.0,
            headers={"User-Agent": _user_agent()},
            follow_redirects=True,
            limits=httpx.Limits(max_keepalive_connections=4, max_connections=8),
        )
    return _client


def close_http_client() -> None:
    global _client
    if _client is not None:
        _client.close()
        _client = None


def http_get(url: str, params: dict[str, Any]) -> tuple[int, str]:
    import time

    # httpx replaces the URL query with an empty params dict, so pass params only when non-empty.
    kwargs: dict[str, Any] = {"params": params} if params else {}
    resp = _get_client().get(url, timeout=30.0, **kwargs)
    if resp.status_code in (302, 429, 503):
        time.sleep(2.0)  # brief throttle, then one retry
        resp = _get_client().get(url, timeout=30.0, **kwargs)
    return int(resp.status_code), str(resp.text)


@dataclass(frozen=True)
class FeedItem:
    source: str
    source_url: str | None
    title: str
    body: str
    published_at: datetime
    trust_score: float
    provider_item_id: str | None = None
    provider_version: str | None = None
    language: str | None = None
    content_type: str = "headline"
    provider_metadata: dict[str, Any] = field(default_factory=dict)


def clean_text(raw: str | None, limit: int) -> str:
    """Strip HTML tags and entities, collapse whitespace, drop control characters."""
    text = html.unescape(raw or "")
    text = re.sub(r"<[^>]+>", " ", text)
    text = "".join(ch if ch.isprintable() else " " for ch in text)
    text = _BREAKERS.sub(" ", text).strip()
    return text[:limit]


def normalize(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


NEWS_QUERIES: dict[str, str] = {
    "EUR-USD": '"EUR/USD" OR euro OR eurozone OR ECB OR "European Central Bank" OR FOMC OR "US CPI" OR "nonfarm payrolls"',
    "GBP-USD": '"GBP/USD" OR pound OR sterling OR "Bank of England" OR UK inflation OR FOMC OR "US CPI" OR "nonfarm payrolls"',
    "USD-JPY": '"USD/JPY" OR yen OR "Bank of Japan" OR BOJ OR site:boj.or.jp/en/ OR Japan inflation OR FOMC OR "US CPI" OR "nonfarm payrolls"',
    "XAU-USD": 'gold OR bullion OR "XAU/USD" OR "gold price" OR "real yields" OR "central bank gold" OR "US dollar index" OR FOMC OR geopolitical',
    "BTC-USD": "bitcoin OR BTC OR cryptocurrency",
    "ETH-USD": "ethereum OR ETH OR cryptocurrency",
}


def google_news_url(symbol: str) -> str:
    """Build an asset-aware news query; FX and metals must not be searched as stocks."""
    query = NEWS_QUERIES.get(symbol, f'"{symbol.replace("-", "/")}" OR "{symbol}"')
    return f"{GOOGLE_NEWS_BASE}?q={quote(query)}&hl=en-US&gl=US&ceid=US:en"


def parse_rss(
    body: str,
    *,
    source: str,
    now: datetime,
    source_url: str | None = None,
    limit: int = 25,
) -> list[FeedItem]:
    """Parse an RSS 2.0 body into cleaned items, newest first, at most `limit`."""
    try:
        root = ET.fromstring(body)
    except ET.ParseError as exc:
        raise NewsError(f"invalid RSS: {exc}") from exc
    channel = root.find("channel")
    if channel is None:
        return []
    items: list[FeedItem] = []
    now_utc = now.astimezone(UTC)
    for node in channel.findall("item"):
        title = clean_text(node.findtext("title"), TITLE_MAX)
        if not title:
            continue
        link = (node.findtext("link") or "").strip() or None
        body_text = clean_text(
            node.findtext("description")
            or node.findtext("{http://purl.org/rss/1.0/modules/content/}encoded"),
            BODY_MAX,
        )
        raw_date = (node.findtext("pubDate") or "").strip()
        published: datetime | None = None
        if raw_date:
            try:
                published = parsedate_to_datetime(raw_date)
                if published.tzinfo is None:
                    published = published.replace(tzinfo=UTC)
                published = published.astimezone(UTC)
            except (TypeError, ValueError):
                published = None
        if published is None or published > now_utc:
            continue  # undated or future-dated item is not a fact yet
        items.append(
            FeedItem(
                source=source,
                source_url=link or source_url,
                title=title,
                body=body_text,
                published_at=published,
                trust_score=TRUST[source],
                language="en",
                content_type="headline",
            )
        )
    items.sort(key=lambda i: i.published_at, reverse=True)
    return items[:limit]


def fetch_google_news(symbol: str, *, get: HttpGet = http_get) -> tuple[str, str]:
    url = google_news_url(symbol)
    status, body = get(url, {})
    if status != 200:
        raise NewsError(f"google news HTTP {status} for {symbol}")
    return url, body


def fetch_sec_press(*, get: HttpGet = http_get) -> tuple[str, str]:
    status, body = get(SEC_PRESS_URL, {})
    if status != 200:
        raise NewsError(f"sec press HTTP {status}")
    return SEC_PRESS_URL, body


def fetch_central_bank_feed(source: str, *, get: HttpGet = http_get) -> tuple[str, str]:
    """Fetch one verified official central-bank RSS endpoint."""
    url = CENTRAL_BANK_FEEDS.get(source)
    if url is None:
        raise NewsError(f"unknown central-bank feed {source!r}")
    status, body = get(url, {})
    if status != 200:
        raise NewsError(f"{source} HTTP {status}")
    return url, body
