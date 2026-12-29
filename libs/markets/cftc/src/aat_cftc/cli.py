"""CLI: python -m aat_cftc sync."""

from __future__ import annotations

import argparse
import os
from datetime import UTC, datetime
from pathlib import Path

from aat_core.db.session import make_engine

from aat_cftc.sync import sync_gold_cot


def _load_dotenv(path: Path = Path(".env")) -> None:
    if not path.exists():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip())


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="aat_cftc", description="CFTC gold positioning ingestion")
    parser.add_subparsers(dest="command", required=True).add_parser("sync", help="sync COMEX gold COT rows")
    parser.parse_args(argv)
    _load_dotenv()
    database_url = os.environ.get("DATABASE_URL")
    if not database_url:
        raise SystemExit("DATABASE_URL is not set")
    engine = make_engine(database_url)
    try:
        result = sync_gold_cot(engine, now=datetime.now(UTC))
    finally:
        engine.dispose()
    print(
        f"[OK] CFTC gold COT fetched={result.fetched} inserted={result.inserted} "
        f"duplicates={result.duplicates} newest={result.newest_report_date}",
        flush=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
