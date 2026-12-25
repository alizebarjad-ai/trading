"""CLI: python -m aat_data build-features --symbols BTC-USD,ETH-USD --timeframes 1h,1d

Computes the technical feature set from stored bars and writes it to feature_store.
"""

from __future__ import annotations

import argparse
import os
import sys
from datetime import UTC, datetime
from pathlib import Path

from aat_core.db.session import make_engine
from sqlalchemy import Engine

from aat_data.features import compute_technical_features, write_features
from aat_data.gateway import DataGateway

VENUE_BY_ASSET = {"BTC-USD": "bybit", "ETH-USD": "bybit"}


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


def cmd_build_features(args: argparse.Namespace) -> int:
    engine = _engine()
    gateway = DataGateway(engine)
    symbols = [s.strip() for s in args.symbols.split(",") if s.strip()]
    timeframes = [t.strip() for t in args.timeframes.split(",") if t.strip()]
    now = datetime.now(UTC)
    failed = False
    for symbol in symbols:
        venue = VENUE_BY_ASSET.get(symbol)
        if venue is None:
            print(f"[FAIL] {symbol}: venue not configured", file=sys.stderr)
            failed = True
            continue
        instrument = gateway.get_instrument(symbol, venue)
        if instrument is None:
            print(f"[FAIL] {symbol}: instrument not seeded", file=sys.stderr)
            failed = True
            continue
        for tf in timeframes:
            bars = gateway.get_bars(instrument_id=instrument.instrument_id, timeframe=tf, as_of=now)
            rows = compute_technical_features(bars)
            written = write_features(
                engine, instrument_id=instrument.instrument_id, timeframe=tf, rows=rows, as_of=now
            )
            print(f"[OK] {symbol} {tf}: bars={len(bars)} feature_rows={len(rows)} written={written}")
    return 1 if failed else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="aat_data", description="Data layer jobs")
    sub = parser.add_subparsers(dest="command", required=True)
    build = sub.add_parser("build-features", help="compute features from stored bars")
    build.add_argument("--symbols", default="BTC-USD,ETH-USD")
    build.add_argument("--timeframes", default="1h,1d")
    build.set_defaults(func=cmd_build_features)
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
