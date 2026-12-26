"""Read gateway. Every read takes `as_of` and never returns data learned after it."""

from __future__ import annotations

from dataclasses import dataclass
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


class DataGateway:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def get_releases(
        self,
        *,
        kind: str,
        as_of: datetime,
        instrument_id: str | None = None,
        start: datetime | None = None,
    ) -> list[Release]:
        """Releases visible at `as_of`: published_at <= as_of and received_at <= as_of.

        A release published or received after `as_of` is invisible, so no agent can
        read macro or fundamental data before it was public. `instrument_id=None`
        selects market-wide releases (instrument_id IS NULL).
        """
        as_of_utc = to_utc(as_of)
        clauses = ["kind = :kind", "published_at <= :as_of", "received_at <= :as_of"]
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
            f"FROM market_data.releases WHERE {' AND '.join(clauses)} ORDER BY published_at ASC"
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
