"""Shared CLI for Yahoo-backed engines (aat_forex, aat_equities).

  python -m aat_forex sync --symbols EUR-USD,GBP-USD,USD-JPY --timeframes 1d,1h

Reads DATABASE_URL from the environment (or .env in the working directory).
"""

from __future__ import annotations

import argparse
import os
import sys
from datetime import UTC, datetime
from pathlib import Path

from aat_core.db.session import make_engine
from sqlalchemy import Engine

from aat_yahoo.engine import sync_symbol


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


def run_cli(
    *,
    prog: str,
    description: str,
    default_symbols: str,
    allowed_asset_classes: tuple[str, ...],
    default_timeframes: str = "1d,1h",
    argv: list[str] | None = None,
) -> int:
    parser = argparse.ArgumentParser(prog=prog, description=description)
    sub = parser.add_subparsers(dest="command", required=True)

    sync = sub.add_parser("sync", help="fetch/update candles (resumable, window by window)")
    sync.add_argument("--symbols", default=default_symbols)
    sync.add_argument("--timeframes", default=default_timeframes)
    sync.add_argument(
        "--until", default=None, help="stop once a candle closes at or before this UTC day (YYYY-MM-DD)"
    )
    sync.add_argument("--max-pages", type=int, default=0, help="0 = no limit")
    sync.add_argument("--throttle", type=float, default=0.5, help="seconds to wait between windows")
    sync.add_argument(
        "--no-resume", action="store_true", help="ignore stored bars and start from the newest candle"
    )

    args = parser.parse_args(argv)
    if args.command != "sync":
        raise SystemExit(f"unknown command {args.command!r}")

    engine = _engine()
    symbols = [s.strip() for s in args.symbols.split(",") if s.strip()]
    timeframes = [t.strip() for t in args.timeframes.split(",") if t.strip()]
    until = _parse_until(args.until)
    now = datetime.now(UTC)
    failed = False

    for symbol in symbols:
        for timeframe in timeframes:

            def progress(
                page: int,
                oldest: datetime,
                newest: datetime,
                inserted: int,
                _s: str = symbol,
                _tf: str = timeframe,
            ) -> None:
                print(
                    f"  {_s} {_tf} page={page} window={oldest:%Y-%m-%d %H:%M}..{newest:%Y-%m-%d %H:%M} "
                    f"inserted={inserted}",
                    flush=True,
                )

            try:
                res = sync_symbol(
                    engine,
                    symbol=symbol,
                    timeframe=timeframe,
                    allowed_asset_classes=allowed_asset_classes,
                    until=until,
                    max_pages=args.max_pages or None,
                    resume=not args.no_resume,
                    throttle_s=args.throttle,
                    now=now,
                    progress=progress,
                )
            except Exception as exc:
                print(f"[FAIL] {symbol} {timeframe}: {type(exc).__name__}: {exc}", file=sys.stderr)
                failed = True
                continue
            print(
                f"[OK] {symbol} {timeframe}: pages={res.pages} received={res.received} inserted={res.inserted} "
                f"unclosed_dropped={res.unclosed_dropped} skipped={res.invalid_skipped} "
                f"range={res.oldest_ts}..{res.newest_ts} exhausted={res.exhausted} "
                f"data_version={res.data_version} run={res.ingest_run_id}",
                flush=True,
            )
    return 1 if failed else 0
