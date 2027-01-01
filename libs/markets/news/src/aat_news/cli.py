"""CLI: python -m aat_news sync [--symbols AAPL,MSFT] [--limit 10]"""

from __future__ import annotations

import argparse
import importlib
import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path

from aat_core.db.session import make_engine
from sqlalchemy import Engine

from aat_news.providers import (
    BloombergNewsProvider,
    LSEGDataLibraryClient,
    LSEGNewsProvider,
    NewsProvider,
)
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


def _enabled(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in {"1", "true", "yes"}


def _provider_queries(name: str) -> dict[str, str]:
    raw = os.environ.get(name, "").strip()
    if not raw:
        raise SystemExit(f"{name} must contain a JSON object mapping canonical symbols to provider queries")
    try:
        value = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise SystemExit(f"{name} is invalid JSON: {exc}") from exc
    if (
        not isinstance(value, dict)
        or not value
        or any(
            not isinstance(key, str) or not isinstance(query, str) or not query.strip()
            for key, query in value.items()
        )
    ):
        raise SystemExit(f"{name} must be a non-empty JSON object of string symbol/query pairs")
    return value


def _licensed_providers() -> list[NewsProvider]:
    providers: list[NewsProvider] = []
    if _enabled("AAT_LSEG_NEWS_ENABLED"):
        providers.append(
            LSEGNewsProvider(
                LSEGDataLibraryClient(),
                queries=_provider_queries("AAT_LSEG_NEWS_QUERIES_JSON"),
                trust_score=float(os.environ.get("AAT_LSEG_NEWS_TRUST_SCORE", "0.90")),
                include_story_text=_enabled("AAT_LSEG_NEWS_FETCH_STORIES"),
                allow_story_text_storage=_enabled("AAT_LSEG_NEWS_ALLOW_STORY_STORAGE"),
            )
        )
    if _enabled("AAT_BLOOMBERG_NEWS_ENABLED"):
        factory_ref = os.environ.get("AAT_BLOOMBERG_NEWS_CLIENT_FACTORY", "").strip()
        module_name, separator, attribute = factory_ref.partition(":")
        if not separator or not module_name or not attribute:
            raise SystemExit(
                "AAT_BLOOMBERG_NEWS_CLIENT_FACTORY must be module:callable for the "
                "authorized Bloomberg BLPAPI/news product"
            )
        try:
            factory = getattr(importlib.import_module(module_name), attribute)
            client = factory()
        except Exception as exc:
            raise SystemExit(
                f"Bloomberg news client initialization failed: {type(exc).__name__}: {exc}"
            ) from exc
        providers.append(
            BloombergNewsProvider(
                client,
                queries=_provider_queries("AAT_BLOOMBERG_NEWS_QUERIES_JSON"),
                trust_score=float(os.environ.get("AAT_BLOOMBERG_NEWS_TRUST_SCORE", "0.90")),
                allow_story_text_storage=_enabled("AAT_BLOOMBERG_NEWS_ALLOW_STORY_STORAGE"),
            )
        )
    return providers


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="aat_news", description="Public and licensed news ingestion pipeline"
    )
    sub = parser.add_subparsers(dest="command", required=True)
    sync = sub.add_parser(
        "sync", help="fetch configured public and licensed feeds, dedupe, store and analyze"
    )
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
    providers = _licensed_providers()
    try:
        result = sync_news(
            engine,
            symbols=symbols,
            now=datetime.now(UTC),
            limit=args.limit,
            finbert=finbert,
            providers=providers,
        )
    finally:
        for provider in providers:
            close = getattr(provider, "close", None)
            if callable(close):
                close()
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
