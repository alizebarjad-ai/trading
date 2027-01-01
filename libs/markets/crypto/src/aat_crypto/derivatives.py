"""Bybit V5 linear-perpetual market-structure adapters.

These functions are pure request/response adapters. They do not execute at
import time. The ingestion command is opt-in and is not run during development
or CI; unit/integration tests use synthetic responses.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

from aat_crypto.bybit import (
    BASE_URL,
    FetchResult,
    FundingRate,
    HttpGet,
    VenueError,
    full_url,
    http_get,
)


def _fetch_result(path: str, params: dict[str, Any], *, get: HttpGet) -> FetchResult:
    url = f"{BASE_URL}{path}"
    status, body = get(url, params)
    if status != 200:
        raise VenueError(f"bybit HTTP {status} for {path}")
    result = FetchResult(url=url, params=dict(params), status_code=status, body=body)
    decode(result)
    return result


def decode(result: FetchResult) -> dict[str, Any]:
    try:
        payload = json.loads(result.body)
    except json.JSONDecodeError as exc:
        raise VenueError(f"invalid Bybit JSON response for {result.url}") from exc
    if not isinstance(payload, dict) or payload.get("retCode") != 0:
        if isinstance(payload, dict):
            raise VenueError(f"bybit error {payload.get('retCode')}: {payload.get('retMsg')}")
        raise VenueError("Bybit response must be a JSON object")
    return payload


def _decimal(value: Any, *, field: str) -> Decimal:
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise VenueError(f"invalid Bybit {field}: {value!r}") from exc
    if not result.is_finite() or result < 0:
        raise VenueError(f"Bybit {field} must be finite and non-negative")
    return result


def _timestamp_ms(value: Any, *, field: str = "timestamp") -> datetime:
    try:
        stamp = int(value)
        if stamp <= 0:
            raise ValueError
        return datetime.fromtimestamp(stamp / 1000, tz=UTC)
    except (TypeError, ValueError, OverflowError, OSError) as exc:
        raise VenueError(f"invalid Bybit {field}: {value!r}") from exc


@dataclass(frozen=True)
class OpenInterestPoint:
    symbol: str
    open_interest: Decimal
    observed_at: datetime
    interval: str
    category: str = "linear"


@dataclass(frozen=True)
class AccountRatioPoint:
    symbol: str
    buy_ratio: float
    sell_ratio: float
    observed_at: datetime
    period: str
    category: str = "linear"

    @property
    def long_short_ratio(self) -> float | None:
        return self.buy_ratio / self.sell_ratio if self.sell_ratio > 0 else None


@dataclass(frozen=True)
class OrderbookSnapshot:
    symbol: str
    observed_at: datetime
    update_id: int
    sequence: int | None
    best_bid: Decimal
    best_ask: Decimal
    bid_depth: Decimal
    ask_depth: Decimal
    bid_notional: Decimal
    ask_notional: Decimal
    imbalance: float
    notional_imbalance: float
    spread_bps: float
    category: str = "linear"


@dataclass(frozen=True)
class PublicTrade:
    symbol: str
    trade_id: str
    side: str
    price: Decimal
    size: Decimal
    observed_at: datetime
    category: str = "linear"


@dataclass(frozen=True)
class TakerFlow:
    symbol: str
    start_at: datetime
    end_at: datetime
    buy_volume: Decimal
    sell_volume: Decimal
    buy_notional: Decimal
    sell_notional: Decimal
    trade_count: int
    category: str = "linear"

    @property
    def net_volume(self) -> Decimal:
        return self.buy_volume - self.sell_volume

    @property
    def buy_sell_ratio(self) -> float | None:
        return (
            float(self.buy_volume / self.sell_volume)
            if self.sell_volume > 0
            else None
        )


@dataclass(frozen=True)
class LiquidationEvent:
    symbol: str
    order_side: str
    price: Decimal
    size: Decimal
    observed_at: datetime
    category: str = "linear"


@dataclass(frozen=True)
class DerivativeObservation:
    instrument_id: str
    venue: str
    category: str
    kind: str
    observed_at: datetime
    value: float | None
    unit: str
    payload: dict[str, Any]
    source_url: str | None = None


def funding_request(
    symbol: str, *, limit: int = 200, category: str = "linear"
) -> tuple[str, dict[str, Any]]:
    if not 1 <= limit <= 200:
        raise ValueError("funding-history limit must be in [1, 200]")
    return f"{BASE_URL}/v5/market/funding/history", {
        "category": category,
        "symbol": symbol,
        "limit": str(limit),
    }


def fetch_funding_result(
    symbol: str, *, limit: int = 200, category: str = "linear", get: HttpGet = http_get
) -> FetchResult:
    url, params = funding_request(symbol, limit=limit, category=category)
    return _fetch_result(url.removeprefix(BASE_URL), params, get=get)


def parse_funding_history(
    result: FetchResult, *, symbol: str, category: str = "linear"
) -> list[FundingRate]:
    rows = decode(result).get("result", {}).get("list") or []
    rates = [
        FundingRate(
            symbol=symbol,
            funding_rate=float(row.get("fundingRate")),
            funding_time=_timestamp_ms(row.get("fundingRateTimestamp")),
            category=category,
        )
        for row in rows
    ]
    if any(not math.isfinite(rate.funding_rate) for rate in rates):
        raise VenueError("Bybit funding rates must be finite")
    return sorted(rates, key=lambda rate: rate.funding_time)


def open_interest_request(
    symbol: str,
    *,
    interval: str = "1h",
    limit: int = 200,
    category: str = "linear",
) -> tuple[str, dict[str, Any]]:
    allowed = {"5min", "15min", "30min", "1h", "4h", "1d"}
    if interval not in allowed:
        raise ValueError(f"unsupported open-interest interval {interval!r}")
    if not 1 <= limit <= 200:
        raise ValueError("open-interest limit must be in [1, 200]")
    return f"{BASE_URL}/v5/market/open-interest", {
        "category": category,
        "symbol": symbol,
        "intervalTime": interval,
        "limit": str(limit),
    }


def fetch_open_interest_result(
    symbol: str,
    *,
    interval: str = "1h",
    limit: int = 200,
    category: str = "linear",
    get: HttpGet = http_get,
) -> FetchResult:
    url, params = open_interest_request(symbol, interval=interval, limit=limit, category=category)
    return _fetch_result(url.removeprefix(BASE_URL), params, get=get)


def parse_open_interest(
    result: FetchResult, *, symbol: str, interval: str = "1h", category: str = "linear"
) -> list[OpenInterestPoint]:
    rows = decode(result).get("result", {}).get("list") or []
    points = [
        OpenInterestPoint(
            symbol=symbol,
            open_interest=_decimal(row.get("openInterest"), field="openInterest"),
            observed_at=_timestamp_ms(row.get("timestamp")),
            interval=interval,
            category=category,
        )
        for row in rows
    ]
    return sorted(points, key=lambda point: point.observed_at)


def account_ratio_request(
    symbol: str,
    *,
    period: str = "1h",
    limit: int = 200,
    category: str = "linear",
) -> tuple[str, dict[str, Any]]:
    allowed = {"5min", "15min", "30min", "1h", "4h", "1d"}
    if period not in allowed:
        raise ValueError(f"unsupported account-ratio period {period!r}")
    if not 1 <= limit <= 500:
        raise ValueError("account-ratio limit must be in [1, 500]")
    return f"{BASE_URL}/v5/market/account-ratio", {
        "category": category,
        "symbol": symbol,
        "period": period,
        "limit": str(limit),
    }


def fetch_account_ratio_result(
    symbol: str,
    *,
    period: str = "1h",
    limit: int = 200,
    category: str = "linear",
    get: HttpGet = http_get,
) -> FetchResult:
    url, params = account_ratio_request(symbol, period=period, limit=limit, category=category)
    return _fetch_result(url.removeprefix(BASE_URL), params, get=get)


def parse_account_ratio(
    result: FetchResult, *, symbol: str, period: str = "1h", category: str = "linear"
) -> list[AccountRatioPoint]:
    rows = decode(result).get("result", {}).get("list") or []
    points: list[AccountRatioPoint] = []
    for row in rows:
        buy = float(row.get("buyRatio"))
        sell = float(row.get("sellRatio"))
        if not math.isfinite(buy) or not math.isfinite(sell) or buy < 0 or sell < 0:
            raise VenueError("Bybit account ratios must be finite and non-negative")
        if not math.isclose(buy + sell, 1.0, rel_tol=0.0, abs_tol=0.02):
            raise VenueError("Bybit buyRatio + sellRatio is outside the expected 1.0 tolerance")
        points.append(
            AccountRatioPoint(
                symbol=symbol,
                buy_ratio=buy,
                sell_ratio=sell,
                observed_at=_timestamp_ms(row.get("timestamp")),
                period=period,
                category=category,
            )
        )
    return sorted(points, key=lambda point: point.observed_at)


def orderbook_request(
    symbol: str, *, limit: int = 50, category: str = "linear"
) -> tuple[str, dict[str, Any]]:
    if limit not in {1, 25, 50, 100, 200, 500}:
        raise ValueError("orderbook limit must be one of 1, 25, 50, 100, 200, 500")
    return f"{BASE_URL}/v5/market/orderbook", {
        "category": category,
        "symbol": symbol,
        "limit": str(limit),
    }


def fetch_orderbook_result(
    symbol: str, *, limit: int = 50, category: str = "linear", get: HttpGet = http_get
) -> FetchResult:
    url, params = orderbook_request(symbol, limit=limit, category=category)
    return _fetch_result(url.removeprefix(BASE_URL), params, get=get)


def parse_orderbook(
    result: FetchResult, *, symbol: str, category: str = "linear", depth_levels: int = 20
) -> OrderbookSnapshot:
    if depth_levels < 1:
        raise ValueError("depth_levels must be positive")
    data = decode(result).get("result") or {}
    bids = [
        (_decimal(level[0], field="bid price"), _decimal(level[1], field="bid size"))
        for level in (data.get("b") or [])[:depth_levels]
    ]
    asks = [
        (_decimal(level[0], field="ask price"), _decimal(level[1], field="ask size"))
        for level in (data.get("a") or [])[:depth_levels]
    ]
    if not bids or not asks:
        raise VenueError("Bybit orderbook snapshot must contain bids and asks")
    best_bid = max(price for price, _ in bids)
    best_ask = min(price for price, _ in asks)
    if best_bid <= 0 or best_ask <= best_bid:
        raise VenueError("Bybit orderbook has invalid or crossed best prices")
    bid_depth = sum((size for _, size in bids), Decimal(0))
    ask_depth = sum((size for _, size in asks), Decimal(0))
    bid_notional = sum((price * size for price, size in bids), Decimal(0))
    ask_notional = sum((price * size for price, size in asks), Decimal(0))
    total_depth = bid_depth + ask_depth
    total_notional = bid_notional + ask_notional
    mid = (best_bid + best_ask) / Decimal(2)
    return OrderbookSnapshot(
        symbol=symbol,
        observed_at=_timestamp_ms(data.get("ts")),
        update_id=int(data.get("u", 0)),
        sequence=int(data["seq"]) if data.get("seq") is not None else None,
        best_bid=best_bid,
        best_ask=best_ask,
        bid_depth=bid_depth,
        ask_depth=ask_depth,
        bid_notional=bid_notional,
        ask_notional=ask_notional,
        imbalance=float((bid_depth - ask_depth) / total_depth) if total_depth > 0 else 0.0,
        notional_imbalance=(
            float((bid_notional - ask_notional) / total_notional) if total_notional > 0 else 0.0
        ),
        spread_bps=float((best_ask - best_bid) / mid * Decimal(10_000)),
        category=category,
    )


def recent_trades_request(
    symbol: str, *, limit: int = 1000, category: str = "linear"
) -> tuple[str, dict[str, Any]]:
    if not 1 <= limit <= 1000:
        raise ValueError("recent-trade limit must be in [1, 1000]")
    return f"{BASE_URL}/v5/market/recent-trade", {
        "category": category,
        "symbol": symbol,
        "limit": str(limit),
    }


def fetch_recent_trades_result(
    symbol: str, *, limit: int = 1000, category: str = "linear", get: HttpGet = http_get
) -> FetchResult:
    url, params = recent_trades_request(symbol, limit=limit, category=category)
    return _fetch_result(url.removeprefix(BASE_URL), params, get=get)


def parse_recent_trades(
    result: FetchResult, *, symbol: str, category: str = "linear"
) -> list[PublicTrade]:
    rows = decode(result).get("result", {}).get("list") or []
    trades: list[PublicTrade] = []
    for row in rows:
        side = str(row.get("side") or "")
        if side not in {"Buy", "Sell"}:
            raise VenueError(f"invalid Bybit trade side {side!r}")
        trade_id = str(row.get("execId") or "")
        if not trade_id:
            raise VenueError("Bybit public trade is missing execId")
        trades.append(
            PublicTrade(
                symbol=symbol,
                trade_id=trade_id,
                side=side,
                price=_decimal(row.get("price"), field="trade price"),
                size=_decimal(row.get("size"), field="trade size"),
                observed_at=_timestamp_ms(row.get("time")),
                category=category,
            )
        )
    return sorted(trades, key=lambda trade: trade.observed_at)


def aggregate_taker_flow(
    trades: list[PublicTrade], *, start_at: datetime, end_at: datetime
) -> TakerFlow:
    if start_at.tzinfo is None or end_at.tzinfo is None:
        raise ValueError("taker-flow window timestamps must be timezone-aware")
    start = start_at.astimezone(UTC)
    end = end_at.astimezone(UTC)
    if end <= start:
        raise ValueError("end_at must be after start_at")
    selected = [trade for trade in trades if start <= trade.observed_at <= end]
    buy_volume = sum((trade.size for trade in selected if trade.side == "Buy"), Decimal(0))
    sell_volume = sum((trade.size for trade in selected if trade.side == "Sell"), Decimal(0))
    buy_notional = sum(
        (trade.price * trade.size for trade in selected if trade.side == "Buy"), Decimal(0)
    )
    sell_notional = sum(
        (trade.price * trade.size for trade in selected if trade.side == "Sell"), Decimal(0)
    )
    symbol = selected[-1].symbol if selected else (trades[-1].symbol if trades else "")
    return TakerFlow(
        symbol=symbol,
        start_at=start,
        end_at=end,
        buy_volume=buy_volume,
        sell_volume=sell_volume,
        buy_notional=buy_notional,
        sell_notional=sell_notional,
        trade_count=len(selected),
    )


def parse_liquidation_message(
    payload: dict[str, Any], *, expected_symbol: str | None = None, category: str = "linear"
) -> list[LiquidationEvent]:
    """Parse Bybit V5 allLiquidation websocket messages without inferring position side."""
    topic = str(payload.get("topic") or "")
    if not topic.startswith("allLiquidation."):
        raise VenueError(f"unexpected Bybit liquidation topic {topic!r}")
    rows = payload.get("data") or []
    if not isinstance(rows, list):
        raise VenueError("Bybit liquidation message data must be a list")
    events: list[LiquidationEvent] = []
    for row in rows:
        symbol = str(row.get("s") or "")
        if expected_symbol is not None and symbol != expected_symbol:
            continue
        side = str(row.get("S") or "")
        if side not in {"Buy", "Sell"}:
            raise VenueError(f"invalid Bybit liquidation order side {side!r}")
        events.append(
            LiquidationEvent(
                symbol=symbol,
                order_side=side,
                price=_decimal(row.get("p"), field="liquidation price"),
                size=_decimal(row.get("v"), field="liquidation size"),
                observed_at=_timestamp_ms(row.get("T")),
                category=category,
            )
        )
    return sorted(events, key=lambda event: event.observed_at)


def to_observations(
    *,
    instrument_id: str,
    venue: str,
    open_interest: list[OpenInterestPoint],
    funding_rates: list[FundingRate],
    account_ratios: list[AccountRatioPoint],
    orderbook: OrderbookSnapshot | None,
    taker_flow: TakerFlow | None,
    liquidations: list[LiquidationEvent] | None = None,
    source_urls: dict[str, str] | None = None,
) -> list[DerivativeObservation]:
    """Convert provider models into point-in-time database observations."""
    urls = source_urls or {}
    out: list[DerivativeObservation] = []
    for point in open_interest:
        out.append(
            DerivativeObservation(
                instrument_id=instrument_id,
                venue=venue,
                category=point.category,
                kind="open_interest",
                observed_at=point.observed_at,
                value=float(point.open_interest),
                unit="contracts",
                payload={"open_interest": str(point.open_interest), "interval": point.interval},
                source_url=urls.get("open_interest"),
            )
        )
    for point in funding_rates:
        out.append(
            DerivativeObservation(
                instrument_id=instrument_id,
                venue=venue,
                category=str(getattr(point, "category", "linear")),
                kind="funding_rate",
                observed_at=point.funding_time,
                value=float(point.funding_rate),
                unit="rate_per_funding_interval",
                payload={"funding_rate": float(point.funding_rate)},
                source_url=urls.get("funding_rate"),
            )
        )
    for point in account_ratios:
        out.append(
            DerivativeObservation(
                instrument_id=instrument_id,
                venue=venue,
                category=point.category,
                kind="long_short_account_ratio",
                observed_at=point.observed_at,
                value=point.long_short_ratio,
                unit="long_accounts_per_short_account",
                payload={
                    "buy_ratio": point.buy_ratio,
                    "sell_ratio": point.sell_ratio,
                    "period": point.period,
                },
                source_url=urls.get("long_short_account_ratio"),
            )
        )
    if orderbook is not None:
        out.append(
            DerivativeObservation(
                instrument_id=instrument_id,
                venue=venue,
                category=orderbook.category,
                kind="orderbook_depth",
                observed_at=orderbook.observed_at,
                value=orderbook.imbalance,
                unit="normalized_size_imbalance",
                payload={
                    "best_bid": str(orderbook.best_bid),
                    "best_ask": str(orderbook.best_ask),
                    "bid_depth": str(orderbook.bid_depth),
                    "ask_depth": str(orderbook.ask_depth),
                    "bid_notional": str(orderbook.bid_notional),
                    "ask_notional": str(orderbook.ask_notional),
                    "size_imbalance": orderbook.imbalance,
                    "notional_imbalance": orderbook.notional_imbalance,
                    "spread_bps": orderbook.spread_bps,
                    "update_id": orderbook.update_id,
                    "sequence": orderbook.sequence,
                },
                source_url=urls.get("orderbook_depth"),
            )
        )
    if taker_flow is not None:
        out.append(
            DerivativeObservation(
                instrument_id=instrument_id,
                venue=venue,
                category=taker_flow.category,
                kind="taker_flow",
                observed_at=taker_flow.end_at,
                value=float(taker_flow.net_volume),
                unit="base_asset_volume",
                payload={
                    "start_at": taker_flow.start_at.isoformat(),
                    "end_at": taker_flow.end_at.isoformat(),
                    "buy_volume": str(taker_flow.buy_volume),
                    "sell_volume": str(taker_flow.sell_volume),
                    "net_volume": str(taker_flow.net_volume),
                    "buy_notional": str(taker_flow.buy_notional),
                    "sell_notional": str(taker_flow.sell_notional),
                    "buy_sell_ratio": taker_flow.buy_sell_ratio,
                    "trade_count": taker_flow.trade_count,
                },
                source_url=urls.get("taker_flow"),
            )
        )
    for event in liquidations or []:
        out.append(
            DerivativeObservation(
                instrument_id=instrument_id,
                venue=venue,
                category=event.category,
                kind="liquidation",
                observed_at=event.observed_at,
                value=float(event.size),
                unit="contracts",
                payload={
                    "order_side": event.order_side,
                    "price": str(event.price),
                    "size": str(event.size),
                },
                source_url=urls.get("liquidation"),
            )
        )
    return sorted(out, key=lambda item: (item.observed_at, item.kind))


def capture_for(result: FetchResult, *, fetched_at: datetime, dataset: str) -> dict[str, Any]:
    return {
        "url": full_url(result),
        "body": result.body,
        "fetched_at": fetched_at,
        "dataset": dataset,
    }
