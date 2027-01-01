# Derivatives and Order-Book Market Data

**Status:** PRs #127–#128 and #131 integrated. Migration `0033_taker_flow_kind` is in main; no live data retrieval or user-database migration has been performed.  
**Governing authority:** `GOVERNING_SPECIFICATION_v1.2.md`.

## Scope

The current adapter targets Bybit V5 public linear contracts and spot markets for BTC/ETH. Inverse contract parsing is supported only where the unit is explicitly supplied. It does not submit orders or require API keys.

Official contracts used:

- [Get Open Interest](https://bybit-exchange.github.io/docs/v5/market/open-interest)
- [Get Long Short Ratio](https://bybit-exchange.github.io/docs/v5/market/long-short-ratio)
- [Get Orderbook](https://bybit-exchange.github.io/docs/v5/market/orderbook)
- [Get Recent Public Trades](https://bybit-exchange.github.io/docs/v5/market/recent-trade)
- [All Liquidation public WebSocket stream](https://bybit-exchange.github.io/docs/v5/websocket/public/all-liquidation)
- [Orderbook public WebSocket stream](https://bybit-exchange.github.io/docs/v5/websocket/public/orderbook)

## Normalized records

| Kind | Source contract | Stored value and unit |
|---|---|---|
| Open interest | `/v5/market/open-interest`, `openInterest`, `timestamp` | Numeric value; caller must explicitly supply the instrument unit because linear and inverse units differ |
| Long/short account ratio | `/v5/market/account-ratio`, `buyRatio`, `sellRatio`, `timestamp` | Long accounts / short accounts; both original shares retained in metadata |
| Funding rate | Existing `/v5/market/funding/history` parser | Rate, timestamp, category and symbol |
| Liquidation | `allLiquidation.{symbol}` WebSocket topic; `T,s,S,v,p` | Side, price and quantity; quantity unit is mandatory and source event identity is deterministic |
| Order book | `/v5/market/orderbook` snapshot | Full bid/ask levels, exchange timestamp, update/sequence IDs, quote-depth and imbalance |
| Taker flow | `/v5/market/recent-trade`; `execId`, `side`, `size`, `time` | `(taker buy size - taker sell size) / total sample size`; caller-supplied quantity unit; sample ID hash and trade counts retained |

### Unit and timestamp rules

- Open-interest units are never inferred from a symbol string. The parser requires an explicit unit.
- Linear/spot order-book quantity is converted to quote notional as `price × size`. Inverse contract depth uses the documented contract quote-value quantity rather than multiplying it by price. The category is mandatory for parsing.
- Liquidation quantity units are explicitly supplied by the caller; inverse contract quantity must not be mislabeled as base-asset quantity.
- Exchange observation time and database receipt time are stored separately. Both must be no later than the decision `as_of` for a record to be visible.
- Order-book snapshots are immutable observations. This adapter does not pretend a REST snapshot is a historical order-book series and does not reconstruct missing deltas.
- Order-book imbalance is `(bid quote depth - ask quote depth) / (bid quote depth + ask quote depth)`, bounded to [-1, 1]. Spread is derived from best bid/ask in basis points.
- Liquidation records preserve Bybit's `Buy` / `Sell` position-side semantics; they are not converted into aggressor trade side.
- Recent-trade records use Bybit's documented `side` as taker side. The endpoint returns the latest public-trade page and has no fixed start/end time parameters; the resulting imbalance is explicitly a sample statistic, not a 1m/5m/1h volume bar.
- The parser requires a caller-supplied quantity unit, hashes sorted execution IDs for idempotent sample identity, and marks a sample as potentially truncated when the response reaches the requested limit. Taker-flow evidence is considered fresh only for 300 seconds by the intelligence agent.

## Storage

Migration `0032_derivatives_market_observations` adds the observation and order-book tables. Migration `0033_taker_flow_kind` extends the observation-kind constraint to allow the normalized taker-flow sample without adding a new table:

- `market_data.derivatives_observations` for funding, open interest, long/short ratio and liquidation events; PR #131 adds `taker_flow_imbalance` as an allowed kind through migration `0033_taker_flow_kind`.
- `market_data.order_book_snapshots` for immutable depth snapshots.
- Unique keys for provider event IDs and same-timestamp observations to make retries idempotent.
- Source, venue, source version, market observation time, receipt time and metadata for lineage.

`ingest_derivatives_for_instrument` orchestrates the five REST requests, parses optional already-received liquidation WebSocket messages, and passes the raw evidence to `ingest_derivative_observations`. PR #131 adds the recent-trade sample as a fifth REST request and stores `taker_flow_imbalance` through migration `0033_taker_flow_kind`. It requires an explicitly seeded derivative instrument under `bybit_linear` or `bybit_inverse`; the existing `bybit` spot instrument is rejected rather than reused for a perpetual contract. `ingest_derivative_observations` writes raw payload captures, normalized observations and the ingest-run record in one transaction. `DataGateway` exposes only records whose observed and received timestamps are both visible at `as_of`. Order-book reads can enforce a maximum age.

## Deliberate non-actions

- No live Bybit request, WebSocket connection, extraction, backfill, Neon write or local database migration was run.
- No new credentials or API keys are required for these public market-data contracts.
- Parser, request-builder, orchestrator and PostgreSQL integration tests use synthetic fixtures only.
- Actual coverage, rate limits, timestamp freshness and venue permissions must be checked only after all non-backtest coding phases are complete, per specification v1.2.
