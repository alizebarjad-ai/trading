"""CLI for the US equities/ETF data engine.

python -m aat_equities sync --symbols AAPL,MSFT,NVDA,SPY,QQQ --timeframes 1d,1h
"""

from __future__ import annotations

from aat_yahoo.cli import run_cli


def main(argv: list[str] | None = None) -> int:
    return run_cli(
        prog="aat_equities",
        description="US equities and ETF market data engine",
        default_symbols="AAPL,MSFT,NVDA,SPY,QQQ",
        allowed_asset_classes=("equity", "etf"),
        argv=argv,
    )
