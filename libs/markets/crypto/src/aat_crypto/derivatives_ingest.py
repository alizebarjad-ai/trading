"""Explicit orchestration for Bybit derivatives ingestion.

This module performs no work at import time. The caller must invoke the function
with an exact derivative instrument mapping and a transport; spot instruments are
never silently reused for linear or inverse contracts.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from aat_data.gateway import DataGateway
from aat_data.ingest import IngestResult, RawCapture, ingest_derivative_observations
from sqlalchemy import Engine

from aat_crypto.bybit import HttpGet, full_url, http_get
from aat_crypto.derivatives import (
    fetch_funding_history,
    fetch_long_short_ratio,
    fetch_open_interest,
    fetch_recent_trades,
    fetch_orderbook_snapshot,
    parse_funding_history,
    parse_liquidation_message,
    parse_long_short_ratio,
    parse_open_interest,
    parse_recent_taker_flow,
    parse_orderbook_snapshot,
)


@dataclass(frozen=True)
class DerivativeIngestReport:
    """Counts and durable ingest identity for one instrument/venue execution."""

    instrument_symbol: str
    venue: str
    venue_symbol: str
    category: str
    open_interest_rows: int
    long_short_rows: int
    funding_rows: int
    taker_flow_rows: int
    taker_trade_count: int
    liquidation_rows: int
    order_book_levels: int
    result: IngestResult


def ingest_derivatives_for_instrument(
    engine: Engine,
    *,
    instrument_symbol: str,
    venue: str,
    category: str,
    open_interest_unit: str,
    liquidation_quantity_unit: str,
    taker_flow_quantity_unit: str,
    interval: str = "1h",
    ratio_period: str = "1h",
    orderbook_limit: int = 50,
    open_interest_limit: int = 200,
    ratio_limit: int = 500,
    funding_limit: int = 200,
    taker_flow_limit: int = 500,
    start_ms: int | None = None,
    end_ms: int | None = None,
    liquidation_messages: list[Mapping[str, Any]] | None = None,
    get: HttpGet = http_get,
    now: datetime | None = None,
) -> DerivativeIngestReport:
    """Fetch one explicit derivative instrument and atomically persist its evidence.

    The expected venue key is `bybit_linear` or `bybit_inverse`, deliberately
    distinct from the existing `bybit` spot instrument mapping.
    """
    if category not in ("linear", "inverse"):
        raise ValueError("derivatives category must be linear or inverse")
    expected_venue = f"bybit_{category}"
    if venue.strip().lower() != expected_venue:
        raise ValueError(f"derivatives venue must be {expected_venue!r}; spot instruments cannot be reused")
    if (
        not open_interest_unit.strip()
        or not liquidation_quantity_unit.strip()
        or not taker_flow_quantity_unit.strip()
    ):
        raise ValueError("open-interest, liquidation and taker-flow quantity units must be explicit")

    fetched_at = now or datetime.now(UTC)
    gateway = DataGateway(engine)
    instrument = gateway.get_instrument(instrument_symbol, expected_venue)
    if instrument is None or not instrument.venue_symbol:
        raise ValueError(
            f"derivative instrument {instrument_symbol}@{expected_venue} is not explicitly seeded"
        )
    if instrument.asset_class != "crypto":
        raise ValueError(f"{instrument_symbol}@{expected_venue} is not a crypto instrument")

    symbol = instrument.venue_symbol
    oi_result = fetch_open_interest(
        symbol,
        category=category,
        interval=interval,
        limit=open_interest_limit,
        start_ms=start_ms,
        end_ms=end_ms,
        get=get,
    )
    ratio_result = fetch_long_short_ratio(
        symbol,
        category=category,
        period=ratio_period,
        limit=ratio_limit,
        start_ms=start_ms,
        end_ms=end_ms,
        get=get,
    )
    funding_result = fetch_funding_history(
        symbol,
        category=category,
        limit=funding_limit,
        start_ms=start_ms,
        end_ms=end_ms,
        get=get,
    )
    recent_trades_result = fetch_recent_trades(
        symbol,
        category=category,
        limit=taker_flow_limit,
        get=get,
    )
    orderbook_result = fetch_orderbook_snapshot(
        symbol,
        category=category,
        limit=orderbook_limit,
        get=get,
    )

    oi_payload = json.loads(oi_result.body)
    ratio_payload = json.loads(ratio_result.body)
    funding_payload = json.loads(funding_result.body)
    recent_trades_payload = json.loads(recent_trades_result.body)
    orderbook_payload = json.loads(orderbook_result.body)
    oi_observations = parse_open_interest(oi_payload, unit=open_interest_unit)
    ratio_observations = parse_long_short_ratio(ratio_payload)
    funding_rows = parse_funding_history(funding_payload)
    taker_flow_rows = parse_recent_taker_flow(
        recent_trades_payload,
        quantity_unit=taker_flow_quantity_unit,
        limit=taker_flow_limit,
    )
    observations = [*oi_observations, *ratio_observations, *funding_rows, *taker_flow_rows]
    books = [parse_orderbook_snapshot(orderbook_payload, category=category)]
    raw_captures = [
        RawCapture(url=full_url(result), body=result.body, fetched_at=fetched_at)
        for result in (oi_result, ratio_result, funding_result, recent_trades_result, orderbook_result)
    ]

    ws_messages = liquidation_messages or []
    liquidation_rows = []
    for message in ws_messages:
        parsed_liquidations = parse_liquidation_message(message, quantity_unit=liquidation_quantity_unit)
        liquidation_rows.extend(parsed_liquidations)
        observations.extend(parsed_liquidations)
        raw_captures.append(
            RawCapture(
                url=f"wss://stream.bybit.com/v5/public/{category}",
                body=json.dumps(message, sort_keys=True, default=str),
                fetched_at=fetched_at,
            )
        )

    result = ingest_derivative_observations(
        engine,
        source="bybit",
        venue=expected_venue,
        instrument_id=instrument.instrument_id,
        observations=observations,
        order_books=books,
        raw_captures=raw_captures,
        now=fetched_at,
    )
    return DerivativeIngestReport(
        instrument_symbol=instrument_symbol,
        venue=expected_venue,
        venue_symbol=symbol,
        category=category,
        open_interest_rows=len(oi_observations),
        long_short_rows=len(ratio_observations),
        funding_rows=len(funding_rows),
        taker_flow_rows=len(taker_flow_rows),
        taker_trade_count=sum(int(row.metadata.get("trade_count", 0)) for row in taker_flow_rows),
        liquidation_rows=len(liquidation_rows),
        order_book_levels=min(len(books[0].bids), len(books[0].asks)),
        result=result,
    )
