"""Crypto ingestion: fetch (paginated) -> parse -> raw layer + processed bars, one run per timeframe."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from aat_data.gateway import DataGateway
from aat_data.ingest import IngestResult, RawCapture, ingest_bars
from sqlalchemy import Engine

from aat_crypto.bybit import (
    MAX_LIMIT,
    SOURCE,
    HttpGet,
    fetch_history,
    full_url,
    http_get,
)

REFERENCE_VENUE = "bybit"
SUPPORTED_SYMBOLS = ("BTC-USD", "ETH-USD")


@dataclass(frozen=True)
class SymbolIngestReport:
    symbol: str
    timeframe: str
    result: IngestResult
    unclosed_dropped: int
    pages_fetched: int
    history_exhausted: bool


def ingest_symbol(
    engine: Engine,
    *,
    symbol: str,
    timeframes: list[str],
    pages: int = 1,
    limit: int = MAX_LIMIT,
    until: datetime | None = None,
    get: HttpGet = http_get,
    now: datetime | None = None,
) -> list[SymbolIngestReport]:
    """Fetch up to `pages` pages of history per timeframe and store them in one run."""
    gateway = DataGateway(engine)
    instrument = gateway.get_instrument(symbol, REFERENCE_VENUE)
    if instrument is None or instrument.venue_symbol is None:
        raise ValueError(f"instrument {symbol}@{REFERENCE_VENUE} is not seeded in market_data.instruments")
    if instrument.asset_class != "crypto":
        raise ValueError(f"{symbol} is not a crypto instrument")

    reports: list[SymbolIngestReport] = []
    for timeframe in timeframes:
        fetched_at = now or datetime.now(UTC)
        history = fetch_history(
            instrument.venue_symbol,
            timeframe,
            pages=pages,
            limit=limit,
            until=until,
            get=get,
            now=fetched_at,
        )
        captures = [
            RawCapture(url=full_url(page), body=page.body, fetched_at=fetched_at) for page in history.pages
        ]
        result = ingest_bars(
            engine,
            source=SOURCE,
            venue=instrument.venue,
            instrument_id=instrument.instrument_id,
            timeframe=timeframe,
            bars=history.bars,
            raw_captures=captures,
            now=fetched_at,
        )
        reports.append(
            SymbolIngestReport(
                symbol=symbol,
                timeframe=timeframe,
                result=result,
                unclosed_dropped=history.unclosed_dropped,
                pages_fetched=len(history.pages),
                history_exhausted=history.exhausted,
            )
        )
    return reports
