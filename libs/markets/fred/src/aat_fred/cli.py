"""CLI: python -m aat_fred sync [--series FEDFUNDS,CPIAUCSL,...]"""

from __future__ import annotations

import argparse
import os
import sys
from datetime import UTC, datetime
from pathlib import Path

from aat_core.db.session import make_engine
from sqlalchemy import Engine

from aat_fred.calendar import sync_official_calendars
from aat_fred.cftc import sync_gold_cot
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
    sub.add_parser(
        "calendar",
        help="fetch official Fed, BLS, BEA, BOJ, ECB, BOE, ONS, Eurostat and Japan CPI/GDP calendars",
    )
    sub.add_parser("cftc", help="fetch COMEX gold CFTC positioning")
    args = parser.parse_args(argv)
    if args.command not in {"sync", "calendar", "cftc"}:
        raise SystemExit(f"unknown command {args.command!r}")

    engine = _engine()
    if args.command == "cftc":
        try:
            cot_res = sync_gold_cot(engine, now=datetime.now(UTC))
        except Exception as exc:
            print(f"[FAIL] CFTC gold COT: {type(exc).__name__}: {exc}", file=sys.stderr)
            return 1
        print(
            f"[OK] CFTC gold COT: fetched={cot_res.fetched} inserted={cot_res.inserted} "
            f"duplicates={cot_res.duplicates} newest={cot_res.newest_report_date}",
            flush=True,
        )
        return 0
    if args.command == "calendar":
        try:
            cal_res = sync_official_calendars(engine, now=datetime.now(UTC))
        except Exception as exc:
            print(f"[FAIL] calendar: {type(exc).__name__}: {exc}", file=sys.stderr)
            return 1
        print(
            f"[OK] calendar: events={cal_res['events']} upcoming={cal_res['upcoming']} "
            f"inserted={cal_res['inserted']} first={cal_res['first']}",
            flush=True,
        )
        for source, warning in cal_res["errors"].items():
            print(f"[WARN] {source}: {warning}", file=sys.stderr)
        return 1 if cal_res["errors"] else 0
    ids = tuple(s.strip() for s in args.series.split(",") if s.strip())
    failed = False
    for sid in ids:
        try:
            series_res = sync_default_series(
                engine, series_ids=(sid,), now=datetime.now(UTC), api_key=os.environ.get("FRED_API_KEY")
            )[0]
        except Exception as exc:
            print(f"[FAIL] {sid}: {type(exc).__name__}: {exc}", file=sys.stderr)
            failed = True
            continue
        print(
            f"[OK] {sid}: observations={series_res.observations} inserted={series_res.inserted} "
            f"duplicates={series_res.duplicates} newest={series_res.newest}",
            flush=True,
        )
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
