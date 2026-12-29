# Forexer MT5 market recorder

This recorder runs on the Windows machine where the logged-in Forexer MT5
terminal is running. It captures bid/ask quote changes and stores them in
`market_data.spreads`, using the existing Forexer instrument IDs created by
the snapshot importer.

## Safety boundary

- Attaches to the already logged-in terminal; it does not accept or store a
  login, password, investor password, or account funds.
- Requires the expected Forexer server and USD account.
- Refuses to run unless terminal algo trading is disabled and account
  `trade_expert` is false.
- Calls only read APIs: `terminal_info`, `account_info`, `symbol_info`,
  `symbol_info_tick`, `copy_ticks_range`, and `symbol_select`.
- Temporarily selects the four required symbols in Market Watch when needed,
  then restores their original selection state.
- Never sends, modifies, or cancels an order and does not change trading
  permissions.
- Stores only positive, valid bid/ask observations with a valid MT5 millisecond
  timestamp. The database `received_at` records when this process observed
  the tick.
- Repeated observations are deduplicated by instrument, tick timestamp, bid,
  and ask. The existing `market_data.spreads` table has no source column;
  provenance is therefore the Forexer-only instrument venue and the MT5 tick
  timestamp paired with ingestion time.
- At startup, the recorder reads a bounded 10-second overlap from MT5's
  available terminal tick cache (configurable up to 300 seconds). It does not
  fabricate older ticks. A stopped recorder can leave a coverage gap; restart
  time and inserted row counts should be monitored.

## Install and run (PowerShell)

Run from the repository root, with the MT5 terminal already open and logged
into the intended Forexer account. Keep `DATABASE_URL` in the protected local
environment; never paste it into chat or commit it.

Install the Windows MT5 package and recorder dependencies:

```powershell
py -3.13 -m pip install MetaTrader5 "SQLAlchemy>=2.0" "psycopg[binary]"
```

A one-cycle smoke run:

```powershell
if (-not $env:DATABASE_URL) { throw "DATABASE_URL is not configured" }
py tools/mt5/record_market_data.py --once --lookback-seconds 10
```

Continuous capture, polling once per second:

```powershell
py tools/mt5/record_market_data.py --poll-interval 1
```

Stop with Ctrl+C. The recorder prints inserted row counts per instrument.
Use `--poll-interval` between 0.2 and 30 seconds and `--lookback-seconds`
between 0 and 300 seconds. Plain `postgresql://` URLs are normalized to the
psycopg 3 SQLAlchemy driver. The terminal must remain
connected and the Windows host must remain awake. A one-second polling loop
does not guarantee one-second market coverage: MT5 supplies the tick history
available to its terminal, and outages or terminal disconnections create gaps.

## Verify coverage

```sql
SELECT
    i.symbol,
    COUNT(*) AS observations,
    MIN(s.ts) AS first_tick,
    MAX(s.ts) AS last_tick,
    COUNT(*) FILTER (WHERE s.bid IS NULL OR s.ask IS NULL) AS missing_quotes,
    COUNT(*) FILTER (WHERE s.ask < s.bid) AS crossed_quotes
FROM market_data.spreads s
JOIN market_data.instruments i ON i.instrument_id = s.instrument_id
WHERE i.venue = 'forexer'
GROUP BY i.symbol
ORDER BY i.symbol;
```

Also inspect gaps between consecutive observations before treating the data as
continuous historical spread coverage. The recorder captures MT5 bid/ask
updates, not historical OHLC bars, commissions, swap charges, execution
slippage, or guaranteed executable fills. These observations alone do not
approve paper or live trading.
