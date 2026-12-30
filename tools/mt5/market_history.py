"""Read-only Forexer MT5 history export and local market-data inventory.

The exporter reads closed OHLCV bars from the already logged-in MT5 terminal
and appends them to the dedicated Forexer instrument IDs. It never writes to
Yahoo instruments or bars and never submits or changes trading orders.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
import time
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

from aat_core.db.session import make_engine
from aat_data.canonical import Bar, to_utc
from aat_data.ingest import RawCapture, ingest_bars
from sqlalchemy import text

VENUE = "forexer"
SOURCE = "forexer_mt5_history"
SYMBOLS = {
    "EURUSD": "EUR-USD",
    "GBPUSD": "GBP-USD",
    "USDJPY": "USD-JPY",
    "XAUUSD": "XAU-USD",
}
TIMEFRAMES: dict[str, tuple[str, int]] = {
    "1m": ("TIMEFRAME_M1", 60),
    "5m": ("TIMEFRAME_M5", 300),
    "15m": ("TIMEFRAME_M15", 900),
    "30m": ("TIMEFRAME_M30", 1800),
    "1h": ("TIMEFRAME_H1", 3600),
    "4h": ("TIMEFRAME_H4", 14400),
    "1d": ("TIMEFRAME_D1", 86400),
}


class HistoryExportError(RuntimeError):
    """Raised when MT5, database metadata, or returned history is unsafe."""


def parse_utc(value: str, *, field: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"{field} must be ISO date/time, e.g. 2010-01-01") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def normalize_rates(
    rates: Any,
    *,
    timeframe_seconds: int,
    start: datetime,
    end: datetime,
    received_at: datetime,
) -> list[Bar]:
    """Convert MT5 candle-open timestamps into canonical candle-close timestamps."""
    start_utc, end_utc, received_utc = to_utc(start), to_utc(end), to_utc(received_at)
    normalized: dict[datetime, Bar] = {}
    if rates is None:
        raise HistoryExportError("MT5 returned no rates object; inspect terminal error state")
    for rate in rates:
        try:
            open_epoch = int(rate["time"])
            open_at = datetime.fromtimestamp(open_epoch, tz=UTC)
            close_at = open_at + timedelta(seconds=timeframe_seconds)
            o = Decimal(str(float(rate["open"])))
            high = Decimal(str(float(rate["high"])))
            low = Decimal(str(float(rate["low"])))
            close = Decimal(str(float(rate["close"])))
            volume_raw = rate["tick_volume"]
            volume = Decimal(str(int(volume_raw))) if volume_raw is not None else None
        except (KeyError, TypeError, ValueError, OverflowError) as exc:
            raise HistoryExportError("MT5 rate is missing valid time/OHLC/tick_volume fields") from exc
        if open_at < start_utc or open_at >= end_utc or close_at > received_utc:
            continue
        numeric = (o, high, low, close)
        if not all(math.isfinite(float(value)) and value > 0 for value in numeric):
            continue
        if high < max(o, close) or low > min(o, close) or high < low:
            continue
        if volume is not None and volume < 0:
            continue
        normalized[close_at] = Bar(ts=close_at, open=o, high=high, low=low, close=close, volume=volume)
    return [normalized[ts] for ts in sorted(normalized)]


def validate_terminal(mt5: Any) -> None:
    terminal = mt5.terminal_info()
    account = mt5.account_info()
    if terminal is None or account is None:
        raise HistoryExportError(f"MT5 terminal/account unavailable: {mt5.last_error()}")
    t, a = terminal._asdict(), account._asdict()
    if t.get("connected") is not True:
        raise HistoryExportError("MT5 terminal is not connected")
    if t.get("company") != "Forexer Limited" or a.get("server") != "FOREXer-Server":
        raise HistoryExportError("connected terminal/account is not the expected Forexer server")
    if a.get("company") != "Forexer Limited" or a.get("currency") != "USD":
        raise HistoryExportError("history profile requires the Forexer USD account")
    if t.get("trade_allowed") is not False or a.get("trade_expert") is not False:
        raise HistoryExportError("refusing history export unless terminal algo trading is disabled")


def inventory(engine: Any) -> list[dict[str, Any]]:
    """Return exact stored coverage grouped by venue, symbol, timeframe and source."""
    sql = text(
        """
        SELECT i.venue, i.symbol, i.asset_class, b.timeframe, b.source,
               COUNT(*) AS bars, MIN(b.ts) AS first_bar, MAX(b.ts) AS last_bar,
               COUNT(*) FILTER (WHERE b.timeframe = '1m') AS m1_bars
        FROM market_data.bars b
        JOIN market_data.instruments i ON i.instrument_id = b.instrument_id
        GROUP BY i.venue, i.symbol, i.asset_class, b.timeframe, b.source
        ORDER BY i.venue, i.symbol, b.timeframe, b.source
        """
    )
    with engine.connect() as conn:
        rows = conn.execute(sql).mappings().all()
    return [
        {
            "venue": str(row["venue"]),
            "symbol": str(row["symbol"]),
            "asset_class": str(row["asset_class"]),
            "timeframe": str(row["timeframe"]),
            "source": str(row["source"]),
            "bars": int(row["bars"]),
            "first_bar": to_utc(row["first_bar"]).isoformat(),
            "last_bar": to_utc(row["last_bar"]).isoformat(),
        }
        for row in rows
    ]


def _resolve_instruments(engine: Any, symbols: list[str]) -> dict[str, str]:
    canonical = [SYMBOLS[symbol] for symbol in symbols]
    with engine.connect() as conn:
        rows = (
            conn.execute(
                text(
                    "SELECT symbol, instrument_id FROM market_data.instruments "
                    "WHERE lower(venue) = :venue AND symbol = ANY(:symbols)"
                ),
                {"venue": VENUE, "symbols": canonical},
            )
            .mappings()
            .all()
        )
    found = {str(row["symbol"]): str(row["instrument_id"]) for row in rows}
    missing = sorted(set(canonical) - set(found))
    if missing:
        raise HistoryExportError("missing imported Forexer instruments: " + ", ".join(missing))
    return {broker: found[symbol] for broker, symbol in ((s, SYMBOLS[s]) for s in symbols)}


def _raw_rate(rate: Any) -> dict[str, int | float | None]:
    raw: dict[str, int | float | None] = {"time": int(rate["time"])}
    for key in ("open", "high", "low", "close"):
        value = float(rate[key])
        raw[key] = value if math.isfinite(value) else None
    for key, output_key in (
        ("tick_volume", "tick_volume"),
        ("spread", "spread_points"),
        ("real_volume", "real_volume"),
    ):
        raw[output_key] = int(rate[key])
    return raw


def export_history(
    mt5: Any,
    engine: Any,
    *,
    start: datetime,
    end: datetime,
    symbols: list[str],
    timeframes: list[str],
    chunk_days: int,
) -> dict[str, Any]:
    validate_terminal(mt5)
    instruments = _resolve_instruments(engine, symbols)
    original_selection: dict[str, bool] = {}
    summary: dict[str, Any] = {
        "venue": VENUE,
        "source": SOURCE,
        "requested_start": to_utc(start).isoformat(),
        "requested_end": to_utc(end).isoformat(),
        "symbols": {},
        "orders_submitted": 0,
    }
    try:
        for broker_symbol in symbols:
            info = mt5.symbol_info(broker_symbol)
            if info is None:
                raise HistoryExportError(f"symbol_info({broker_symbol}) failed: {mt5.last_error()}")
            original_selection[broker_symbol] = bool(info._asdict().get("select"))
            if not original_selection[broker_symbol] and not mt5.symbol_select(broker_symbol, True):
                raise HistoryExportError(f"cannot select {broker_symbol}: {mt5.last_error()}")

        for broker_symbol in symbols:
            canonical = SYMBOLS[broker_symbol]
            instrument_id = instruments[broker_symbol]
            summary["symbols"][canonical] = {}
            for timeframe in timeframes:
                constant_name, seconds = TIMEFRAMES[timeframe]
                mt5_timeframe = getattr(mt5, constant_name, None)
                if mt5_timeframe is None:
                    raise HistoryExportError(f"installed MetaTrader5 package lacks {constant_name}")
                inserted = duplicates = received = chunks_with_data = 0
                cursor = to_utc(start)
                total_chunks = math.ceil((to_utc(end) - cursor).total_seconds() / (chunk_days * 86400))
                chunk_number = 0
                timeframe_started = time.monotonic()
                print(
                    f"[START] {broker_symbol} {timeframe}: {total_chunks} chunks "
                    f"from {cursor.isoformat()} to {to_utc(end).isoformat()}",
                    flush=True,
                )
                while cursor < to_utc(end):
                    chunk_number += 1
                    chunk_end = min(cursor + timedelta(days=chunk_days), to_utc(end))
                    rates = mt5.copy_rates_range(broker_symbol, mt5_timeframe, cursor, chunk_end)
                    if rates is None:
                        raise HistoryExportError(
                            f"copy_rates_range failed for {broker_symbol} {timeframe} "
                            f"{cursor.isoformat()}..{chunk_end.isoformat()}: {mt5.last_error()}"
                        )
                    fetched_at = datetime.now(UTC)
                    bars = normalize_rates(
                        rates,
                        timeframe_seconds=seconds,
                        start=cursor,
                        end=chunk_end,
                        received_at=fetched_at,
                    )
                    chunk_inserted = chunk_duplicates = 0
                    if bars:
                        raw_body = json.dumps(
                            {
                                "symbol": broker_symbol,
                                "canonical_symbol": canonical,
                                "timeframe": timeframe,
                                "range_start": cursor.isoformat(),
                                "range_end": chunk_end.isoformat(),
                                "rates": [_raw_rate(rate) for rate in rates],
                            },
                            separators=(",", ":"),
                            allow_nan=False,
                        )
                        result = ingest_bars(
                            engine,
                            source=SOURCE,
                            venue=VENUE,
                            instrument_id=instrument_id,
                            timeframe=timeframe,
                            bars=bars,
                            raw_captures=[
                                RawCapture(
                                    url=(
                                        f"mt5://{broker_symbol}/{timeframe}"
                                        f"?from={cursor.isoformat()}&to={chunk_end.isoformat()}"
                                    ),
                                    body=raw_body,
                                    fetched_at=fetched_at,
                                )
                            ],
                            now=fetched_at,
                        )
                        inserted += result.inserted
                        duplicates += result.duplicates
                        received += result.received
                        chunks_with_data += 1
                        chunk_inserted = result.inserted
                        chunk_duplicates = result.duplicates
                    elapsed = time.monotonic() - timeframe_started
                    rate_count = len(rates)
                    print(
                        f"[{broker_symbol} {timeframe}] chunk {chunk_number}/{total_chunks} "
                        f"{cursor.date()}..{chunk_end.date()} rates={rate_count} "
                        f"closed_bars={len(bars)} inserted={chunk_inserted} "
                        f"duplicates={chunk_duplicates} elapsed={elapsed:.1f}s",
                        flush=True,
                    )
                    cursor = chunk_end
                summary["symbols"][canonical][timeframe] = {
                    "received": received,
                    "inserted": inserted,
                    "duplicates": duplicates,
                    "chunks_with_data": chunks_with_data,
                }
    finally:
        for broker_symbol, was_selected in original_selection.items():
            if not was_selected:
                mt5.symbol_select(broker_symbol, False)
    return summary


def _database_engine() -> Any:
    dotenv = os.environ.get("AAT_ENV_FILE", ".env")
    env_path = Path(dotenv)
    if env_path.is_file():
        for line in env_path.read_text(encoding="utf-8").splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("#") or "=" not in stripped:
                continue
            key, value = stripped.split("=", 1)
            value = value.strip().strip(chr(34)).strip(chr(39))
            os.environ.setdefault(key.strip(), value)
    url = os.environ.get("DATABASE_URL")
    if not url:
        raise HistoryExportError("DATABASE_URL is not configured in this shell")
    return make_engine(url)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Forexer MT5 history export and database inventory")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("inventory", help="inspect all stored bars without connecting to MT5")
    export = sub.add_parser("export", help="append closed Forexer MT5 OHLCV history")
    export.add_argument("--from", dest="start", required=True, help="UTC start date/time, e.g. 2010-01-01")
    export.add_argument("--to", dest="end", default=None, help="UTC end; defaults to current UTC time")
    export.add_argument("--symbols", default="EURUSD,GBPUSD,USDJPY,XAUUSD")
    export.add_argument("--timeframes", default="1m,5m,15m,30m,1h,4h,1d")
    export.add_argument("--chunk-days", type=int, default=7)
    args = parser.parse_args(argv)

    try:
        engine = _database_engine()
    except Exception as exc:
        print(f"[FAIL] database: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    try:
        before = inventory(engine)
        if args.command == "inventory":
            print(json.dumps({"market_data_inventory": before}, ensure_ascii=False, indent=2))
            return 0

        symbols = [item.strip().upper() for item in args.symbols.split(",") if item.strip()]
        timeframes = [item.strip().lower() for item in args.timeframes.split(",") if item.strip()]
        if not symbols or set(symbols) - set(SYMBOLS):
            raise HistoryExportError("symbols must be selected from " + ", ".join(SYMBOLS))
        if not timeframes or set(timeframes) - set(TIMEFRAMES):
            raise HistoryExportError(
                "unsupported timeframes: " + ", ".join(sorted(set(timeframes) - set(TIMEFRAMES)))
            )
        if len(set(symbols)) != len(symbols) or len(set(timeframes)) != len(timeframes):
            raise HistoryExportError("duplicate symbols or timeframes are not allowed")
        if not 1 <= args.chunk_days <= 31:
            raise HistoryExportError("--chunk-days must be between 1 and 31")
        start = parse_utc(args.start, field="--from")
        end = parse_utc(args.end, field="--to") if args.end else datetime.now(UTC)
        if start >= end:
            raise HistoryExportError("--from must be earlier than --to")

        try:
            import MetaTrader5 as mt5
        except ImportError as exc:
            raise HistoryExportError(
                "MetaTrader5 package missing; install it in this Python environment"
            ) from exc
        if not mt5.initialize():
            raise HistoryExportError(f"MT5 initialize failed: {mt5.last_error()}")
        try:
            exported = export_history(
                mt5,
                engine,
                start=start,
                end=end,
                symbols=symbols,
                timeframes=timeframes,
                chunk_days=args.chunk_days,
            )
        finally:
            mt5.shutdown()
        after = inventory(engine)
        print(
            json.dumps(
                {
                    "before": before,
                    "export": exported,
                    "after": after,
                    "note": (
                        "Only closed OHLCV bars were appended to venue=forexer. "
                        "Yahoo rows were not updated. MT5 spread_points are retained "
                        "in raw captures and are not represented as historical bid/ask."
                    ),
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0
    except Exception as exc:
        print(f"[FAIL] {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    finally:
        engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
