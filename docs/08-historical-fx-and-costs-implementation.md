# Historical FX and instrument-specific costs

## Scope of this increment

This implementation adds point-in-time FX conversion and per-instrument cost
selection to both backtest execution paths, then exposes the same market context
to the research and validation pipeline. The context is injectable and strict:
it does not guess account currency, broker venue, instrument specifications, or
missing FX rates.

## Implemented

- `HistoricalFXBook` resolves direct, inverse, and deterministic cross-currency
  paths from timestamped observations.
- Both the observation timestamp and ingestion/receive timestamp must be no later
  than the requested decision time.
- Every FX edge is subject to an explicit maximum age. Missing or stale paths fail
  closed; there is no implicit 1.0 fallback for different currencies.
  Forex backtests also reject legacy scalar/per-symbol static `fx_rate` inputs and
  require a point-in-time `BacktestMarketContext`.
- `DataGateway.get_fx_rate_observations` reads close observations for an exact
  currency pair, preserving both `ts` and `received_at`.
- `BacktestMarketContext` binds instrument quote currencies, explicit
  venue/symbol cost models, account currency, FX history, and maximum FX age.
- Single-symbol and shared-account portfolio engines accept the same context.
  Entry sizing and Risk Kernel evaluation use entry-event FX; realized P&L and
  financing use exit-event FX; mark-to-market, gross exposure, and portfolio
  open-risk valuation use the FX rate visible at each event.
- The portfolio engine resolves contract size, lot step, volume limits, and
  transaction costs independently for each symbol. Its open risk is revalued as
  the account-currency conversion rate changes.
- The context is threaded through Optuna optimization, walk-forward folds,
  stress tests, sensitivity analysis, no-look-ahead checks, and
  `ResearchConfig.market_context`. Monte Carlo consumes the resulting
  account-currency trades/equity curve, so it does not independently resolve FX.
- Spread x3 stress scenarios multiply every instrument cost model in the context,
  rather than accidentally reusing the unstressed per-symbol models.
- Backtest result metadata records the resolved per-symbol cost models.
- Tests cover direct/inverse/cross conversion, future and late-arriving data
  exclusion, stale-rate rejection, identity conversion, exact cost resolution,
  time-varying FX, exit-time P&L conversion, and multi-symbol cost selection.

## PostgreSQL context builder and CLI

The research CLI can now build the context from the configured PostgreSQL database:

```powershell
py -m uv run --python 3.13 --package aat-strategy-lab python -m aat_strategy_lab research --symbols EUR-USD,GBP-USD,USD-JPY --timeframe 1h --as-of 2026-12-25T23:00:00Z --family mean_reversion --trials 15 --walk-forward-folds 3 --no-llm --no-persist --market-config config/forex-research.json
```

For Forex, `--market-config` is mandatory. The JSON file must define:

- `account_currency`: the actual account deposit currency.
- `max_fx_age_seconds`: maximum permitted age for every FX conversion edge.
- `fx_timeframe`: historical FX observation timeframe.
- `fx_venues`: ordered, explicit venue allowlist for FX conversion rates. The first configured venue with a unique instrument for a currency pair wins. Different venues are never mixed for the same pair.
- `cost_models`: a list of explicit entries. Each entry contains `venue`, `symbol`, and a complete `model` object accepted by `CostModel.from_dict`. Every requested trading instrument must have an exact venue/symbol entry. Forex entries must explicitly define `min_volume` and `max_volume`; `contract_size`, `lot_step`, base/quote currencies and account currency are bound to the selected instrument metadata and checked for conflicts.
- `instrument_venues` (optional): an explicit mapping from requested symbol to execution venue, for example `{"EUR-USD": "forexer"}`. When a symbol exists at multiple venues, the builder selects the unique venue implied by its configured cost model if exactly one is present; otherwise this mapping is required. This prevents a Yahoo reference instrument from being selected accidentally when the same canonical symbol also exists at Forexer.

The builder reads instrument metadata and historical FX closes from
`market_data.instruments` and `market_data.bars`. It filters FX observations
by the selected venue, timeframe, `ts <= as_of`, `received_at <= as_of`, and
complete/aligned intraday candles. It loads all configured FX pairs so the
historical resolver can construct direct, inverse, or cross-currency paths.
Ambiguous instrument mappings and missing per-symbol cost models fail closed.

The command above is only a usage shape, not a claim that the example symbols,
account currency, or cost values match a live account. Choose `--as-of` within
the actual historical data coverage; the database's most recent available bars
may be older than today's date. The CLI does not invent a Forexer model from
Yahoo data. Forexer costs must be entered only after they are read from the
logged-in MT5 terminal or verified broker specifications.

## Remaining work before research can use this in production

1. Populate and validate the explicit market configuration against the actual
   account and instrument specifications. The PostgreSQL builder and CLI wiring
   are implemented, but no user-specific configuration has yet been created or
   validated against the local database.
2. Validate the selected FX source's coverage and quality against the actual
   local history. A Yahoo FX series is reference market data, not Forexer
   execution data.
3. Connect historical bid/ask or spread observations to fill prices. Until that
   is complete, configured spread remains an explicit assumption, not historical
   execution evidence.
4. Define and validate broker cost configuration fields and units, including
   commission basis, swap long/short treatment, contract size, tick value, lot
   step, min/max volume, and account currency. Do not populate Forexer values
   until they are read from the logged-in MT5 terminal or official broker specs.
5. Add integration-level tests using the local PostgreSQL history, including
   USD/JPY conversion with real timestamps, cross pairs, missing/stale FX,
   mixed broker instruments, and point-in-time receive-time behavior.
6. Review golden fixture changes only after the new economic behavior and all
   affected reports are inspected.
7. Compare the resulting backtests with LEAN and then validate the exact Forexer
   demo instrument specifications and fills. This work does not itself authorize
   paper or live trading.

## Safety boundary

This increment does not claim Forexer cost parity, historical spread parity,
LEAN parity, or broker validation. It does not enable paper or live order
submission. No broker credentials or guessed contract specifications belong in
source control.
