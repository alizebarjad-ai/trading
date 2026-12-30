# AAT Data and Decision Flow

## 1. Market ingestion

```text
Venue / Source
  ├─ Forexer MT5: FX and XAUUSD
  ├─ Bybit: BTCUSD and ETHUSD
  ├─ FRED / ALFRED / official central banks
  ├─ CFTC and other positioning sources
  └─ vetted news and sentiment sources
        |
        v
Raw payload + source metadata + ingestion_run
        |
        v
Validation / deduplication / anomaly and gap checks
        |
        v
Canonical instrument mapping (instrument_id + venue)
        |
        v
market_data.bars / spreads / releases / news / feature_store
```

Raw evidence is retained according to the existing data-retention design. Re-ingestion is not a default repair strategy. Existing local Forexer and Bybit history must be inventoried read-only before any backfill is considered.

## 2. Point-in-time read contract

Every decision at timestamp `T` must only see:
- bars with close timestamp `ts <= T`;
- bars received no later than `T`;
- releases/news with `published_at <= T` and `received_at <= T`;
- features derived exclusively from those visible inputs.

The existing `DataGateway` enforces these conditions in its bar, release, and news reads. Consumers must pass a canonical `instrument_id`; resolving a symbol must include the intended venue. Do not use a first-match lookup when multiple venues can contain the same symbol.

## 3. Analysis flow

```text
Analysis request (instrument_id, timeframe, as_of)
  -> data freshness and coverage gate
  -> feature and context assembly
  -> parallel specialist agents
       technical / price action / session / regime
       macro / fundamental / news / sentiment
       correlation / volatility
  -> ML inference (direction / regime / volatility / return distribution)
  -> output schema and evidence validation
  -> Chief Intelligence
       conflicts + horizons + missing/degraded agents
       directional probabilities or abstention
  -> persisted graph run, agent messages, model refs and evidence
```

A missing or degraded critical input must remain visible. A partial analysis must never be represented as a complete consensus.

## 4. Research and backtest flow

```text
Agent + ML evidence
  -> Strategy Research hypothesis
  -> strategy family and explicit economic/behavioral rationale
  -> generated immutable strategy version
  -> AST/sandbox validation
  -> venue-specific historical dataset
  -> versioned cost model
  -> chronological / purged walk-forward evaluation
  -> robustness, stress, multiple-testing and untouched OOS gates
  -> candidate / rejected decision with full run metadata
```

Each run records instrument identity, venue, timeframe, data version, feature version, strategy version, parameter set, cost model version, execution assumptions, and validation report. Cost fields that cannot be measured or bounded conservatively must not default to zero.

For Forexer, historical OHLC source and broker contract source are independent:
`data_venues` selects the venue that supplies bars; `instrument_venues`
selects the broker whose contract specification/cost metadata is applied.
The gateway reads broker specifications and cost observations only when
`effective_from <= as_of`, the effective window is open, and
`received_at <= as_of`. A snapshot imported today cannot be treated as
historically known contract metadata for older bars. Unverified specification
or cost rows remain explicitly unverified; commission and financing cannot
silently become zero-cost assumptions.

## 5. Opportunity and execution flow

```text
Validated strategy + current analysis + ML distribution
  -> executable entry / stop / target plan
  -> net expected value after venue costs
  -> uncertainty, expiry, regime and session compatibility
  -> portfolio exposure and capacity
  -> Risk Kernel signed decision
  -> Execution idempotency + broker adapter
  -> acknowledgement / fills / protective stop
  -> reconciliation and restart recovery
```

The opportunity engine proposes and ranks. Risk Kernel alone approves or rejects. Execution rejects unsigned, stale, duplicated, or unknown-risk decisions. Unknown submit status is reconciled before retry.

## 6. Learning and feedback

```text
Prediction + agent evidence + strategy/model versions
  + entry/exit/fills/costs/MAE/MFE/exit reason
       -> realized outcome and attribution
       -> forecast calibration and strategy/regime analysis
       -> drift / degradation alerts
       -> retraining or strategy-improvement candidate
       -> OOF/OOS and robustness gates
       -> paper/forward evaluation
       -> controlled promotion or rejection
```

No online weight mutation or active-version replacement occurs during live trading. All candidate decisions are auditable and reversible.

## 7. Required lineage fields

At minimum, persist:
- `source`, `published_at`, `received_at`, `observed_at`, `data_version`, `ingestion_run`;
- `instrument_id`, `symbol`, `venue`, `timeframe`, `as_of`;
- `feature_set_version`, `agent`, `agent_version`, `model_ref`;
- `strategy_id`, `strategy_version`, `cost_model_version`, `backtest_run_id`;
- `opportunity_id`, `risk_decision_id`, `order_id`, `fill_id`, `trade_id`.

The exact storage mapping must follow existing migrations and contracts. This document does not authorize adding duplicate tables or altering historical records.
