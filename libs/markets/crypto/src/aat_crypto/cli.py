"""CLI for the crypto data engine.

  python -m aat_crypto ingest   --symbols BTC-USD,ETH-USD --timeframes 1h,1d --pages 3
  python -m aat_crypto backfill --symbols BTC-USD --timeframe 1m --until 2023-12-25 --throttle 0.25
  python -m aat_crypto derivatives --symbols BTC-USD,ETH-USD --category linear

Reads DATABASE_URL from the environment (or .env in the working directory).
"""

from __future__ import annotations

import argparse
import os
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from aat_core.db.session import make_engine
from sqlalchemy import Engine

from aat_crypto.backfill import backfill_symbol
from aat_crypto.derivative_ingest import ingest_derivatives
from aat_crypto.ingest import ingest_symbol


def _load_dotenv(path: Path = Path(".env")) -> None:
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        if key not in os.environ:
            os.environ[key.strip()] = value.strip()


def _engine() -> Engine:
    _load_dotenv()
    url = os.environ.get("DATABASE_URL")
    if not url:
        raise SystemExit("DATABASE_URL is not set")
    return make_engine(url)


def _parse_until(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        day = datetime.strptime(value, "%Y-%m-%d").replace(tzinfo=UTC)
    except ValueError as exc:
        raise SystemExit(f"--until must be YYYY-MM-DD, got {value!r}") from exc
    return day


def cmd_ingest(args: argparse.Namespace) -> int:
    engine = _engine()
    symbols = [s.strip() for s in args.symbols.split(",") if s.strip()]
    timeframes = [t.strip() for t in args.timeframes.split(",") if t.strip()]
    now = datetime.now(UTC)
    failed = False
    for symbol in symbols:
        try:
            reports = ingest_symbol(
                engine, symbol=symbol, timeframes=timeframes, pages=args.pages, limit=args.limit, now=now
            )
        except Exception as exc:  # report and continue with next symbol
            print(f"[FAIL] {symbol}: {type(exc).__name__}: {exc}", file=sys.stderr)
            failed = True
            continue
        for rep in reports:
            r = rep.result
            print(
                f"[OK] {rep.symbol} {rep.timeframe}: received={r.received} inserted={r.inserted} "
                f"duplicates={r.duplicates} unclosed_dropped={rep.unclosed_dropped} "
                f"pages={rep.pages_fetched} exhausted={rep.history_exhausted} "
                f"data_version={r.data_version} run={r.ingest_run_id}"
            )
    return 1 if failed else 0


def cmd_backfill(args: argparse.Namespace) -> int:
    engine = _engine()
    symbols = [s.strip() for s in args.symbols.split(",") if s.strip()]
    until = _parse_until(args.until)
    now = datetime.now(UTC)
    failed = False
    timeframe = args.timeframe

    def make_progress(sym: str) -> Any:
        def progress(page: int, oldest: datetime, newest: datetime, inserted: int) -> None:
            if page == 1 or page % 50 == 0:
                print(
                    f"  {sym} {timeframe} page={page} "
                    f"window={oldest:%Y-%m-%d %H:%M}..{newest:%Y-%m-%d %H:%M} inserted={inserted}",
                    flush=True,
                )

        return progress

    for symbol in symbols:
        try:
            res = backfill_symbol(
                engine,
                symbol=symbol,
                timeframe=args.timeframe,
                until=until,
                max_pages=args.max_pages or None,
                limit=args.limit,
                throttle_s=args.throttle,
                now=now,
                resume=not args.no_resume,
                progress=make_progress(symbol),
            )
        except Exception as exc:
            print(f"[FAIL] {symbol}: {type(exc).__name__}: {exc}", file=sys.stderr)
            failed = True
            continue
        print(
            f"[OK] {symbol} {args.timeframe}: pages={res.pages} received={res.received} "
            f"inserted={res.inserted} unclosed_dropped={res.unclosed_dropped} "
            f"range={res.oldest_ts}..{res.newest_ts} exhausted={res.exhausted} "
            f"data_version={res.data_version} run={res.ingest_run_id}",
            flush=True,
        )
    return 1 if failed else 0


def cmd_derivatives(args: argparse.Namespace) -> int:
    engine = _engine()
    symbols = [symbol.strip() for symbol in args.symbols.split(",") if symbol.strip()]
    now = datetime.now(UTC)
    failed = False
    for symbol in symbols:
        try:
            report = ingest_derivatives(
                engine,
                symbol=symbol,
                category=args.category,
                now=now,
                oi_interval=args.oi_interval,
                oi_limit=args.oi_limit,
                funding_limit=args.funding_limit,
                ratio_period=args.ratio_period,
                ratio_limit=args.ratio_limit,
                orderbook_limit=args.orderbook_limit,
                trade_limit=args.trade_limit,
            )
        except Exception as exc:
            print(f"[FAIL] {symbol}: {type(exc).__name__}: {exc}", file=sys.stderr)
            failed = True
            continue
        print(
            f"[OK] {symbol} {report.category}: received={report.received} "
            f"inserted={report.inserted} duplicates={report.duplicates} "
            f"endpoints={report.endpoints} data_version={report.data_version} "
            f"run={report.ingest_run_id}",
            flush=True,
        )
    return 1 if failed else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="aat_crypto", description="Crypto market data engine")
    sub = parser.add_subparsers(dest="command", required=True)

    ingest = sub.add_parser("ingest", help="fetch the latest pages and store them")
    ingest.add_argument("--symbols", default="BTC-USD,ETH-USD")
    ingest.add_argument("--timeframes", default="1h,1d")
    ingest.add_argument("--limit", type=int, default=1000, help="candles per page (max 1000)")
    ingest.add_argument("--pages", type=int, default=5, help="max pages to walk backwards")
    ingest.set_defaults(func=cmd_ingest)

    backfill = sub.add_parser("backfill", help="walk deep history page by page (streaming)")
    backfill.add_argument("--symbols", default="BTC-USD,ETH-USD")
    backfill.add_argument("--timeframe", default="1m")
    backfill.add_argument(
        "--until", default=None, help="stop once a candle closes at or before this UTC day (YYYY-MM-DD)"
    )
    backfill.add_argument("--limit", type=int, default=1000, help="candles per page (max 1000)")
    backfill.add_argument("--max-pages", type=int, default=0, help="0 = no limit")
    backfill.add_argument("--throttle", type=float, default=0.25, help="seconds to wait between pages")
    backfill.add_argument(
        "--no-resume", action="store_true", help="ignore stored bars and start from the newest candle"
    )
    backfill.set_defaults(func=cmd_backfill)

    derivatives = sub.add_parser(
        "derivatives",
        help="fetch Bybit linear-perpetual funding, OI, account ratio, orderbook and taker flow",
    )
    derivatives.add_argument("--symbols", default="BTC-USD,ETH-USD")
    derivatives.add_argument("--category", choices=["linear"], default="linear")
    derivatives.add_argument("--oi-interval", default="1h")
    derivatives.add_argument("--oi-limit", type=int, default=200)
    derivatives.add_argument("--funding-limit", type=int, default=200)
    derivatives.add_argument("--ratio-period", default="1h")
    derivatives.add_argument("--ratio-limit", type=int, default=200)
    derivatives.add_argument("--orderbook-limit", type=int, choices=[1, 25, 50, 100, 200, 500], default=50)
    derivatives.add_argument("--trade-limit", type=int, default=1000)
    derivatives.set_defaults(func=cmd_derivatives)

    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
