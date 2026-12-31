"""Capture read-only Forexer MT5 bid/ask ticks into market_data.spreads.

Runs on the Windows host that owns the logged-in MT5 terminal. It never logs
in, submits/modifies/cancels orders, or changes terminal trading permissions.
"""

from __future__ import annotations

import argparse
import math
import os
import signal
import sys
import time
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import create_engine, text

SYMBOLS = {
    "EURUSD": "EUR-USD",
    "GBPUSD": "GBP-USD",
    "USDJPY": "USD-JPY",
    "XAUUSD": "XAU-USD",
}
VENUE = "forexer"
SOURCE = "forexer_mt5_ticks"
SOURCE_VERSION = 1


class RecorderError(RuntimeError):
    """Raised when the terminal, account, or database is not safe to record."""


def normalize_tick(tick: Any, *, received_at: datetime) -> dict[str, Any] | None:
    """Validate an MT5 tick and produce one normalized spread observation."""
    try:
        time_msc = int(tick["time_msc"])
        bid = float(tick["bid"])
        ask = float(tick["ask"])
    except (KeyError, TypeError, ValueError, OverflowError) as exc:
        raise RecorderError("MT5 tick is missing valid time_msc/bid/ask fields") from exc
    if time_msc <= 0 or not math.isfinite(bid) or not math.isfinite(ask):
        return None
    if bid <= 0 or ask < bid:
        return None
    midpoint = (bid + ask) / 2.0
    if midpoint <= 0:
        return None
    tick_at = datetime.fromtimestamp(time_msc / 1000, tz=UTC)
    return {
        "ts": tick_at,
        "bid": Decimal(str(bid)),
        "ask": Decimal(str(ask)),
        "spread_bps": Decimal(str((ask - bid) / midpoint * 10000.0)),
        "received_at": received_at,
    }


def resolve_instruments(engine: Any) -> dict[str, str]:
    """Resolve the four expected canonical instruments at venue=forexer."""
    with engine.connect() as conn:
        rows = (
            conn.execute(
                text(
                    "SELECT symbol, instrument_id FROM market_data.instruments "
                    "WHERE venue = :venue AND symbol = ANY(:symbols)"
                ),
                {"venue": VENUE, "symbols": list(SYMBOLS.values())},
            )
            .mappings()
            .all()
        )
    found = {str(row["symbol"]): str(row["instrument_id"]) for row in rows}
    missing = sorted(set(SYMBOLS.values()) - set(found))
    if missing:
        raise RecorderError(f"missing imported Forexer instruments: {', '.join(missing)}")
    return {broker: found[canonical] for broker, canonical in SYMBOLS.items()}


def persist_ticks(engine: Any, instrument_id: str, observations: list[dict[str, Any]]) -> int:
    """Persist a batch idempotently with explicit source provenance."""
    if not observations:
        return 0
    inserted = 0
    with engine.begin() as conn:
        # Serialize recorder batches so simultaneous processes cannot race the
        # NOT EXISTS check and insert duplicate observations.
        conn.execute(text("SELECT pg_advisory_xact_lock(724190261, 2)"))
        for item in observations:
            result = conn.execute(
                text(
                    "INSERT INTO market_data.spreads "
                    "(instrument_id, ts, bid, ask, spread_bps, received_at, source, version) "
                    "SELECT :instrument_id, :ts, :bid, :ask, :spread_bps, :received_at, :source, :version "
                    "WHERE NOT EXISTS (SELECT 1 FROM market_data.spreads "
                    "WHERE instrument_id = :instrument_id AND ts = :ts "
                    "AND bid = :bid AND ask = :ask)"
                ),
                {"instrument_id": instrument_id, "source": SOURCE, "version": SOURCE_VERSION, **item},
            )
            inserted += max(int(result.rowcount or 0), 0)
    return inserted


def validate_terminal(mt5: Any) -> None:
    terminal = mt5.terminal_info()
    account = mt5.account_info()
    if terminal is None or account is None:
        raise RecorderError(f"MT5 terminal/account unavailable: {mt5.last_error()}")
    t = terminal._asdict()
    a = account._asdict()
    if t.get("connected") is not True:
        raise RecorderError("MT5 terminal is not connected")
    if t.get("company") != "Forexer Limited" or a.get("server") != "FOREXer-Server":
        raise RecorderError("connected terminal/account is not the expected Forexer server")
    if a.get("company") != "Forexer Limited" or a.get("currency") != "USD":
        raise RecorderError("recorder profile requires the Forexer USD account")
    if t.get("trade_allowed") is not False or a.get("trade_expert") is not False:
        raise RecorderError("refusing to record unless terminal algo trading is disabled")


def run_recorder(
    mt5: Any,
    engine: Any,
    *,
    poll_interval: float,
    once: bool,
    lookback_seconds: float,
    stop_requested: Any,
) -> dict[str, int]:
    validate_terminal(mt5)
    instruments = resolve_instruments(engine)
    selected_before: dict[str, bool] = {}
    cursors: dict[str, datetime] = {}
    counts = {canonical: 0 for canonical in SYMBOLS.values()}
    try:
        for broker_symbol in SYMBOLS:
            info = mt5.symbol_info(broker_symbol)
            if info is None:
                raise RecorderError(f"symbol_info({broker_symbol}) failed: {mt5.last_error()}")
            selected_before[broker_symbol] = bool(info._asdict().get("select"))
            if not selected_before[broker_symbol] and not mt5.symbol_select(broker_symbol, True):
                raise RecorderError(f"cannot select {broker_symbol}: {mt5.last_error()}")
            tick = mt5.symbol_info_tick(broker_symbol)
            if tick is None:
                raise RecorderError(f"no initial tick for {broker_symbol}: {mt5.last_error()}")
            tick_msc = int(tick._asdict().get("time_msc") or 0)
            if tick_msc <= 0:
                raise RecorderError(f"initial tick for {broker_symbol} has no valid timestamp")
            # A small overlap captures ticks around process startup and makes
            # --once useful as a real database smoke test. Older gaps are not
            # reconstructed by this process.
            cursors[broker_symbol] = datetime.now(UTC) - timedelta(seconds=lookback_seconds)

        while True:
            cycle_received_at = datetime.now(UTC)
            for broker_symbol, canonical in SYMBOLS.items():
                start = cursors[broker_symbol] - timedelta(milliseconds=1)
                ticks = mt5.copy_ticks_range(broker_symbol, start, cycle_received_at, mt5.COPY_TICKS_INFO)
                if ticks is None:
                    raise RecorderError(f"copy_ticks_range({broker_symbol}) failed: {mt5.last_error()}")
                normalized: list[dict[str, Any]] = []
                max_seen = cursors[broker_symbol]
                for tick in ticks:
                    item = normalize_tick(tick, received_at=cycle_received_at)
                    if item is None:
                        continue
                    if item["ts"] > max_seen:
                        max_seen = item["ts"]
                    # The initial tick is a cursor only; persist subsequent quotes.
                    if item["ts"] <= cursors[broker_symbol]:
                        continue
                    normalized.append(item)
                if normalized:
                    counts[canonical] += persist_ticks(engine, instruments[broker_symbol], normalized)
                cursors[broker_symbol] = max_seen
            if once or stop_requested():
                break
            time.sleep(poll_interval)
    finally:
        for broker_symbol, was_selected in selected_before.items():
            if not was_selected:
                mt5.symbol_select(broker_symbol, False)
    return counts


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Record read-only Forexer MT5 bid/ask ticks.")
    parser.add_argument(
        "--poll-interval", type=float, default=1.0, help="Polling interval in seconds (default: 1)."
    )
    parser.add_argument("--once", action="store_true", help="Run one capture cycle and exit.")
    parser.add_argument(
        "--lookback-seconds",
        type=float,
        default=10.0,
        help="Initial MT5 tick overlap at startup (default: 10 seconds).",
    )
    args = parser.parse_args(argv)
    if not math.isfinite(args.poll_interval) or args.poll_interval < 0.2 or args.poll_interval > 30:
        parser.error("--poll-interval must be between 0.2 and 30 seconds")
    if not math.isfinite(args.lookback_seconds) or args.lookback_seconds < 0 or args.lookback_seconds > 300:
        parser.error("--lookback-seconds must be between 0 and 300")
    database_url = os.environ.get("DATABASE_URL")
    if not database_url:
        print("DATABASE_URL is not configured in this shell.", file=sys.stderr)
        return 2
    try:
        import MetaTrader5 as mt5
    except ImportError:
        print("MetaTrader5 package missing. Install with: py -m pip install MetaTrader5", file=sys.stderr)
        return 2

    if database_url.startswith("postgres://"):
        database_url = "postgresql+psycopg://" + database_url.removeprefix("postgres://")
    elif database_url.startswith("postgresql://"):
        database_url = "postgresql+psycopg://" + database_url.removeprefix("postgresql://")
    engine = create_engine(database_url, pool_pre_ping=True)
    initialized = mt5.initialize()
    if not initialized:
        print(f"MT5 initialize failed: {mt5.last_error()}", file=sys.stderr)
        engine.dispose()
        return 3
    stopping = False

    def request_stop(_signum: int, _frame: Any) -> None:
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGINT, request_stop)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, request_stop)
    try:
        counts = run_recorder(
            mt5,
            engine,
            poll_interval=args.poll_interval,
            once=args.once,
            lookback_seconds=args.lookback_seconds,
            stop_requested=lambda: stopping,
        )
        print("Recorder stopped. Inserted spread observations:")
        for symbol, count in sorted(counts.items()):
            print(f"  {symbol}: {count}")
        print("No orders were submitted or modified.")
        return 0
    except Exception as exc:
        print(f"Recorder failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 4
    finally:
        mt5.shutdown()
        engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
