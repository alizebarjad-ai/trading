# Historical FX and instrument-specific costs

## Scope of this increment

This branch introduces the first reusable building blocks for the next backtest
correctness milestone. It does **not** yet switch the backtest engine or research
cycle to historical FX and per-symbol costs.

## Implemented

- `HistoricalFXBook` resolves direct, inverse, and deterministic cross-currency
  paths from timestamped observations.
- Both the observation timestamp and ingestion/receive timestamp must be no later
  than the requested decision time.
- Every FX edge is subject to an explicit maximum age. Missing or stale paths fail
  closed; there is no implicit 1.0 fallback.
- `DataGateway.get_fx_rate_observations` reads close observations for an exact
  currency pair, preserving both `ts` and `received_at`.
- `resolve_instrument_cost_model` requires an exact venue/symbol configuration.
  It intentionally has no asset-class or cross-venue fallback.
- Unit coverage has been added for direct/inverse/cross conversion, future and
  late-arriving data exclusion, stale-rate rejection, identity conversion, and
  strict cost-model resolution.

## Not yet implemented

The following work is required before the feature can be used to approve any
strategy result:

1. Thread an FX conversion series through single-symbol and portfolio backtests.
   Entry sizing must use the entry-time rate; realized P&L must use the exit-time
   rate; mark-to-market equity must use the rate available at each mark.
2. Pass FX series into Risk Kernel evaluation and portfolio notional/open-risk
   calculations. Remove the remaining constant-rate execution path for
   non-account-currency quote assets.
3. Resolve one cost model per instrument in research, optimization, walk-forward,
   Monte Carlo, sensitivity, stress, and portfolio paths. Every path must use the
   same instrument-specific model map.
4. Define and validate broker cost configuration fields and units, including
   commission basis, swap long/short treatment, contract size, tick value, lot
   step, min/max volume, and account currency. Do not populate Forexer values
   until they are read from the logged-in MT5 terminal or official broker specs.
5. Connect historical spread observations to fills. Until that is complete,
   configured spread remains an explicit assumption, not historical execution
   evidence.
6. Add end-to-end regression tests for USD/JPY P&L conversion at entry/exit,
   changing FX rates during an open trade, cross pairs, stale FX rejection,
   mixed-symbol cost maps, and no-look-ahead parity.
7. Run the full repository CI and compare the golden fixture only after the
   economic behavior and all affected reports have been reviewed.

## Safety boundary

This increment does not claim Forexer cost parity, historical spread parity,
LEAN parity, or broker validation. It does not enable paper or live order
submission. No broker credentials or guessed contract specifications belong in
source control.
