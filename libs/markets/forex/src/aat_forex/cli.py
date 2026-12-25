"""CLI for the forex data engine.

python -m aat_forex sync --symbols EUR-USD,GBP-USD,USD-JPY --timeframes 1d,1h
"""

from __future__ import annotations

from aat_yahoo.cli import run_cli


def main(argv: list[str] | None = None) -> int:
    return run_cli(
        prog="aat_forex",
        description="Forex market data engine",
        default_symbols="EUR-USD,GBP-USD,USD-JPY",
        allowed_asset_classes=("forex",),
        argv=argv,
    )
