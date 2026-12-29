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

## Remaining work before research can use this in production

1. Build the context from the database and an explicit run configuration. The
   current API requires the caller to supply instrument specifications, cost
   models, account currency, FX book, and freshness policy. The research CLI does
   not yet construct this context automatically.
2. Add explicit FX source/venue selection when loading historical observations.
   A Yahoo FX series is reference market data, not Forexer execution data.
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
