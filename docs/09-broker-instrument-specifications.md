# Broker instrument specifications and trading costs

## Scope

Migration `0020_broker_instrument_specs` adds two append-only, effective-dated
tables:

- `market_data.instrument_specs`: broker contract metadata such as digits,
  point, tick size/value, volume limits/step, stop/freeze levels, calculation
  mode, contract size, and profit/margin currencies.
- `market_data.instrument_costs`: commission and financing observations.
  Commission remains NULL when the terminal does not expose it. Raw swap
  values may be stored as unverified observations; an unverified zero must
  never be treated as confirmed zero-cost financing.

Existing `market_data.instruments`, `market_data.bars`, and
`market_data.spreads` are not rewritten. The preceding migration
`0019_gold_asset_class` registers `gold` as an asset class, so XAUUSD is not
misclassified as an FX pair. This migration only adds broker specification and
cost tables. Existing Yahoo rows remain Yahoo rows. A canonical symbol can
exist at multiple venues; research configuration selects the broker with
`instrument_venues` and the historical OHLC source with `data_venues`.

## Point-in-time rules

A specification or cost row is visible only when:

- `effective_from <= as_of`;
- `effective_to IS NULL OR effective_to > as_of`; and
- `received_at <= as_of`.

The gateway chooses the latest effective row known by the requested as-of
timestamp. A specification recorded today cannot be used to claim that the
same contract terms applied to historical periods before its effective date.

## Research configuration

For a broker-specific Forexer run, configure the venue explicitly and require
a persisted broker specification:

```json
{
  "account_currency": "USD",
  "max_fx_age_seconds": 7200,
  "fx_timeframe": "1h",
  "fx_venues": ["forexer"],
  "data_venues": {
    "EUR-USD": "forexer",
    "GBP-USD": "forexer",
    "USD-JPY": "forexer"
  },
  "instrument_venues": {
    "EUR-USD": "forexer",
    "GBP-USD": "forexer",
    "USD-JPY": "forexer"
  },
  "require_broker_specification": true
}
```

The `data_venues` mapping chooses the historical OHLC source, while
`instrument_venues` chooses the broker whose contract specification and costs
apply to the backtest. These are deliberately independent even when both
currently select `forexer`; Yahoo data remains a separate venue and is never
silently substituted.

This is the venue/specification portion of the configuration only. A complete
research run must additionally provide an explicit per-symbol cost model.
Do not fill unknown spread, commission or swap values with zero to satisfy
validation. Until commission and financing terms are verified, the Forexer
cost model is incomplete and must not be presented as a broker-accurate
backtest.

## Current Forexer evidence and limitations

The read-only MT5 export supplied for this integration reported:

- Account currency USD, leverage 1:10, retail netting account.
- EURUSD and GBPUSD contract size 100,000; tick size/point 0.00001.
- USDJPY contract size 100,000; tick size/point 0.001.
- XAUUSD contract size 100 oz; tick size/point 0.01.
- Minimum/maximum/step volume 0.01 / 50 / 0.01.
- Commission was not exposed by the terminal symbol specification.
- Swap mode was reported disabled with zero swap values; broker terms still
  require independent confirmation before treating financing as zero.
- The terminal-level trading permission and expert-trading permission were
  disabled at export time. No live execution should be enabled from this data.

MT5 reports `currency_base=USD` for this CFD, while the canonical market
instrument is `XAU-USD` with USD quote currency. The generic FX base-currency
column is left NULL for gold; the raw MT5 field is retained for audit. Do not
model this CFD as an ordinary XAU/USD currency pair.

## Historical spread status

The existing `market_data.spreads` table is retained. The local database inspection on 2026-12-29 found zero persisted observations
for all seeded instruments. The initial Forexer cost configurations use a
separate live-chart sample, not historical spread coverage from this table.
The MT5 specification export contains only a current bid/ask snapshot.
Therefore this work does not claim historical Forexer spread coverage and
does not silently substitute a current snapshot for historical data. Backtests
using static spread assumptions must identify that limitation.

## Operational sequence

1. Back up the local database.
2. Apply Alembic migration `0020_broker_instrument_specs`.
3. Import the MT5 export after the migration:
   `py -m uv run --python 3.13 python tools/mt5/import_specs.py --input <path-to-forexer-mt5-specs.json>`
   The importer reads `DATABASE_URL`, uses the explicit symbol mapping in
   `tools/mt5/forexer-instrument-map.json`, and writes all four symbols in one
   transaction. It creates Forexer instrument identities without overwriting
   Yahoo rows or importing the live quote as historical spread.
4. Keep commission unknown and financing unverified until broker documentation
   or actual demo execution evidence resolves the terms.
5. Collect timestamped bid/ask observations into `market_data.spreads` with the read-only `tools/mt5/record_market_data.py` recorder. It requires terminal algo trading and account expert trading to remain disabled; it has not been run as part of this integration.
6. Enable broker-specific research only after exact venue selection, effective
   specification coverage, historical FX coverage, and explicit cost coverage
   are validated.

The migration is additive and contains no data seeding. It does not enable
trading, connect to the broker, or alter existing instrument records.
