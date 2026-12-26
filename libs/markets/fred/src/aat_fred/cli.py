"""CLI: python -m aat_fred sync [--series FEDFUNDS,CPIAUCSL,...]"""

from __future__ import annotations

import argparse
import os
import sys
from datetime import UTC, datetime
from pathlib import Path

from aat_core.db.session import make_engine
from sqlalchemy import Engine

from aat_fred.series import DEFAULT_SERIES
from aat_fred.sync import sync_default_series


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
    parser = argparse.ArgumentParser(prog="aat_fred", description="FRED macro data sync")
    sub = parser.add_subparsers(dest="command", required=True)
    sync = sub.add_parser("sync", help="fetch series and write market_data.releases")
    sync.add_argument("--series", default=",".join(DEFAULT_SERIES))
    args = parser.parse_args(argv)
    if args.command != "sync":
        raise SystemExit(f"unknown command {args.command!r}")

    engine = _engine()
    ids = tuple(s.strip() for s in args.series.split(",") if s.strip())
    failed = False
    for sid in ids:
        try:
            res = sync_default_series(engine, series_ids=(sid,), now=datetime.now(UTC))[0]
        except Exception as exc:
            print(f"[FAIL] {sid}: {type(exc).__name__}: {exc}", file=sys.stderr)
            failed = True
            continue
        print(
            f"[OK] {sid}: observations={res.observations} inserted={res.inserted} "
            f"duplicates={res.duplicates} newest={res.newest}",
            flush=True,
        )
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
