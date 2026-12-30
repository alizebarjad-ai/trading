"""CLI: python -m aat_news sync [--symbols AAPL,MSFT] [--limit 10]"""

from __future__ import annotations

import argparse
import os
import sys
from datetime import UTC, datetime
from pathlib import Path

from aat_core.db.session import make_engine
from sqlalchemy import Engine

from aat_news.sync import DEFAULT_LIMIT, DEFAULT_SYMBOLS, sync_news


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
    parser = argparse.ArgumentParser(prog="aat_news", description="Public RSS news pipeline")
    sub = parser.add_subparsers(dest="command", required=True)
    sync = sub.add_parser("sync", help="fetch RSS feeds, dedupe, store and analyze")
    sync.add_argument("--symbols", default=DEFAULT_SYMBOLS)
    sync.add_argument("--limit", type=int, default=DEFAULT_LIMIT, help="max items per feed")
    args = parser.parse_args(argv)
    if args.command != "sync":
        raise SystemExit(f"unknown command {args.command!r}")

    engine = _engine()
    symbols = [s.strip() for s in args.symbols.split(",") if s.strip()]
    finbert = None
    if os.environ.get("AAT_FINBERT_ENABLED", "").strip().lower() in {"1", "true", "yes"}:
        try:
            from aat_news.finbert import load_finbert_from_environment

            finbert = load_finbert_from_environment()
        except Exception as exc:
            print(
                f"[WARN] FinBERT unavailable; using deterministic fallback: {type(exc).__name__}: {exc}",
                file=sys.stderr,
            )
    result = sync_news(engine, symbols=symbols, now=datetime.now(UTC), limit=args.limit, finbert=finbert)
    print(
        f"[{'OK' if not result.errors else 'PARTIAL'}] feeds={result.feeds} fetched={result.fetched} "
        f"inserted={result.inserted} exact_dups={result.duplicates_exact} "
        f"near_dups={result.duplicates_near} analyzed={result.analyzed}",
        flush=True,
    )
    for err in result.errors:
        print(f"[WARN] {err}", file=sys.stderr)
    return 0 if result.feeds > 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
