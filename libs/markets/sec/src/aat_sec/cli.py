"""CLI: python -m aat_sec sync [--symbols AAPL,MSFT,NVDA]"""

from __future__ import annotations

import argparse
import os
import sys
from datetime import UTC, datetime
from pathlib import Path

from aat_core.db.session import make_engine
from sqlalchemy import Engine

from aat_sec.companyfacts import CIK_BY_SYMBOL
from aat_sec.sync import sync_company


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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="aat_sec", description="SEC companyfacts sync")
    sub = parser.add_subparsers(dest="command", required=True)
    sync = sub.add_parser("sync", help="fetch companyfacts and write market_data.releases")
    sync.add_argument("--symbols", default=",".join(CIK_BY_SYMBOL))
    args = parser.parse_args(argv)
    if args.command != "sync":
        raise SystemExit(f"unknown command {args.command!r}")

    engine = _engine()
    now = datetime.now(UTC)
    failed = False
    for symbol in (s.strip() for s in args.symbols.split(",") if s.strip()):
        try:
            res = sync_company(engine, symbol, now=now)
        except Exception as exc:
            print(f"[FAIL] {symbol}: {type(exc).__name__}: {exc}", file=sys.stderr)
            failed = True
            continue
        print(
            f"[OK] {symbol}: cik={res.cik} metrics={res.metrics} inserted={res.inserted} "
            f"latest_filed={res.latest_filed} release={res.release_id}",
            flush=True,
        )
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
