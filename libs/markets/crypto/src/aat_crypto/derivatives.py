"""Bybit V5 derivatives and order-book market-data contracts.

All functions are pure parsers or explicit HTTP request builders. Nothing in this
module connects to a venue or retrieves data unless a caller invokes a fetch
function with an HTTP getter. Liquidations use the documented public WebSocket
message contract and are parsed separately from REST history.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from aat_data.canonical import to_utc
from aat_data.ingest import DerivativeObservationCapture, OrderBookCapture

from aat_crypto.bybit import BASE_URL, FetchResult, HttpGet, VenueError, http_get

DERIVATIVES_CATEGORIES = ("linear", "inverse")
DERIVATIVES_INTERVALS = ("5min", "15min", "30min", "1h", "4h", "1d")
MAX_OPEN_INTEREST_LIMIT = 200
MAX_ACCOUNT_RATIO_LIMIT = 500
MAX_ORDERBOOK_LIMIT = 1000
MAX_RECENT_TRADE_LIMIT = 1000
ORDERBOOK_CATEGORIES = ("spot", "linear", "inverse")


def _decimal(value: Any, *, field: str, positive: bool = False) -> Decimal:
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise VenueError(f"invalid Bybit {field}: {value!r}") from exc
    if not result.is_finite() or (positive and result <= 0):
        raise VenueError(f"invalid Bybit {field}: {value!r}")
    return result


def _timestamp_ms(value: Any, *, field: str) -> datetime:
    try:
        millis = int(value)
        if millis <= 0:
            raise ValueError
        return datetime.fromtimestamp(millis / 1000, tz=UTC)
    except (TypeError, ValueError, OverflowError, OSError) as exc:
        raise VenueError(f"invalid Bybit {field} timestamp: {value!r}") from exc


def _result(payload: Mapping[str, Any]) -> Mapping[str, Any]:
    if payload.get("retCode") != 0:
        raise VenueError(f"bybit error {payload.get('retCode')}: {payload.get('retMsg')}")
    result = payload.get("result")
    if not isinstance(result, Mapping):
        raise VenueError("Bybit response has no result object")
    return result


def _fetch(
    path: str,
    params: dict[str, Any],
    *,
    get: HttpGet,
) -> FetchResult:
    url = f"{BASE_URL}{path}"
    status, body = get(url, params)
    if status != 200:
        raise VenueError(f"bybit HTTP {status} for {path}")
    payload = json.loads(body)
    if not isinstance(payload, Mapping):
        raise VenueError(f"Bybit response for {path} is not an object")
    _result(payload)
    return FetchResult(url=url, params=params, status_code=status, body=body)


def fetch_open_interest(
    symbol: str,
    *,
    category: str,
    interval: str,
    limit: int = 200,
    start_ms: int | None = None,
    end_ms: int | None = None,
    cursor: str | None = None,
    get: HttpGet = http_get,
) -> FetchResult:
    """Build and execute one official V5 open-interest history request."""
    if category not in ("linear", "inverse"):
        raise ValueError("open-interest category must be linear or inverse")
    if interval not in DERIVATIVES_INTERVALS:
        raise ValueError(f"unsupported open-interest interval {interval!r}")
    if not 1 <= limit <= MAX_OPEN_INTEREST_LIMIT:
        raise ValueError(f"open-interest limit must be in [1, {MAX_OPEN_INTEREST_LIMIT}]")
    params: dict[str, Any] = {
        "category": category,
        "symbol": symbol.upper(),
        "intervalTime": interval,
        "limit": str(limit),
    }
    if start_ms is not None:
        params["startTime"] = str(start_ms)
    if end_ms is not None:
        params["endTime"] = str(end_ms)
    if cursor:
        params["cursor"] = cursor
    return _fetch("/v5/market/open-interest", params, get=get)


def parse_open_interest(
    payload: Mapping[str, Any],
    *,
    unit: str,
) -> list[DerivativeObservationCapture]:
    """Parse open-interest points; unit is explicit because linear/inverse units differ."""
    if not unit.strip():
        raise ValueError("open-interest unit must be explicitly supplied")
    result = _result(payload)
    rows = result.get("list") or []
    if not isinstance(rows, list):
        raise VenueError("Bybit open-interest list is not an array")
    observations: list[DerivativeObservationCapture] = []
    for row in rows:
        if not isinstance(row, Mapping):
            raise VenueError("Bybit open-interest row is not an object")
        observations.append(
            DerivativeObservationCapture(
                kind="open_interest",
                observed_at=_timestamp_ms(row.get("timestamp"), field="open-interest"),
                value=_decimal(row.get("openInterest"), field="open-interest", positive=True),
                unit=unit,
                metadata={
                    "symbol": result.get("symbol"),
                    "category": result.get("category"),
                    "single_open_interest": str(row.get("singleOpenInterest", "")) or None,
                },
            )
        )
    return observations


def fetch_long_short_ratio(
    symbol: str,
    *,
    category: str,
    period: str,
    limit: int = 500,
    start_ms: int | None = None,
    end_ms: int | None = None,
    cursor: str | None = None,
    get: HttpGet = http_get,
) -> FetchResult:
    """Fetch account long/short ratios from Bybit V5."""
    if category not in DERIVATIVES_CATEGORIES:
        raise ValueError("account-ratio category must be linear or inverse")
    if period not in DERIVATIVES_INTERVALS:
        raise ValueError(f"unsupported account-ratio period {period!r}")
    if not 1 <= limit <= MAX_ACCOUNT_RATIO_LIMIT:
        raise ValueError(f"account-ratio limit must be in [1, {MAX_ACCOUNT_RATIO_LIMIT}]")
    params: dict[str, Any] = {
        "category": category,
        "symbol": symbol.upper(),
        "period": period,
        "limit": str(limit),
    }
    if start_ms is not None:
        params["startTime"] = str(start_ms)
    if end_ms is not None:
        params["endTime"] = str(end_ms)
    if cursor:
        params["cursor"] = cursor
    return _fetch("/v5/market/account-ratio", params, get=get)


def parse_long_short_ratio(payload: Mapping[str, Any]) -> list[DerivativeObservationCapture]:
    """Parse Bybit holder ratios as long-account / short-account, preserving raw shares."""
    result = _result(payload)
    rows = result.get("list") or []
    if not isinstance(rows, list):
        raise VenueError("Bybit account-ratio list is not an array")
    observations: list[DerivativeObservationCapture] = []
    for row in rows:
        if not isinstance(row, Mapping):
            raise VenueError("Bybit account-ratio row is not an object")
        buy = _decimal(row.get("buyRatio"), field="buyRatio")
        sell = _decimal(row.get("sellRatio"), field="sellRatio")
        if not (Decimal("0") <= buy <= Decimal("1") and Decimal("0") <= sell <= Decimal("1")):
            raise VenueError("Bybit account ratios must be between zero and one")
        ratio = buy / sell if sell > 0 else None
        observations.append(
            DerivativeObservationCapture(
                kind="long_short_ratio",
                observed_at=_timestamp_ms(row.get("timestamp"), field="account-ratio"),
                value=ratio,
                unit="long_accounts_per_short_account",
                metadata={
                    "symbol": row.get("symbol") or result.get("symbol"),
                    "buy_ratio": str(buy),
                    "sell_ratio": str(sell),
                    "period": result.get("period"),
                },
            )
        )
    return observations


def fetch_funding_history(
    symbol: str,
    *,
    category: str,
    limit: int = 200,
    start_ms: int | None = None,
    end_ms: int | None = None,
    get: HttpGet = http_get,
) -> FetchResult:
    """Fetch raw Bybit V5 funding history for a linear or inverse perpetual."""
    if category not in DERIVATIVES_CATEGORIES:
        raise ValueError("funding category must be linear or inverse")
    if not 1 <= limit <= 200:
        raise ValueError("funding limit must be in [1, 200]")
    params: dict[str, Any] = {
        "category": category,
        "symbol": symbol.upper(),
        "limit": str(limit),
    }
    if start_ms is not None:
        params["startTime"] = str(start_ms)
    if end_ms is not None:
        params["endTime"] = str(end_ms)
    return _fetch("/v5/market/funding/history", params, get=get)


def parse_funding_history(payload: Mapping[str, Any]) -> list[DerivativeObservationCapture]:
    """Parse funding rates while retaining their exact exchange timestamp."""
    result = _result(payload)
    rows = result.get("list") or []
    if not isinstance(rows, list):
        raise VenueError("Bybit funding history list is not an array")
    observations: list[DerivativeObservationCapture] = []
    for row in rows:
        if not isinstance(row, Mapping):
            raise VenueError("Bybit funding history row is not an object")
        observations.append(
            DerivativeObservationCapture(
                kind="funding_rate",
                observed_at=_timestamp_ms(row.get("fundingRateTimestamp"), field="funding-rate"),
                value=_decimal(row.get("fundingRate"), field="funding rate"),
                unit="rate",
                metadata={
                    "symbol": row.get("symbol") or result.get("symbol"),
                    "category": result.get("category"),
                },
            )
        )
    return observations




def fetch_recent_trades(
    symbol: str,
    *,
    category: str,
    limit: int = 500,
    get: HttpGet = http_get,
) -> FetchResult:
    """Fetch the latest public trades; Bybit documents side as the taker side."""
    if category not in DERIVATIVES_CATEGORIES:
        raise ValueError("recent-trade category must be linear or inverse")
    if not 1 <= limit <= MAX_RECENT_TRADE_LIMIT:
        raise ValueError(f"recent-trade limit must be in [1, {MAX_RECENT_TRADE_LIMIT}]")
    return _fetch(
        "/v5/market/recent-trade",
        {"category": category, "symbol": symbol.upper(), "limit": str(limit)},
        get=get,
    )


def parse_recent_taker_flow(
    payload: Mapping[str, Any],
    *,
    quantity_unit: str,
    limit: int = 500,
) -> list[DerivativeObservationCapture]:
    """Aggregate one latest-trades page into a taker-side imbalance observation.

    The endpoint has no start/end time parameters. This is deliberately stored
    as a sample, not represented as a fixed-duration volume bar. Quantity units
    are caller-supplied because the parser does not infer contract units.
    """
    if not quantity_unit.strip():
        raise ValueError("taker-flow quantity unit must be explicitly supplied")
    if not 1 <= limit <= MAX_RECENT_TRADE_LIMIT:
        raise ValueError(f"recent-trade limit must be in [1, {MAX_RECENT_TRADE_LIMIT}]")

    result = _result(payload)
    category = str(result.get("category") or "").strip().lower()
    if category not in DERIVATIVES_CATEGORIES:
        raise VenueError("Bybit recent-trade response must identify linear or inverse category")
    rows = result.get("list") or []
    if not isinstance(rows, list):
        raise VenueError("Bybit recent-trade list is not an array")
    if len(rows) > limit:
        raise VenueError("Bybit recent-trade response exceeds the requested sample limit")
    if not rows:
        return []

    symbol: str | None = None
    seen_ids: set[str] = set()
    buy_volume = Decimal("0")
    sell_volume = Decimal("0")
    buy_count = 0
    sell_count = 0
    timestamps: list[datetime] = []
    for row in rows:
        if not isinstance(row, Mapping):
            raise VenueError("Bybit recent-trade row is not an object")
        exec_id = str(row.get("execId") or "").strip()
        if not exec_id or exec_id in seen_ids:
            raise VenueError("Bybit recent-trade execution IDs must be present and unique")
        seen_ids.add(exec_id)
        row_symbol = str(row.get("symbol") or result.get("symbol") or "").strip().upper()
        if not row_symbol:
            raise VenueError("Bybit recent-trade row has no symbol")
        if symbol is None:
            symbol = row_symbol
        elif row_symbol != symbol:
            raise VenueError("Bybit recent-trade sample contains multiple symbols")
        side = str(row.get("side") or "")
        size = _decimal(row.get("size"), field="recent-trade size", positive=True)
        timestamp = _timestamp_ms(row.get("time"), field="recent-trade")
        if side == "Buy":
            buy_volume += size
            buy_count += 1
        elif side == "Sell":
            sell_volume += size
            sell_count += 1
        else:
            raise VenueError(f"invalid Bybit recent-trade taker side {side!r}")
        timestamps.append(timestamp)

    total_volume = buy_volume + sell_volume
    if total_volume <= 0 or symbol is None:
        raise VenueError("Bybit recent-trade sample has no positive taker volume")
    ordered_ids = "|".join(sorted(seen_ids))
    sample_hash = hashlib.sha256(
        f"{category}|{symbol}|{quantity_unit}|{ordered_ids}".encode("utf-8")
    ).hexdigest()
    sample_start = min(timestamps)
    sample_end = max(timestamps)
    imbalance = (buy_volume - sell_volume) / total_volume
    return [
        DerivativeObservationCapture(
            kind="taker_flow_imbalance",
            observed_at=sample_end,
            value=imbalance,
            unit="fraction_of_sample_taker_volume",
            source_event_id=f"bybit_taker_sample:{sample_hash}",
            metadata={
                "category": category,
                "symbol": symbol,
                "quantity_unit": quantity_unit,
                "buy_volume": str(buy_volume),
                "sell_volume": str(sell_volume),
                "total_volume": str(total_volume),
                "trade_count": len(rows),
                "buy_trade_count": buy_count,
                "sell_trade_count": sell_count,
                "sample_start_at": sample_start.isoformat(),
                "sample_end_at": sample_end.isoformat(),
                "sample_limit": limit,
                "sample_truncated": len(rows) >= limit,
                "sample_type": "latest_public_trade_page",
                "fixed_time_window": False,
                "side_semantics": "Bybit documents side as taker side",
                "execution_ids_sha256": sample_hash,
            },
        )
    ]


def fetch_orderbook_snapshot(
    symbol: str,
    *,
    category: str,
    limit: int = 200,
    get: HttpGet = http_get,
) -> FetchResult:
    """Fetch one V5 order-book snapshot; this is not a historical depth endpoint."""
    if category not in ORDERBOOK_CATEGORIES:
        raise ValueError(f"unsupported order-book category {category!r}")
    if not 1 <= limit <= MAX_ORDERBOOK_LIMIT:
        raise ValueError(f"order-book depth must be in [1, {MAX_ORDERBOOK_LIMIT}]")
    return _fetch(
        "/v5/market/orderbook",
        {"category": category, "symbol": symbol.upper(), "limit": str(limit)},
        get=get,
    )


def parse_orderbook_snapshot(payload: Mapping[str, Any], *, category: str) -> OrderBookCapture:
    """Normalize a REST or WebSocket order-book snapshot and compute quote-depth metrics."""
    if category not in ORDERBOOK_CATEGORIES:
        raise ValueError(f"unsupported order-book category {category!r}")
    result = _result(payload) if "retCode" in payload else payload.get("data", payload)
    if not isinstance(result, Mapping):
        raise VenueError("Bybit order-book data is not an object")
    raw_bids = result.get("b") or result.get("bids") or []
    raw_asks = result.get("a") or result.get("asks") or []
    if not isinstance(raw_bids, list) or not isinstance(raw_asks, list) or not raw_bids or not raw_asks:
        raise VenueError("Bybit order-book snapshot must contain bids and asks")
    bids = [
        (
            _decimal(level[0], field="bid price", positive=True),
            _decimal(level[1], field="bid size", positive=True),
        )
        for level in raw_bids
        if isinstance(level, (list, tuple)) and len(level) >= 2
    ]
    asks = [
        (
            _decimal(level[0], field="ask price", positive=True),
            _decimal(level[1], field="ask size", positive=True),
        )
        for level in raw_asks
        if isinstance(level, (list, tuple)) and len(level) >= 2
    ]
    if not bids or not asks:
        raise VenueError("Bybit order-book snapshot contains no valid levels")
    bids.sort(key=lambda level: level[0], reverse=True)
    asks.sort(key=lambda level: level[0])
    best_bid, best_ask = bids[0][0], asks[0][0]
    if best_bid >= best_ask:
        raise VenueError("Bybit order-book snapshot is crossed or locked")
    if category == "inverse":
        bid_depth = sum((size for _, size in bids), Decimal("0"))
        ask_depth = sum((size for _, size in asks), Decimal("0"))
        depth_unit = "inverse_contract_quote_value"
    else:
        bid_depth = sum((price * size for price, size in bids), Decimal("0"))
        ask_depth = sum((price * size for price, size in asks), Decimal("0"))
        depth_unit = "quote_notional"
    total_depth = bid_depth + ask_depth
    imbalance = (bid_depth - ask_depth) / total_depth if total_depth > 0 else Decimal("0")
    midpoint = (best_bid + best_ask) / Decimal("2")
    spread_bps = ((best_ask - best_bid) / midpoint) * Decimal("10000")
    timestamp_value = result.get("cts") or result.get("ts") or payload.get("ts") or payload.get("time")
    if timestamp_value is None:
        raise VenueError("Bybit order-book snapshot has no exchange timestamp")
    return OrderBookCapture(
        observed_at=_timestamp_ms(timestamp_value, field="order-book"),
        bids=bids,
        asks=asks,
        bid_depth_quote=bid_depth,
        ask_depth_quote=ask_depth,
        imbalance=imbalance,
        spread_bps=spread_bps,
        update_id=int(result["u"]) if result.get("u") is not None else None,
        cross_sequence=int(result["seq"]) if result.get("seq") is not None else None,
        metadata={
            "symbol": result.get("s") or result.get("symbol"),
            "timestamp_field": (
                "cts"
                if result.get("cts") is not None
                else "ts"
                if result.get("ts") is not None
                else "envelope"
            ),
            "depth_levels": min(len(bids), len(asks)),
            "depth_unit": depth_unit,
            "category": category,
        },
    )


def liquidation_subscription(symbol: str) -> dict[str, Any]:
    """Return the public Bybit V5 liquidation subscription payload."""
    if not symbol.strip():
        raise ValueError("symbol is required")
    return {"op": "subscribe", "args": [f"allLiquidation.{symbol.upper()}"]}


def parse_liquidation_message(
    payload: Mapping[str, Any], *, quantity_unit: str
) -> list[DerivativeObservationCapture]:
    """Parse the documented allLiquidation.{symbol} WebSocket message."""
    if not quantity_unit.strip():
        raise ValueError("liquidation quantity unit must be explicitly supplied")
    topic = str(payload.get("topic") or "")
    if not topic.startswith("allLiquidation."):
        raise VenueError("Bybit message is not an allLiquidation stream event")
    row = payload.get("data")
    rows = row if isinstance(row, list) else [row]
    observations: list[DerivativeObservationCapture] = []
    for item in rows:
        if not isinstance(item, Mapping):
            raise VenueError("Bybit liquidation message data is not an object")
        symbol = str(item.get("s") or topic.removeprefix("allLiquidation.")).upper()
        side = str(item.get("S") or "")
        if side not in ("Buy", "Sell"):
            raise VenueError(f"invalid Bybit liquidation side {side!r}")
        price = _decimal(item.get("p"), field="liquidation price", positive=True)
        quantity = _decimal(item.get("v"), field="liquidation size", positive=True)
        timestamp = _timestamp_ms(item.get("T") or payload.get("ts"), field="liquidation")
        event_key = "|".join((symbol, side, timestamp.isoformat(), str(price), str(quantity)))
        event_id = hashlib.sha256(event_key.encode("utf-8")).hexdigest()
        observations.append(
            DerivativeObservationCapture(
                kind="liquidation",
                observed_at=timestamp,
                unit=quantity_unit,
                side=side,
                price=price,
                quantity=quantity,
                source_event_id=event_id,
                metadata={
                    "symbol": symbol,
                    "position_side": side,
                    "bankruptcy_price": str(price),
                    "quantity_unit": quantity_unit,
                },
            )
        )
    return observations


def funding_observations(
    rates: list[Any],
) -> list[DerivativeObservationCapture]:
    """Convert already-parsed Bybit funding records into normalized ingest rows."""
    return [
        DerivativeObservationCapture(
            kind="funding_rate",
            observed_at=to_utc(rate.funding_time),
            value=_decimal(rate.funding_rate, field="funding rate"),
            unit="rate",
            metadata={"symbol": rate.symbol, "category": rate.category},
        )
        for rate in rates
    ]
