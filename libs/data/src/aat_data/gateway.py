"""Read gateway. Every read takes `as_of` and never returns data learned after it."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import Engine, text

from aat_data.canonical import Bar, to_utc


@dataclass(frozen=True)
class Instrument:
    instrument_id: str
    symbol: str
    asset_class: str
    venue: str
    venue_symbol: str | None
    tick_size: Decimal
    lot_step: Decimal
    contract_size: Decimal
    min_notional: Decimal
    base_ccy: str | None
    quote_ccy: str | None


@dataclass(frozen=True)
class Release:
    """A persisted external release (macro series observation, SEC filing facts)."""

    release_id: str
    instrument_id: str | None
    kind: str
    published_at: datetime
    received_at: datetime
    source: str
    source_url: str | None
    payload: dict[str, Any]


@dataclass(frozen=True)
class NewsRecord:
    """One stored news item joined with its analysis (when analyzed)."""

    news_id: str
    source: str
    source_url: str | None
    title: str
    body: str | None
    published_at: datetime
    received_at: datetime
    trust_score: float
    importance: float | None
    instruments: list[str]
    topics: list[str]
    event_class: str | None
    sentiment: float | None
    impact_horizon: str | None
    contradictions: list[str]
    model_ref: str | None
    sentiment_confidence: float | None = None
    provider_item_id: str | None = None
    provider_version: str | None = None
    language: str | None = None
    content_type: str = "headline"
    provider_metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class EventImpact:
    event_class: str
    instrument_id: str
    horizon: str
    sample_size: int
    mean_return: float
    stdev_return: float
    hit_rate: float
    computed_at: datetime | None = None


@dataclass(frozen=True)
class FXRateObservation:
    """Historical FX close with both market and ingestion timestamps."""

    base_currency: str
    quote_currency: str
    rate: float
    timestamp: datetime
    received_at: datetime
    symbol: str
    venue: str


@dataclass(frozen=True)
class Spread:
    """One historical bid/ask/spread observation, visible at `as_of`."""

    spread_id: str | None
    instrument_id: str
    ts: datetime
    bid: Decimal | None
    ask: Decimal | None
    spread_bps: Decimal | None
    received_at: datetime
    source: str | None = None
    version: int | None = None


@dataclass(frozen=True)
class LiquidityObservation:
    """Point-in-time, source-attributed normalized liquidity observation."""

    observation_id: str
    instrument_id: str
    venue: str
    source: str
    methodology: str
    score: Decimal
    unit: str
    observed_at: datetime
    received_at: datetime
    source_version: int
    metadata: dict[str, Any]


@dataclass(frozen=True)
class DerivativeObservation:
    """One source-attributed derivatives observation visible at a point in time."""

    observation_id: str
    instrument_id: str
    venue: str
    source: str
    kind: str
    observed_at: datetime
    received_at: datetime
    value: Decimal | None
    unit: str
    side: str | None
    price: Decimal | None
    quantity: Decimal | None
    source_event_id: str | None
    source_version: int
    metadata: dict[str, Any]


@dataclass(frozen=True)
class OrderBookSnapshot:
    """Immutable point-in-time order-book snapshot with explicit depth metrics."""

    snapshot_id: str
    instrument_id: str
    venue: str
    source: str
    observed_at: datetime
    received_at: datetime
    update_id: int | None
    cross_sequence: int | None
    bids: list[list[str]]
    asks: list[list[str]]
    bid_depth_quote: Decimal
    ask_depth_quote: Decimal
    imbalance: Decimal
    spread_bps: Decimal | None
    source_version: int
    metadata: dict[str, Any]


@dataclass(frozen=True)
class InstrumentSpecification:
    """Versioned broker contract specification visible at a point in time."""

    spec_id: str
    instrument_id: str
    source: str
    effective_from: datetime
    effective_to: datetime | None
    observed_at: datetime
    received_at: datetime
    digits: int | None
    point: Decimal | None
    tick_size: Decimal
    tick_value_profit: Decimal | None
    tick_value_loss: Decimal | None
    volume_min: Decimal | None
    volume_max: Decimal | None
    volume_step: Decimal
    stops_level: int | None
    freeze_level: int | None
    trade_calc_mode: str | None
    base_currency: str | None
    profit_currency: str | None
    margin_currency: str | None
    contract_size: Decimal
    verified: bool
    raw_spec: dict[str, Any]


@dataclass(frozen=True)
class InstrumentTradingCosts:
    """Versioned broker commissions and financing; unknown values stay None."""

    cost_id: str
    instrument_id: str
    source: str
    effective_from: datetime
    effective_to: datetime | None
    observed_at: datetime
    received_at: datetime
    commission_value: Decimal | None
    commission_currency: str | None
    commission_basis: str | None
    commission_side: str | None
    swap_long: Decimal | None
    swap_short: Decimal | None
    swap_mode: str | None
    triple_swap_day: int | None
    verified: bool
    raw_costs: dict[str, Any]


class DataGateway:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def get_latest_releases(self, *, kind: str, as_of: datetime) -> list[Release]:
        """Newest release per instrument (kind with instrument_id set), visible at `as_of`."""
        as_of_utc = to_utc(as_of)
        sql = (
            "SELECT DISTINCT ON (instrument_id) release_id, instrument_id, kind, published_at, "
            "received_at, source, source_url, payload FROM market_data.releases "
            "WHERE kind = :kind AND instrument_id IS NOT NULL AND published_at <= :as_of "
            "AND received_at <= :as_of ORDER BY instrument_id, published_at DESC, received_at DESC"
        )
        with self._engine.connect() as conn:
            rows = conn.execute(text(sql), {"kind": kind, "as_of": as_of_utc}).mappings().all()
        return [
            Release(
                release_id=str(r["release_id"]),
                instrument_id=str(r["instrument_id"]),
                kind=str(r["kind"]),
                published_at=to_utc(r["published_at"]),
                received_at=to_utc(r["received_at"]),
                source=str(r["source"]),
                source_url=r["source_url"],
                payload=dict(r["payload"] or {}),
            )
            for r in rows
        ]

    def get_news(
        self,
        *,
        as_of: datetime,
        symbol: str | None = None,
        since: datetime | None = None,
        limit: int = 100,
    ) -> list[NewsRecord]:
        """News items visible at `as_of` (published and received before it), newest first.

        A news item published or received after `as_of` is invisible, so news agents
        can never read tomorrow's headlines. When `symbol` is given only items whose
        analysis lists that symbol are returned.
        """
        as_of_utc = to_utc(as_of)
        clauses = [
            "n.published_at <= :as_of",
            "n.received_at <= :as_of",
            "(n.superseded_by_news_id IS NULL OR NOT EXISTS ("
            "SELECT 1 FROM intel.news_items replacement "
            "WHERE replacement.news_id = n.superseded_by_news_id "
            "AND replacement.published_at <= :as_of "
            "AND replacement.received_at <= :as_of))",
        ]
        params: dict[str, Any] = {"as_of": as_of_utc, "limit": limit}
        if symbol is not None:
            clauses.append("a.instruments @> ARRAY[:sym]::text[]")
            params["sym"] = symbol
        if since is not None:
            clauses.append("n.published_at >= :since")
            params["since"] = to_utc(since)
        sql = (
            "SELECT n.news_id, n.source, n.source_url, n.title, n.body, n.published_at, "
            "n.received_at, n.trust_score, n.provider_item_id, n.provider_version, n.language, "
            "n.content_type, n.provider_metadata, a.importance, a.instruments, a.topics, a.event_class, "
            "a.sentiment, a.sentiment_confidence, a.impact_horizon, a.contradictions, a.model_ref "
            "FROM intel.news_items n LEFT JOIN intel.news_analysis a ON a.news_id = n.news_id "
            f"WHERE {' AND '.join(clauses)} ORDER BY n.published_at DESC LIMIT :limit"
        )
        with self._engine.connect() as conn:
            rows = conn.execute(text(sql), params).mappings().all()
        return [
            NewsRecord(
                news_id=str(r["news_id"]),
                source=str(r["source"]),
                source_url=r["source_url"],
                title=str(r["title"]),
                body=r["body"],
                published_at=to_utc(r["published_at"]),
                received_at=to_utc(r["received_at"]),
                trust_score=float(r["trust_score"]),
                importance=float(r["importance"]) if r["importance"] is not None else None,
                instruments=list(r["instruments"] or []),
                topics=list(r["topics"] or []),
                event_class=r["event_class"],
                sentiment=float(r["sentiment"]) if r["sentiment"] is not None else None,
                sentiment_confidence=(
                    float(r["sentiment_confidence"]) if r["sentiment_confidence"] is not None else None
                ),
                impact_horizon=r["impact_horizon"],
                contradictions=[str(c) for c in (r["contradictions"] or [])],
                model_ref=r["model_ref"],
                provider_item_id=r["provider_item_id"],
                provider_version=r["provider_version"],
                language=r["language"],
                content_type=str(r["content_type"]),
                provider_metadata=dict(r["provider_metadata"] or {}),
            )
            for r in rows
        ]

    def get_event_impact(
        self, *, event_class: str, instrument_id: str, horizon: str, as_of: datetime
    ) -> EventImpact | None:
        """Return the newest impact snapshot computed no later than the decision time."""
        as_of_utc = to_utc(as_of)
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    text(
                        "SELECT event_class, instrument_id, horizon, sample_size, mean_return, "
                        "stdev_return, hit_rate, computed_at FROM intel.event_impact_stats "
                        "WHERE event_class = :e AND instrument_id = :i AND horizon = :h "
                        "AND computed_at <= :as_of ORDER BY computed_at DESC LIMIT 1"
                    ),
                    {"e": event_class, "i": instrument_id, "h": horizon, "as_of": as_of_utc},
                )
                .mappings()
                .first()
            )
        if row is None:
            return None
        return EventImpact(
            event_class=str(row["event_class"]),
            instrument_id=str(row["instrument_id"]),
            horizon=str(row["horizon"]),
            sample_size=int(row["sample_size"]),
            mean_return=float(row["mean_return"]),
            stdev_return=float(row["stdev_return"]),
            hit_rate=float(row["hit_rate"]),
            computed_at=to_utc(row["computed_at"]),
        )

    def get_releases(
        self,
        *,
        kind: str,
        as_of: datetime,
        instrument_id: str | None = None,
        start: datetime | None = None,
    ) -> list[Release]:
        """Return point-in-time eligible releases visible at `as_of`.

        Both publication and receipt must be no later than `as_of`. Rows explicitly
        marked `usable_for_point_in_time=false` (for example, FRED observations with
        estimated rather than actual publication dates) are excluded. Date-only ALFRED
        vintages are additionally hidden until the next UTC day, including legacy rows
        whose stored `published_at` used vintage-date midnight.
        `instrument_id=None` selects market-wide releases.
        """
        as_of_utc = to_utc(as_of)
        clauses = [
            "kind = :kind",
            "published_at <= :as_of",
            "received_at <= :as_of",
            "COALESCE(payload->>'usable_for_point_in_time', 'true') <> 'false'",
            "(payload->>'publication_source' IS DISTINCT FROM 'alfred' OR "
            "((payload->>'vintage_date')::date + 1) <= CAST((:as_of AT TIME ZONE 'UTC') AS date))",
        ]
        params: dict[str, Any] = {"kind": kind, "as_of": as_of_utc}
        if instrument_id is None:
            clauses.append("instrument_id IS NULL")
        else:
            clauses.append("instrument_id = :i")
            params["i"] = instrument_id
        if start is not None:
            clauses.append("published_at >= :start")
            params["start"] = to_utc(start)
        sql = (
            "SELECT release_id, instrument_id, kind, published_at, received_at, source, source_url, payload "
            f"FROM market_data.releases WHERE {' AND '.join(clauses)} ORDER BY published_at ASC, received_at ASC, release_id ASC"
        )
        with self._engine.connect() as conn:
            rows = conn.execute(text(sql), params).mappings().all()
        return [
            Release(
                release_id=str(r["release_id"]),
                instrument_id=str(r["instrument_id"]) if r["instrument_id"] is not None else None,
                kind=str(r["kind"]),
                published_at=to_utc(r["published_at"]),
                received_at=to_utc(r["received_at"]),
                source=str(r["source"]),
                source_url=r["source_url"],
                payload=dict(r["payload"] or {}),
            )
            for r in rows
        ]

    def get_instrument(self, symbol: str, venue: str) -> Instrument | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    text(
                        "SELECT instrument_id, symbol, asset_class, venue, venue_symbol, tick_size, "
                        "lot_step, contract_size, min_notional, base_ccy, quote_ccy "
                        "FROM market_data.instruments WHERE symbol = :s AND venue = :v"
                    ),
                    {"s": symbol, "v": venue},
                )
                .mappings()
                .first()
            )
        if row is None:
            return None
        return self._to_instrument(row)

    @staticmethod
    def _to_instrument(row: Any) -> Instrument:
        return Instrument(
            instrument_id=str(row["instrument_id"]),
            symbol=row["symbol"],
            asset_class=row["asset_class"],
            venue=row["venue"],
            venue_symbol=row["venue_symbol"],
            tick_size=row["tick_size"],
            lot_step=row["lot_step"],
            contract_size=row["contract_size"],
            min_notional=row["min_notional"],
            base_ccy=row["base_ccy"],
            quote_ccy=row["quote_ccy"],
        )

    def list_instruments(self) -> list[Instrument]:
        """All seeded instruments ordered by symbol (used for cross-asset analysis)."""
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    text(
                        "SELECT instrument_id, symbol, asset_class, venue, venue_symbol, tick_size, "
                        "lot_step, contract_size, min_notional, base_ccy, quote_ccy "
                        "FROM market_data.instruments ORDER BY symbol"
                    )
                )
                .mappings()
                .all()
            )
        return [self._to_instrument(r) for r in rows]

    def get_instrument_specification(
        self, *, instrument_id: str, source: str, as_of: datetime
    ) -> InstrumentSpecification | None:
        """Return the newest effective broker specification known by as_of."""
        as_of_utc = to_utc(as_of)
        sql = (
            "SELECT * FROM market_data.instrument_specs "
            "WHERE instrument_id = :i AND lower(source) = :source "
            "AND effective_from <= :as_of AND (effective_to IS NULL OR effective_to > :as_of) "
            "AND received_at <= :as_of "
            "ORDER BY effective_from DESC, received_at DESC LIMIT 1"
        )
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    text(sql),
                    {"i": instrument_id, "source": source.strip().lower(), "as_of": as_of_utc},
                )
                .mappings()
                .first()
            )
        if row is None:
            return None
        return InstrumentSpecification(
            spec_id=str(row["spec_id"]),
            instrument_id=str(row["instrument_id"]),
            source=str(row["source"]),
            effective_from=to_utc(row["effective_from"]),
            effective_to=to_utc(row["effective_to"]) if row["effective_to"] is not None else None,
            observed_at=to_utc(row["observed_at"]),
            received_at=to_utc(row["received_at"]),
            digits=int(row["digits"]) if row["digits"] is not None else None,
            point=Decimal(str(row["point"])) if row["point"] is not None else None,
            tick_size=Decimal(str(row["tick_size"])),
            tick_value_profit=Decimal(str(row["tick_value_profit"]))
            if row["tick_value_profit"] is not None
            else None,
            tick_value_loss=Decimal(str(row["tick_value_loss"]))
            if row["tick_value_loss"] is not None
            else None,
            volume_min=Decimal(str(row["volume_min"])) if row["volume_min"] is not None else None,
            volume_max=Decimal(str(row["volume_max"])) if row["volume_max"] is not None else None,
            volume_step=Decimal(str(row["volume_step"])),
            stops_level=int(row["stops_level"]) if row["stops_level"] is not None else None,
            freeze_level=int(row["freeze_level"]) if row["freeze_level"] is not None else None,
            trade_calc_mode=row["trade_calc_mode"],
            base_currency=row["base_currency"],
            profit_currency=row["profit_currency"],
            margin_currency=row["margin_currency"],
            contract_size=Decimal(str(row["contract_size"])),
            verified=bool(row["verified"]),
            raw_spec=dict(row["raw_spec"] or {}),
        )

    def get_instrument_trading_costs(
        self, *, instrument_id: str, source: str, as_of: datetime
    ) -> InstrumentTradingCosts | None:
        """Return effective broker costs known by as_of; NULL means unknown."""
        as_of_utc = to_utc(as_of)
        sql = (
            "SELECT * FROM market_data.instrument_costs "
            "WHERE instrument_id = :i AND lower(source) = :source "
            "AND effective_from <= :as_of AND (effective_to IS NULL OR effective_to > :as_of) "
            "AND received_at <= :as_of "
            "ORDER BY effective_from DESC, received_at DESC LIMIT 1"
        )
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    text(sql),
                    {"i": instrument_id, "source": source.strip().lower(), "as_of": as_of_utc},
                )
                .mappings()
                .first()
            )
        if row is None:
            return None
        return InstrumentTradingCosts(
            cost_id=str(row["cost_id"]),
            instrument_id=str(row["instrument_id"]),
            source=str(row["source"]),
            effective_from=to_utc(row["effective_from"]),
            effective_to=to_utc(row["effective_to"]) if row["effective_to"] is not None else None,
            observed_at=to_utc(row["observed_at"]),
            received_at=to_utc(row["received_at"]),
            commission_value=Decimal(str(row["commission_value"]))
            if row["commission_value"] is not None
            else None,
            commission_currency=row["commission_currency"],
            commission_basis=row["commission_basis"],
            commission_side=row["commission_side"],
            swap_long=Decimal(str(row["swap_long"])) if row["swap_long"] is not None else None,
            swap_short=Decimal(str(row["swap_short"])) if row["swap_short"] is not None else None,
            swap_mode=row["swap_mode"],
            triple_swap_day=int(row["triple_swap_day"]) if row["triple_swap_day"] is not None else None,
            verified=bool(row["verified"]),
            raw_costs=dict(row["raw_costs"] or {}),
        )

    def get_fx_rate_observations(
        self,
        *,
        base_currency: str,
        quote_currency: str,
        timeframe: str,
        as_of: datetime,
        venue: str | None = None,
        start: datetime | None = None,
        end: datetime | None = None,
    ) -> list[FXRateObservation]:
        """Read point-in-time FX close observations for an exact currency pair.

        Historical OHLC candles are selected by market timestamp, not ingestion
        timestamp. Backfills are commonly imported long after the candle closed;
        their received_at therefore describes database ingestion, not when the
        historical market price became available. The strategy layer derives
        candle availability from timestamp + timeframe before using a rate.
        This method intentionally does not invert or cross pairs; conversion path
        selection belongs to the strategy layer and must remain deterministic.
        """
        base, quote = base_currency.strip().upper(), quote_currency.strip().upper()
        if not base or not quote or base == quote:
            raise ValueError("distinct base_currency and quote_currency are required")
        as_of_utc = to_utc(as_of)
        clauses = [
            "i.base_ccy = :base",
            "i.quote_ccy = :quote",
            "b.timeframe = :tf",
            "b.ts <= :as_of",
        ]
        params: dict[str, Any] = {
            "base": base,
            "quote": quote,
            "tf": timeframe,
            "as_of": as_of_utc,
        }
        if venue is not None:
            clauses.append("lower(i.venue) = :venue")
            params["venue"] = venue.strip().lower()
        if start is not None:
            clauses.append("b.ts >= :start")
            params["start"] = to_utc(start)
        if end is not None:
            clauses.append("b.ts <= :end")
            params["end"] = to_utc(end)
        sql = (
            "SELECT i.symbol, i.venue, b.close, b.ts, b.received_at "
            "FROM market_data.instruments i JOIN market_data.bars b "
            "ON b.instrument_id = i.instrument_id "
            f"WHERE {' AND '.join(clauses)} "
            "ORDER BY b.ts ASC, b.received_at ASC, i.symbol ASC"
        )
        with self._engine.connect() as conn:
            rows = conn.execute(text(sql), params).mappings().all()
        return [
            FXRateObservation(
                base_currency=base,
                quote_currency=quote,
                rate=float(row["close"]),
                timestamp=to_utc(row["ts"]),
                received_at=to_utc(row["received_at"]),
                symbol=str(row["symbol"]),
                venue=str(row["venue"]),
            )
            for row in rows
            if row["close"] is not None and float(row["close"]) > 0
        ]

    def latest_bar_ts(self, *, instrument_id: str, timeframe: str, as_of: datetime) -> datetime | None:
        """Close time of the newest bar visible at `as_of` (same visibility rule as get_bars)."""
        as_of_utc = to_utc(as_of)
        with self._engine.connect() as conn:
            value = conn.execute(
                text(
                    "SELECT max(ts) FROM market_data.bars "
                    "WHERE instrument_id = :i AND timeframe = :tf AND ts <= :as_of AND received_at <= :as_of"
                ),
                {"i": instrument_id, "tf": timeframe, "as_of": as_of_utc},
            ).scalar()
        return to_utc(value) if value is not None else None

    def get_bars(
        self,
        *,
        instrument_id: str,
        timeframe: str,
        as_of: datetime,
        start: datetime | None = None,
        end: datetime | None = None,
    ) -> list[Bar]:
        """Bars whose candle closed at or before `as_of` and were received at or before `as_of`.

        A bar that was not yet closed or not yet received at `as_of` is invisible,
        which makes look-ahead impossible through this gateway.
        """
        as_of_utc = to_utc(as_of)
        clauses = ["instrument_id = :i", "timeframe = :tf", "ts <= :as_of", "received_at <= :as_of"]
        params: dict[str, Any] = {"i": instrument_id, "tf": timeframe, "as_of": as_of_utc}
        if start is not None:
            clauses.append("ts >= :start")
            params["start"] = to_utc(start)
        if end is not None:
            clauses.append("ts <= :end")
            params["end"] = to_utc(end)
        sql = (
            "SELECT ts, open, high, low, close, volume FROM market_data.bars "
            f"WHERE {' AND '.join(clauses)} ORDER BY ts ASC"
        )
        with self._engine.connect() as conn:
            rows = conn.execute(text(sql), params).all()
        return [Bar(ts=to_utc(r[0]), open=r[1], high=r[2], low=r[3], close=r[4], volume=r[5]) for r in rows]

    def _spread_row_to_obj(self, row: Any) -> Spread:
        return Spread(
            spread_id=str(row["spread_id"]) if row.get("spread_id") is not None else None,
            instrument_id=str(row["instrument_id"]),
            ts=to_utc(row["ts"]),
            bid=Decimal(str(row["bid"])) if row.get("bid") is not None else None,
            ask=Decimal(str(row["ask"])) if row.get("ask") is not None else None,
            spread_bps=Decimal(str(row["spread_bps"])) if row.get("spread_bps") is not None else None,
            received_at=to_utc(row["received_at"]),
            source=str(row["source"]) if row.get("source") is not None else None,
            version=int(row["version"]) if row.get("version") is not None else None,
        )

    def get_liquidity_observation(
        self, *, instrument_id: str, venue: str, as_of: datetime
    ) -> LiquidityObservation | None:
        """Latest verified normalized liquidity observation visible at as_of.

        Both market observation and database receipt timestamps are bounded by
        as_of. Unverified, stale-by-future, or differently normalized records
        are never silently substituted.
        """
        as_of_utc = to_utc(as_of)
        sql = (
            "SELECT observation_id, instrument_id, venue, source, methodology, score, unit, "
            "observed_at, received_at, source_version, metadata "
            "FROM market_data.liquidity_observations "
            "WHERE instrument_id = :i AND lower(venue) = :venue "
            "AND unit = 'normalized_score_0_1' AND verified = TRUE "
            "AND observed_at <= :as_of AND received_at <= :as_of "
            "ORDER BY observed_at DESC, received_at DESC LIMIT 1"
        )
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    text(sql),
                    {"i": instrument_id, "venue": venue.strip().lower(), "as_of": as_of_utc},
                )
                .mappings()
                .first()
            )
        if row is None:
            return None
        return LiquidityObservation(
            observation_id=str(row["observation_id"]),
            instrument_id=str(row["instrument_id"]),
            venue=str(row["venue"]),
            source=str(row["source"]),
            methodology=str(row["methodology"]),
            score=Decimal(str(row["score"])),
            unit=str(row["unit"]),
            observed_at=to_utc(row["observed_at"]),
            received_at=to_utc(row["received_at"]),
            source_version=int(row["source_version"]),
            metadata=dict(row["metadata"] or {}),
        )

    def get_spread(self, *, instrument_id: str, as_of: datetime) -> Spread | None:
        """Latest spread observation visible at `as_of` (ts <= as_of, received_at <= as_of)."""
        as_of_utc = to_utc(as_of)
        sql = (
            "SELECT spread_id, instrument_id, ts, bid, ask, spread_bps, received_at, source, version "
            "FROM market_data.spreads "
            "WHERE instrument_id = :i AND ts <= :as_of AND received_at <= :as_of "
            "ORDER BY ts DESC, received_at DESC LIMIT 1"
        )
        with self._engine.connect() as conn:
            row = conn.execute(text(sql), {"i": instrument_id, "as_of": as_of_utc}).mappings().first()
        if row is None:
            return None
        return self._spread_row_to_obj(row)

    def get_spreads(
        self,
        *,
        instrument_id: str,
        as_of: datetime,
        start: datetime | None = None,
        end: datetime | None = None,
    ) -> list[Spread]:
        """All spread observations visible at `as_of`, optionally bounded by ts range."""
        as_of_utc = to_utc(as_of)
        clauses = ["instrument_id = :i", "ts <= :as_of", "received_at <= :as_of"]
        params: dict[str, Any] = {"i": instrument_id, "as_of": as_of_utc}
        if start is not None:
            clauses.append("ts >= :start")
            params["start"] = to_utc(start)
        if end is not None:
            clauses.append("ts <= :end")
            params["end"] = to_utc(end)
        sql = (
            "SELECT spread_id, instrument_id, ts, bid, ask, spread_bps, received_at, source, version "
            f"FROM market_data.spreads WHERE {' AND '.join(clauses)} ORDER BY ts ASC, received_at ASC"
        )
        with self._engine.connect() as conn:
            rows = conn.execute(text(sql), params).mappings().all()
        return [self._spread_row_to_obj(r) for r in rows]

    # Aliases for historical-spread retrieval (no future data).
    def historical_spread(self, *, instrument_id: str, as_of: datetime) -> Spread | None:
        return self.get_spread(instrument_id=instrument_id, as_of=as_of)

    def get_historical_spread(self, *, instrument_id: str, as_of: datetime) -> Spread | None:
        return self.get_spread(instrument_id=instrument_id, as_of=as_of)

    def spread_as_of(self, *, instrument_id: str, as_of: datetime) -> Spread | None:
        return self.get_spread(instrument_id=instrument_id, as_of=as_of)

    def get_spread_history(
        self,
        *,
        instrument_id: str,
        as_of: datetime,
        start: datetime | None = None,
        end: datetime | None = None,
    ) -> list[Spread]:
        return self.get_spreads(instrument_id=instrument_id, as_of=as_of, start=start, end=end)

    def get_derivative_observations(
        self,
        *,
        instrument_id: str,
        venue: str,
        as_of: datetime,
        kind: str | None = None,
        start: datetime | None = None,
        end: datetime | None = None,
        limit: int = 1000,
    ) -> list[DerivativeObservation]:
        """Return point-in-time derivatives observations; both market and receipt time are bounded."""
        if limit < 1:
            raise ValueError("limit must be positive")
        as_of_utc = to_utc(as_of)
        clauses = [
            "instrument_id = :instrument",
            "lower(venue) = :venue",
            "observed_at <= :as_of",
            "received_at <= :as_of",
        ]
        params: dict[str, Any] = {
            "instrument": instrument_id,
            "venue": venue.strip().lower(),
            "as_of": as_of_utc,
            "limit": limit,
        }
        if kind is not None:
            clauses.append("kind = :kind")
            params["kind"] = kind
        if start is not None:
            clauses.append("observed_at >= :start")
            params["start"] = to_utc(start)
        if end is not None:
            clauses.append("observed_at <= :end")
            params["end"] = to_utc(end)
        sql = (
            "SELECT observation_id, instrument_id, venue, source, kind, observed_at, received_at, "
            "value, unit, side, price, quantity, source_event_id, source_version, metadata "
            "FROM market_data.derivatives_observations "
            f"WHERE {' AND '.join(clauses)} "
            "ORDER BY observed_at DESC, received_at DESC LIMIT :limit"
        )
        with self._engine.connect() as conn:
            rows = conn.execute(text(sql), params).mappings().all()
        return [
            DerivativeObservation(
                observation_id=str(row["observation_id"]),
                instrument_id=str(row["instrument_id"]),
                venue=str(row["venue"]),
                source=str(row["source"]),
                kind=str(row["kind"]),
                observed_at=to_utc(row["observed_at"]),
                received_at=to_utc(row["received_at"]),
                value=Decimal(str(row["value"])) if row["value"] is not None else None,
                unit=str(row["unit"]),
                side=row["side"],
                price=Decimal(str(row["price"])) if row["price"] is not None else None,
                quantity=Decimal(str(row["quantity"])) if row["quantity"] is not None else None,
                source_event_id=row["source_event_id"],
                source_version=int(row["source_version"]),
                metadata=dict(row["metadata"] or {}),
            )
            for row in rows
        ]

    def get_order_book_snapshot(
        self,
        *,
        instrument_id: str,
        venue: str,
        as_of: datetime,
        max_age_seconds: int | None = None,
    ) -> OrderBookSnapshot | None:
        """Latest visible order-book snapshot; optionally reject snapshots older than max_age_seconds."""
        if max_age_seconds is not None and max_age_seconds < 0:
            raise ValueError("max_age_seconds must be non-negative")
        as_of_utc = to_utc(as_of)
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    text(
                        "SELECT snapshot_id, instrument_id, venue, source, observed_at, received_at, "
                        "update_id, cross_sequence, bids, asks, bid_depth_quote, ask_depth_quote, "
                        "imbalance, spread_bps, source_version, metadata "
                        "FROM market_data.order_book_snapshots "
                        "WHERE instrument_id = :instrument AND lower(venue) = :venue "
                        "AND observed_at <= :as_of AND received_at <= :as_of "
                        "ORDER BY observed_at DESC, received_at DESC LIMIT 1"
                    ),
                    {
                        "instrument": instrument_id,
                        "venue": venue.strip().lower(),
                        "as_of": as_of_utc,
                    },
                )
                .mappings()
                .first()
            )
        if row is None:
            return None
        observed_at = to_utc(row["observed_at"])
        if max_age_seconds is not None and (as_of_utc - observed_at).total_seconds() > max_age_seconds:
            return None
        return OrderBookSnapshot(
            snapshot_id=str(row["snapshot_id"]),
            instrument_id=str(row["instrument_id"]),
            venue=str(row["venue"]),
            source=str(row["source"]),
            observed_at=observed_at,
            received_at=to_utc(row["received_at"]),
            update_id=int(row["update_id"]) if row["update_id"] is not None else None,
            cross_sequence=int(row["cross_sequence"]) if row["cross_sequence"] is not None else None,
            bids=[[str(level[0]), str(level[1])] for level in row["bids"]],
            asks=[[str(level[0]), str(level[1])] for level in row["asks"]],
            bid_depth_quote=Decimal(str(row["bid_depth_quote"])),
            ask_depth_quote=Decimal(str(row["ask_depth_quote"])),
            imbalance=Decimal(str(row["imbalance"])),
            spread_bps=Decimal(str(row["spread_bps"])) if row["spread_bps"] is not None else None,
            source_version=int(row["source_version"]),
            metadata=dict(row["metadata"] or {}),
        )
