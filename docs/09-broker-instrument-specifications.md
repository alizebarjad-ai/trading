# Broker instrument specifications and trading costs

## Scope

Migration `0019_broker_instrument_specs` adds two append-only, effective-dated
tables:

- `market_data.instrument_specs`: broker contract metadata such as digits,
  point, tick size/value, volume limits/step, stop/freeze levels, calculation
  mode, contract size, and profit/margin currencies.
- `market_data.instrument_costs`: commission and financing terms. Unknown
  commission or swap values are represented by SQL NULL, never by zero.

Existing `market_data.instruments`, `market_data.bars`, and
`market_data.spreads` are not rewritten. Existing Yahoo rows remain Yahoo
rows. A canonical symbol can exist at multiple venues; research configuration
must select the exact venue with `instrument_venues`.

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
  "fx_venues": ["yahoo"],
  "instrument_venues": {
    "EUR-USD": "forexer",
    "GBP-USD": "forexer",
    "USD-JPY": "forexer"
  },
  "require_broker_specification": true,
  "cost_models": [
    {
      "venue": "forexer",
      "symbol": "EUR-USD",
      "model": {
        "venue": "forexer",
        "asset_class": "forex",
        "spread_bps": 0.0,
        "commission_bps": 0.0,
        "slippage_base_bps": 0.0,
        "slippage_k_sqrt": 0.0
      }
    }
  ]
}
```

The example is a configuration-shape illustration, not an approved trading
cost model. In particular, zero spread and zero commission values must not be
used as production assumptions. Use an explicit, evidence-backed cost model
for each requested venue/symbol. Broker specification rows supply contract
size, volume step and volume limits when present.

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

The broker's XAUUSD base-currency field was reported as USD, with USD profit
and margin currencies. Do not model this CFD as an ordinary XAU/USD FX pair
or force an XAU base currency into the general instrument table without a
separate verified mapping.

## Historical spread status

The existing `market_data.spreads` table is retained. The local database
inspection on 2026-12-29 found zero observations for all seeded instruments.
The MT5 export contains only a live bid/ask snapshot, not historical spread
history. Therefore this work does not claim historical Forexer spread
coverage and does not silently substitute the snapshot for historical data.
Backtests using static spread assumptions must identify that limitation.

## Operational sequence

1. Back up the local database.
2. Apply Alembic migration `0019_broker_instrument_specs`.
3. Import the MT5 export as a versioned observation, preserving raw source
   fields and its observation/receipt timestamps.
4. Keep commission and swap unknown until broker documentation or actual
   demo execution evidence resolves them.
5. Collect timestamped bid/ask observations into `market_data.spreads`.
6. Enable broker-specific research only after exact venue selection, effective
   specification coverage, historical FX coverage, and explicit cost coverage
   are validated.

The migration is additive and contains no data seeding. It does not enable
trading, connect to the broker, or alter existing instrument records.
