"""Opt-in Bybit linear-perpetual derivatives ingestion.

No function in this module is called at import time. CI uses fake HTTP responses;
the collector is not run during coding because live data extraction is deferred.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from aat_core.db.session import make_engine
from aat_data.canonical import to_utc
from aat_data.gateway import DataGateway
from aat_data.ingest import RawCapture
from sqlalchemy import Engine, text

from aat_crypto.bybit import SOURCE, HttpGet, http_get
from aat_crypto.derivatives import (
    DerivativeObservation,
    LiquidationEvent,
    aggregate_taker_flow,
    capture_for,
    fetch_account_ratio_result,
    fetch_funding_result,
    fetch_open_interest_result,
    fetch_orderbook_result,
    fetch_recent_trades_result,
    parse_account_ratio,
    parse_funding_history,
    parse_liquidation_message,
    parse_open_interest,
    parse_orderbook,
    parse_recent_trades,
    to_observations,
)


@dataclass(frozen=True)
class DerivativesIngestReport:
    ingest_run_id: str
    symbol: str
    venue: str
    category: str
    received: int
    inserted: int
    duplicates: int
    endpoints: int
    data_version: str


def _observation_hash(observation: DerivativeObservation) -> str:
    material = {
        "instrument_id": observation.instrument_id,
        "venue": observation.venue,
        "category": observation.category,
        "kind": observation.kind,
        "observed_at": observation.observed_at.astimezone(UTC).isoformat(),
        "value": observation.value,
        "unit": observation.unit,
        "payload": observation.payload,
    }
    return hashlib.sha256(
        json.dumps(material, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    ).hexdigest()


def persist_derivative_observations(
    engine: Engine,
    *,
    symbol: str,
    instrument_id: str,
    venue: str,
    category: str,
    observations: list[DerivativeObservation],
    captures: list[tuple[str, RawCapture]],
    received_at: datetime,
) -> DerivativesIngestReport:
    now = to_utc(received_at)
    if any(item.instrument_id != instrument_id for item in observations):
        raise ValueError("all derivative observations must use the requested instrument_id")
    if any(item.venue != venue or item.category != category for item in observations):
        raise ValueError("all derivative observations must use the requested venue and category")
    if any(item.observed_at.tzinfo is None or item.observed_at > now for item in observations):
        raise ValueError("derivative observed_at must be timezone-aware and no later than received_at")

    run_id = str(uuid4())
    dataset = f"derivatives:{venue}:{instrument_id}:{category}"
    digest = hashlib.sha256()
    for item in sorted(observations, key=lambda value: (value.observed_at, value.kind)):
        digest.update(_observation_hash(item).encode("ascii"))

    inserted = 0
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO market_data.ingest_runs "
                "(ingest_run_id, dataset, source, started_at, data_version, status) "
                "VALUES (:id, :dataset, :source, :started, :version, 'running')"
            ),
            {
                "id": run_id,
                "dataset": dataset,
                "source": SOURCE,
                "started": now,
                "version": "pending",
            },
        )
        for endpoint_dataset, capture in captures:
            raw_hash = hashlib.sha256(capture.body.encode("utf-8")).hexdigest()
            conn.execute(
                text(
                    "INSERT INTO market_data.raw_payloads "
                    "(payload_id, source, dataset, url, fetched_at, content_hash, body, ingest_run_id) "
                    "VALUES (:id, :source, :dataset, :url, :fetched, :hash, :body, :run)"
                ),
                {
                    "id": str(uuid4()),
                    "source": SOURCE,
                    "dataset": endpoint_dataset,
                    "url": capture.url,
                    "fetched": capture.fetched_at,
                    "hash": raw_hash,
                    "body": capture.body,
                    "run": run_id,
                },
            )
        for item in observations:
            content_digest = _observation_hash(item)
            result = conn.execute(
                text(
                    "INSERT INTO market_data.derivative_observations "
                    "(observation_id, instrument_id, venue, category, kind, observed_at, received_at, "
                    "source, source_url, value, unit, payload, content_hash, ingest_run_id) "
                    "VALUES (:id, :instrument_id, :venue, :category, :kind, :observed_at, :received_at, "
                    ":source, :source_url, :value, :unit, CAST(:payload AS jsonb), :content_hash, :run) "
                    "ON CONFLICT (content_hash) DO NOTHING"
                ),
                {
                    "id": str(uuid4()),
                    "instrument_id": instrument_id,
                    "venue": venue,
                    "category": category,
                    "kind": item.kind,
                    "observed_at": item.observed_at.astimezone(UTC),
                    "received_at": now,
                    "source": SOURCE,
                    "source_url": item.source_url,
                    "value": item.value,
                    "unit": item.unit,
                    "payload": json.dumps(item.payload, sort_keys=True, allow_nan=False),
                    "content_hash": content_digest,
                    "run": run_id,
                },
            )
            inserted += max(0, result.rowcount or 0)
        data_version = digest.hexdigest()[:32]
        conn.execute(
            text(
                "UPDATE market_data.ingest_runs SET status = 'success', finished_at = now(), "
                "rows_written = :rows, data_version = :version WHERE ingest_run_id = :id"
            ),
            {
                "rows": inserted,
                "version": data_version,
                "id": run_id,
            },
        )
    return DerivativesIngestReport(
        ingest_run_id=run_id,
        symbol=symbol,
        venue=venue,
        category=category,
        received=len(observations),
        inserted=inserted,
        duplicates=len(observations) - inserted,
        endpoints=len(captures),
        data_version=data_version,
    )


def ingest_derivatives(
    engine: Engine,
    *,
    symbol: str,
    category: str = "linear",
    now: datetime | None = None,
    get: HttpGet = http_get,
    oi_interval: str = "1h",
    oi_limit: int = 200,
    funding_limit: int = 200,
    ratio_period: str = "1h",
    ratio_limit: int = 200,
    orderbook_limit: int = 50,
    trade_limit: int = 1000,
    liquidation_events: list[LiquidationEvent] | None = None,
) -> DerivativesIngestReport:
    """Fetch one point-in-time derivatives batch for an existing Bybit crypto instrument.

    The canonical spot instrument ID identifies the underlying asset; category='linear'
    explicitly distinguishes the perpetual-contract observations from spot candles.
    """
    now_utc = to_utc(now or datetime.now(UTC))
    instrument = DataGateway(engine).get_instrument(symbol, "bybit")
    if instrument is None or instrument.venue_symbol is None:
        raise ValueError(f"instrument {symbol}@bybit is not seeded")
    if instrument.asset_class != "crypto":
        raise ValueError(f"{symbol} is not a crypto instrument")
    if category != "linear":
        raise ValueError("derivatives collector currently supports only Bybit linear perpetuals")

    oi_result = fetch_open_interest_result(
        instrument.venue_symbol,
        interval=oi_interval,
        limit=oi_limit,
        category=category,
        get=get,
    )
    funding_result = fetch_funding_result(
        instrument.venue_symbol,
        limit=funding_limit,
        category=category,
        get=get,
    )
    ratio_result = fetch_account_ratio_result(
        instrument.venue_symbol,
        period=ratio_period,
        limit=ratio_limit,
        category=category,
        get=get,
    )
    orderbook_result = fetch_orderbook_result(
        instrument.venue_symbol,
        limit=orderbook_limit,
        category=category,
        get=get,
    )
    trades_result = fetch_recent_trades_result(
        instrument.venue_symbol,
        limit=trade_limit,
        category=category,
        get=get,
    )

    open_interest = parse_open_interest(oi_result, symbol=instrument.venue_symbol, interval=oi_interval)
    funding_rates = parse_funding_history(funding_result, symbol=instrument.venue_symbol)
    account_ratios = parse_account_ratio(
        ratio_result, symbol=instrument.venue_symbol, period=ratio_period
    )
    orderbook = parse_orderbook(orderbook_result, symbol=instrument.venue_symbol)
    trades = parse_recent_trades(trades_result, symbol=instrument.venue_symbol)
    taker_flow = aggregate_taker_flow(
        trades,
        start_at=now_utc - timedelta(minutes=15),
        end_at=now_utc,
    )
    source_urls = {
        "open_interest": capture_for(oi_result, fetched_at=now_utc, dataset="open_interest")["url"],
        "funding_rate": capture_for(funding_result, fetched_at=now_utc, dataset="funding")["url"],
        "long_short_account_ratio": capture_for(
            ratio_result, fetched_at=now_utc, dataset="account_ratio"
        )["url"],
        "orderbook_depth": capture_for(
            orderbook_result, fetched_at=now_utc, dataset="orderbook"
        )["url"],
        "taker_flow": capture_for(trades_result, fetched_at=now_utc, dataset="recent_trades")["url"],
    }
    observations = to_observations(
        instrument_id=str(instrument.instrument_id),
        venue=instrument.venue,
        open_interest=open_interest,
        funding_rates=funding_rates,
        account_ratios=account_ratios,
        orderbook=orderbook,
        taker_flow=taker_flow,
        liquidations=liquidation_events,
        source_urls=source_urls,
    )
    captures = [
        (
            f"derivatives:{instrument.venue}:{instrument.venue_symbol}:{category}:{name}",
            RawCapture(url=full_url, body=body, fetched_at=now_utc),
        )
        for name, result in (
            ("open_interest", oi_result),
            ("funding", funding_result),
            ("account_ratio", ratio_result),
            ("orderbook", orderbook_result),
            ("recent_trades", trades_result),
        )
        for full_url, body in [(source_urls[{
            "open_interest": "open_interest",
            "funding": "funding_rate",
            "account_ratio": "long_short_account_ratio",
            "orderbook": "orderbook_depth",
            "recent_trades": "taker_flow",
        }[name]], result.body)]
    ]
    return persist_derivative_observations(
        engine,
        symbol=symbol,
        instrument_id=str(instrument.instrument_id),
        venue=instrument.venue,
        category=category,
        observations=observations,
        captures=captures,
        received_at=now_utc,
    )
