# Forexer MT5 historical OHLCV export

This utility adds a read-only historical candle path for the already logged-in
Forexer MT5 terminal. It is separate from the tick/spread recorder.

## Safety and provenance

- Connects to the existing terminal; it does not accept or persist credentials.
- Requires Forexer Limited / FOREXer-Server, a USD account, terminal
  `trade_allowed=false`, and account `trade_expert=false`.
- Uses only symbol metadata/selection and `copy_rates_range` history reads.
- Never sends, modifies, or cancels orders and never changes trading permissions.
- Writes only to the dedicated `venue=forexer` instrument IDs created by the
  Forexer snapshot importer. Existing Yahoo instrument IDs and bars are never
  updated, deleted, or reassigned.
- Appends through the existing idempotent data-ingestion path. Repeated exports
  do not overwrite existing bars.
- MT5 candle timestamps represent candle-open time. The exporter stores the
  canonical candle-close timestamp in `market_data.bars.ts`, and excludes a
  candle that was still forming when it was received.
- The raw MT5 response is retained with its source, requested range, and
  ingestion run. MT5's integer `spread` field is preserved as
  `spread_points` in the raw payload; it is **not** fabricated into historical
  bid/ask or inserted into `market_data.spreads`.

## Inspect existing history

From the repository root in PowerShell:

```powershell
uv run --python 3.13 --package aat-strategy-lab python tools/mt5/market_history.py inventory
```

This reports actual row counts, first/last candle timestamps, venue, symbol,
timeframe, and source. It does not connect to MT5 or write data.

## Export Forexer history

Keep the logged-in Forexer MT5 terminal open. Confirm algorithmic trading is
disabled, as it was for the existing read-only snapshot and recorder. From the
repository root:

```powershell
uv run --python 3.13 --with MetaTrader5 --package aat-strategy-lab python tools/mt5/market_history.py export --from 2010-01-01 --timeframes 1m,5m,15m,30m,1h,4h,1d --chunk-days 7
```

The command prints the complete inventory before and after the export, plus
received/inserted/duplicate counts by symbol and timeframe. The default symbols
are EURUSD, GBPUSD, USDJPY, and XAUUSD. Use `--symbols EURUSD,XAUUSD` to limit
the scope or `--to 2026-12-29T00:00:00Z` to bound the end.

MT5 can return only the history available to its terminal/server and may be
limited by the terminal's **Max. bars in chart** setting. The exporter reports
what MT5 actually returned; it does not claim that a requested start date was
fully covered. Empty chunks are not represented as candles. After export,
inspect the per-symbol/timeframe first and last timestamps and gaps before
approving a backtest.

## Interpretation

- M1 is the required starting resolution for intraday and session strategies.
  M5/M15/H1/H4/D1 are also requested to support cross-timeframe studies.
- The broker's candle history is a closer price reference for Forexer than
  Yahoo's reference candles, but OHLCV alone is not a full execution simulation.
- Historical spread points are retained in raw captures but are not yet
  connected to simulated fills. The 1,002 bid/ask observations already captured
  in `market_data.spreads` remain available, but cover only the recorded
  interval.
- Commission remains unknown and must not be assumed to be zero. The imported
  Forexer cost rows remain unverified. Swap treatment also remains unverified.
- A Forexer backtest must continue to fail closed until its explicit cost model
  is reviewed. Do not treat successful candle ingestion as permission for
  paper/live trading.
