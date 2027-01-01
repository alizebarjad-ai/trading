"""CLI for the analysis graph.

  python -m aat_intel analyze --symbols BTC-USD,ETH-USD,EUR-USD,AAPL --timeframe 1h

Reads DATABASE_URL from the environment (or .env in the working directory).
Persists runs in `intel.graph_runs` / `intel.agent_runs` and graph checkpoints in
PostgreSQL.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path

from aat_core.db.session import make_engine
from sqlalchemy import Engine

from aat_intel.service import analyze, resolve_instrument, state_payload

DEFAULT_INSTRUMENT_VENUES = {
    "BTC-USD": "bybit",
    "ETH-USD": "bybit",
    "EUR-USD": "forexer",
    "GBP-USD": "forexer",
    "USD-JPY": "forexer",
    "XAU-USD": "forexer",
}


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


def _parse_as_of(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise SystemExit(f"--as-of must be ISO-8601, got {value!r}") from exc
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)


def cmd_analyze(args: argparse.Namespace) -> int:
    engine = _engine()
    symbols = [s.strip() for s in args.symbols.split(",") if s.strip()]
    as_of = _parse_as_of(args.as_of)
    failed = False
    for symbol in symbols:
        venue = args.venue or DEFAULT_INSTRUMENT_VENUES.get(symbol.upper())
        try:
            instrument = resolve_instrument(engine, symbol, venue=venue)
        except ValueError as exc:
            print(f"[FAIL] {symbol}: {exc}", file=sys.stderr)
            failed = True
            continue
        if instrument is None:
            print(
                f"[FAIL] {symbol}: instrument not seeded" + (f" at venue {venue}" if venue else ""),
                file=sys.stderr,
            )
            failed = True
            continue
        try:
            report = analyze(
                engine,
                instrument_id=instrument.instrument_id,
                symbol=symbol,
                timeframe=args.timeframe,
                as_of=as_of,
                persist=not args.no_persist,
                venue=instrument.venue,
                asset_class=instrument.asset_class,
            )
        except Exception as exc:
            print(f"[FAIL] {symbol}: {type(exc).__name__}: {exc}", file=sys.stderr)
            failed = True
            continue
        out = state_payload(report)
        print(json.dumps(out, ensure_ascii=False), flush=True)
        if report.status == "failed":
            failed = True
    return 1 if failed else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="aat_intel", description="Analysis graph runner")
    sub = parser.add_subparsers(dest="command", required=True)

    run = sub.add_parser("analyze", help="run the analysis graph on stored data")
    run.add_argument("--symbols", default="BTC-USD,ETH-USD,EUR-USD,GBP-USD,USD-JPY")
    run.add_argument("--timeframe", default="1h")
    run.add_argument(
        "--venue",
        default=None,
        help="explicit venue for all requested symbols; otherwise use safe defaults",
    )
    run.add_argument("--as-of", default=None, help="ISO-8601 UTC instant (default: now)")
    run.add_argument("--no-persist", action="store_true", help="do not write intel.graph_runs rows")
    run.set_defaults(func=cmd_analyze)

    impact = sub.add_parser("event-impact", help="Event Impact Learning: forward returns per event class")
    impact.set_defaults(func=cmd_event_impact)

    args = parser.parse_args(argv)
    return int(args.func(args))


def cmd_event_impact(args: argparse.Namespace) -> int:
    from aat_intel.news.event_impact import compute_event_impact

    engine = _engine()
    result = compute_event_impact(engine)
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
