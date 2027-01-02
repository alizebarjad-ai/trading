# AAT Implementation Matrix

**Snapshot:** main commit `d0021319aa708063bc3282415b9e0517c308a510`, inspected 2027-01-02. Governing authority: `GOVERNING_SPECIFICATION_v1.2.md`. Historical sections below retain their original dates; the final reconciliation section is authoritative for current main.
**Important:** statuses describe source-level evidence only. They do not certify local database state, running deployment, live connectivity or profitability.

Status vocabulary: `NOT_STARTED`, `DESIGNED`, `IMPLEMENTED`, `IN_REVIEW`, `INTEGRATED`, `VERIFIED`, `PRODUCTION_READY`, `BLOCKED`.

| Capability | Code / evidence | Status at inspected ref | Gap / next proof |
|---|---|---|---|
| Canonical data contracts and point-in-time bars | `libs/data/.../gateway.py::get_bars` | INTEGRATED | prove every consumer selects exact instrument and venue |
| Instrument metadata by venue | `gateway.py::get_instrument(symbol, venue)`, `aat_intel.service.resolve_instrument`, correlation and signal contracts | INTEGRATED (PR #120 exact-ID correlation; PR #122 exact-ID coordinator resolution and venue verification) | audit remaining consumers and provide production resolver wiring for every runtime caller |
| Bybit historical ingestion | `libs/markets/crypto` | VERIFIED (historical repo status) | confirm current local coverage read-only |
| Bybit derivatives market data | `aat_crypto/derivatives.py`, `aat_crypto/derivatives_ingest.py`, migration `0032_derivatives_market_observations`, `DataGateway.get_derivative_observations` | INTEGRATED (PR #127, merge `fc2b675`): funding, OI, long/short account ratio, liquidation events, immutable order-book snapshots, explicit product/Venue identity and point-in-time storage | no live extraction or user DB migration; verify account permissions and actual coverage only after all non-backtest coding phases |
| Bybit taker flow | `aat_crypto.derivatives.fetch_recent_trades`, `parse_recent_taker_flow`, `DerivativesAgent`; PR #131 | INTEGRATED (merge `222d3cd`): official recent-trade page, taker-side imbalance, explicit quantity unit, sample hash/boundaries/truncation, 300s freshness gate and additive migration 0033 | sample is not a fixed-time volume series; verify source availability and unit per contract before any live ingestion |
| Bybit order-book depth | `aat_crypto/derivatives.py::parse_orderbook_snapshot`, `market_data.order_book_snapshots`, `DataGateway.get_order_book_snapshot` | INTEGRATED (PR #127): immutable quote-depth, spread, imbalance, update/sequence IDs and freshness gate | no delta reconstruction or historical-depth claims; operational coverage remains unverified |

| Derivatives intelligence agent | `aat_intel/agents/derivatives.py`, crypto-only graph wiring; PR #128 | INTEGRATED (evidence-only; exact Bybit derivative instrument, PIT observations, order-book freshness and optional degradation) | add new source-backed derivative features only when their contract and storage semantics are verified |
| Cross-market correlation / lead-lag | `aat_intel/agents/correlation.py`, `aat_data/cross_market.py` | INTEGRATED (venue-qualified instrument identity, PIT aligned bars, correlation shifts, lead-lag, divergence, contagion and PR #129 FX relative momentum) | position-based portfolio currency exposure using contract sizes and PIT FX conversion; Gold positioning/ETF and supply-demand evidence; avoid mixing venues |
| FX currency strength | `aat_data.cross_market.fx_currency_strength`, correlation agent; PR #129 | INTEGRATED (merge `91f502a`): venue-scoped pair log-return contributions, explicit source IDs and window timestamps; minimum two distinct pairs per currency; thin currencies withheld | expand verified pair coverage; scores are context-only and are not a portfolio position-exposure map or trade signal |

| Forexer historical ingestion | existing `market_data.bars`, `tools/mt5/market_history.py`, history/inventory audit | PARTIAL (history already present; read-only audit integrated) | do not re-extract; verify source, timeframe coverage, received_at, gaps and incremental-ingestion behavior against local DB |
| Risk-context FX conversion | `aat_risk.context_loader._fx_rate_quote_to_base` | IMPLEMENTED: exact `forexer` venue, closed `1h` bars, `received_at <= as_of`, maximum age of two bars; missing, ambiguous or stale rates and missing currency codes fail closed; no Yahoo fallback | verify local Forexer H1 coverage read-only after the non-backtest coding freeze; no new extraction |
| Historical spread access | `DataGateway.get_spread(s)/get_spread_history`, migration `0024_spread_source_provenance`, MT5 recorder | INTEGRATED for newly recorded Forexer ticks (source + schema version); legacy rows remain provenance-unknown | add equivalent source lineage to other spread writers; validate source freshness and cost consumption |
| Technical analysis agent | `aat_intel/agents/technical.py` | INTEGRATED | expand feature/structure coverage and evidence lineage |
| Market regime agent / HMM | `aat_intel/agents/regime.py`, `aat_ml/regime.py` | INTEGRATED | OOS stability and current model promotion evidence |
| Direction LightGBM | `aat_ml/direction.py`, `train.py`, `agents/direction.py` | INTEGRATED (PR #35 training resolves explicit venue and stores inactive candidates) | full rolling OOS report, economic gate and controlled promotion/inference evidence |
| Chief intelligence | `aat_intel/graph/build.py` | INTEGRATED (PR #125: calibrated-model-only directional vote, explicit abstention, context preservation) | connect downstream strategy runtime and preserve calibrated probability/context-confidence separation |
| Chief directional probability semantics | `aat_intel/graph/build.py::_vote`, `_technical_regime_context`, `tests/unit/test_analysis_graph.py` | INTEGRATED (PR #125, commit `8eb2172`): only a successful Direction Model with model provenance can produce numeric probabilities; technical/regime are context-only; news contradictions adjust decision confidence separately | retain strict distinction between calibrated probability and contextual confidence in all downstream consumers |
| Macro / FRED / CFTC | `aat_fred`, `aat_fred/calendar.py`, `aat_fred/cftc.py`, `agents/macro.py` | INTEGRATED: official calendar adapters for Fed/FOMC, BLS (CPI/employment/NFP/PPI/JOLTS), BEA (GDP/PCE), ECB, BOE, BOJ (MPM/Outlook/Opinions/Minutes), Eurostat, ONS Japan Statistics Bureau CPI and Cabinet Office quarterly GDP; date-only precision is preserved where sources do not publish an exact time; immutable content-hash snapshots retain source observation timestamps and cancellation/provisional status | live provider connectivity/entitlement remains unverified; Japan labor and non-CPI statistics schedules are not yet integrated; actual/consensus source adapters and ALFRED vintage proof remain separate gaps; gold ETF flow and physical supply/demand observation contracts are now integrated as point-in-time evidence, but no ETF/supply provider is connected and no directional score is inferred from incompatible units |
| Fundamental analysis | `agents/fundamental.py`, SEC pipeline; FX/gold drivers in `agents/macro.py` | IMPLEMENTED (equity fundamentals; FX/gold macro context) | distinguish fundamental valuation from macro context; extend structured gold supply/demand and official FX release coverage |
| News / sentiment | `agents/news.py`, `sentiment.py`, `aat_news.finbert`, migration 0021 | INTEGRATED (optional local FinBERT inference, explicit sentiment confidence and coverage; deterministic fallback retained) | calibrate confidence against labeled news, improve event impact validation and source freshness/quality |
| Licensed news provider adapters | `aat_news/providers.py`, `aat_news/cli.py`, `docs/09-licensed-news-providers.md` | INTEGRATED (PR #126, merge commit `47ffb25`): LSEG Data Library/Reuters adapter; configurable Bloomberg BLPAPI client; disabled by default; headline-only retention by default | exact account queries, SDK/session credentials and live entitlement test after coding is complete; no extraction yet |
| News provider provenance / corrections | migration `0031_news_provider_provenance`, `aat_news.sync`, `DataGateway.get_news`, `event_impact.py` | INTEGRATED (PR #126): provider ID/version/language/content type/metadata stored; exact duplicates preserve provider observations; revised versions supersede stale reads | add deeper syndication/correction validation and provider-specific query coverage |
| Session analysis | `aat_data.sessions`, `aat_intel.agents.session`, `graph/build.py` | INTEGRATED (PR #123 plus PR #140: FX/Gold retain 17:00 New York; Crypto uses UTC midnight and emits non-tradable session candidates) | exchange-specific hours/holidays, distinct Crypto-native families and OOS cohorts after backtest resumption |
| Price Action / market structure | `aat_data.price_action`, `PriceActionAgent`, `price_action_structure` generator family; PRs #39/#44/#59 | INTEGRATED (context-only agent + causal MTF confluence, swing-confirmed structure, BOS/CHoCH quality, clustered supply/demand zones, FVG/OB lifecycle and candle metrics) | calibrated feature scoring, active research batch wiring and OOS validation |
| Meta-Learner | `aat_ml/meta_model.py`, `meta_features.py`, `meta_training_data.py`, `meta_labels.py`, `meta_training_dataset.py`, `meta_training_runner.py`, `meta_evidence.py`, `meta_walk_forward*.py`, `meta_inference.py`, `registry.py`; migrations `0022`–`0029`, proposed `0037_meta_inference_logs` | PHASE 6 CODE PATH IMPLEMENTED (current branch): canonical shared feature assembler; automatic immutable PIT snapshot capture; provenance-checked fee-adjusted outcome labels; trusted dataset reconstruction; exact Direction/Regime OOF evidence; explicit inactive-candidate training runner; purged multi-fold evaluation and baseline-relative calibration acceptance; fail-closed drift reports; advisory-only inference with append-only feature/schema/vector fingerprints | no training or walk-forward job has been run; actual label/cost observations must be supplied from trusted sources; current local G10 found Forexer commission/swap unknown and unverified, so those rows cannot become eligible labels; candidate activation/promotion remains blocked pending separate after-cost economic evidence and authorized later validation; inference logs migration is not applied to any user database |
| Volatility / return distribution models | model modules require per-model audit | DESIGNED | end-to-end training and inference proof |
| ADX / Directional Movement | `aat_strategy_lab.blocks` + deterministic generator: Wilder-smoothed +DI/-DI/DX/ADX, warm-up state, ADX threshold, ATR stops and directional-reversal exits; family `adx_trend` | IMPLEMENTED IN CODE; CI validated; performance evaluation paused | after the user resumes backtest work, validate indicator parity and evaluate across Forexer FX, XAU-USD and Bybit crypto with costs and walk-forward gates |
| Strategy family catalogue | `aat_strategy_lab/blocks.py`, `generator.py`, `aat_data/session_patterns.py` | IMPLEMENTED (12 unique family/template pairs; PR #140 adds UTC-day Crypto Session & ADR; PR #141 separates ATR-normalized Momentum from Trend Following) | Session families consume explicit, venue/timezone-correct `session_context`; analysis candidates remain non-tradable and cannot become StrategySignals without calibrated probability, net expected value and expiry; backtest-engine adapter and batch evaluation remain paused |
| Strategy discovery | `aat_strategy_lab/registry.py`, `aat_strategy_lab/blocks.py`, `aat_strategy_lab/generator.py`, `aat_intel/strategy_candidates.py` | PARTIALLY INTEGRATED (PR #63 hypothesis bridge; PR #140 Crypto session candidates; PR #141 adds exact-instrument/timeframe discovery, context gating, unique family-template mapping and parameter-schema descriptors) | production invocation/orchestration and candidate-to-StrategySignal promotion remain in Phase 7; candidates still lack calibrated probability, net expected value and expiry |
| Backtest / validation | strategy-lab engine, portfolio_engine, walkforward, market_context_factory, costs | INTEGRATED at code level; not revalidated against local data | PAUSED at the user's direction until all other development phases are complete; no backtest runs, research-batch changes or backtest-engine edits during the pause |

| Contract-sized realized/unrealized PnL and financing | `engine.py`, `portfolio_engine.py`; PR #38 | INTEGRATED with regression coverage in both engines | regenerate Forex/Gold performance reports produced before the correction |
| Bybit BTC/ETH Spot research configuration | `configs/research/bybit_crypto_spot_1h.json`, `market_context_factory.py`, `run_forexer_h1_research.ps1`; PR #40 | INTEGRATED; provisional costs | OOS/walk-forward and fee stress are deferred until the user resumes backtest work; no re-extraction |
| StrategySignal aggregation / coordinator | `signal_aggregator.py`, `strategy_signal_adapter.py`, `signal_aggregator_adapter.py`, `signal_coordinator.py` | CONTRACT HARDENED (PR #122: canonical instrument ID + venue carried end-to-end; exact UUID resolution and venue mismatch rejection) | no production Strategy Engine → StrategySignal → aggregator → coordinator orchestration is proven; runtime wiring and economic validation remain required |
| Opportunity Engine | `opportunity_engine.py`, `economics.py`, `market_context.py` | PARTIALLY HARDENED (PR #33 merged) | economics helper validates broker costs, contract size, volume step and PIT FX; not yet connected to runtime opportunity ranking; legacy EV path and calibrated-probability evidence remain blockers |
| Portfolio / Risk Kernel | `libs/portfolio`, `libs/risk_kernel`, `apps/risk-kernel` | INTEGRATED | prove full opportunity-to-risk request path and live operational controls |
| Execution state machine / Paper | `libs/execution`, `apps/execution` | INTEGRATED | continuous paper evidence and broker-specific Forexer adapter |
| Forexer broker specifications | `0020_broker_instrument_specs`, `aat_data.gateway`, `market_context_factory`, `tools/mt5/import_specs.py` | CODE INTEGRATED / NOT OPERATIONAL | inspect local Alembic revision, backup, apply migration only after approval, import report, validate effective/received windows; current snapshot is not historical contract evidence |
| Forexer MT5 order adapter | `libs/execution`, Forexer broker integration still absent | BLOCKED | implement broker submit/modify/cancel/reconcile contract and paper-only validation; keep live disabled |
| MT5 read-only operations | `tools/mt5/export_specs.py`, `tools/mt5/record_market_data.py` | CODE INTEGRATED / NOT RUN | run only with terminal algo trading disabled; verify persisted spread freshness and coverage; no orders |
| Bybit execution adapter | adapter set must be checked against current code and account mode | DESIGNED | verify implementation, permissions, reconciliation, no withdrawal scope |
| Trade outcome / learning loop | PR #162: `aat_ml.trade_learning`; migration `0038_trade_outcome_learning`; exact entry-decision/meta-row/inference lineage; immutable fill-to-position links; append-only commission/financing events and full-period coverage; fill receipt/fee provenance; contract-sized closed-position aggregation; fee-adjusted Meta labels; strategy-scoped drift proposals | CODE PATH INTEGRATED; OPERATIONAL EVIDENCE BLOCKED | apply migration only after user DB backup/approval; existing positions without entry-decision lineage remain unattributable; unreported fees require verified commission-ledger coverage; quote-currency conversion gaps or unverified financing coverage block labels; no training/promotion is executed; candidate remains inactive |
| Dashboard | `apps/dashboard` | IMPLEMENTED (skeleton) | add real agent/ML/opportunity/research/trade-learning views; no synthetic values |

## Highest-priority non-backtest development sequence

1. Session strategy family templates now exist for London momentum, New York continuation and prior-day liquidity-sweep reversal. They consume the timezone-aware `analyze_sessions` payload through an explicit `session_context`; engine/batch wiring and performance evaluation remain deferred during the backtest pause.
2. Economic calendar code coverage is integrated for Fed/BLS/BEA, ECB/BOE/BOJ, Eurostat, ONS and Japan CPI, with point-in-time snapshot timestamps and fixture coverage. Live provider connectivity, Japan labor/non-CPI schedules and actual/consensus adapters remain explicitly unverified or separate; do not mark the entire Economic Intelligence phase complete.
3. Complete structured gold fundamental context: ETF flows, supply/demand and official source lineage.
4. PR #129 adds venue-separated FX relative momentum from stored bars. Still required: a position-based currency exposure map using actual contracts and PIT FX conversion, broader FX pair coverage, and relevant Gold positioning/ETF/supply-demand evidence. Bybit funding/OI/liquidations are integrated; taker-flow remains unavailable without source-backed observations.
5. PR #124 wires successful graph envelopes and point-in-time market observations into observable MetaTrainingRow persistence, and permits exact-scope active-model inference as advisory-only. Remaining work is trusted outcome labeling/OOF generation, calibration, drift monitoring and retraining proposals; candidate activation remains blocked pending walk-forward, baseline-relative and after-cost economic evidence.
6. Specialist-agent evidence now has a callable hypothesis-generation bridge (PR #63 merged); complete ML evidence integration and safe candidate-selection/runtime wiring without invoking paused optimization or backtesting.
7. **Trade outcome attribution/drift code integrated (PR #162).** Remaining operational proof is limited to migration 0038 on an approved backed-up DB, exact linked closed Paper/recorded positions, complete reported fees and verified financing coverage. The advisory cycle writes immutable labels/proposals only; candidate training and promotion remain separate explicit gates. Keep Live disabled.
8. Only after the preceding non-backtest phases are complete, remind the user to resume backtest corrections and validation. Do not run backtests, modify research batches or change the backtest engine before that resumption.

## Verification policy

No capability moves to `VERIFIED` or `PRODUCTION_READY` based solely on a class, file, passing unit test, or documentation claim. Require evidence from the actual configured data source and integration path. CI validation is recorded per merged change; source-level status still does not certify local database state, live connectivity, or profitability.


## Branch reconciliation update — 2026-12-30

The primary strategy/backtest, FX conversion, historical-data audit, Forexer
research configuration, broker-specification, MT5 exporter and read-only spread
recorder work have been integrated into main (PRs #3, #4, #19, #22, #23, #28, #30). The competing 0019
migration was resolved by sequencing broker specifications as 0020 after
gold asset-class migration 0019. The migration and importer have not been run
against the local database. Read-only MT5 export and bid/ask recording tools are integrated by PR #30,
but have not been executed against the user's terminal/database. No live
execution is enabled.


## Governing specification / Phase 1 corrections — 2026-12-30

| Capability | Code / evidence | Main-branch status after PR #40 | Gap / next proof |
|---|---|---|---|
| Point-in-time macro release eligibility | `aat_data.gateway.DataGateway.get_releases`; `aat_fred.sync` payload flag | PR #35 filters explicit `usable_for_point_in_time=false` releases | ALFRED API-key coverage is still required for true historical vintages; estimated fallback must remain excluded from PIT decisions |
| Model candidate promotion safety | `aat_ml.train.train_symbol`, `aat_ml.registry` | PR #35 stores HMM/LightGBM as inactive candidates; no automatic activation on training | implement full walk-forward, baseline-relative, regime and after-cost acceptance evidence before promotion |
| Instrument venue selection in ML training | `aat_ml.train.DEFAULT_INSTRUMENT_VENUES`, `instrument_id_for` | PR #35 maps Bybit BTC/ETH and Forexer FX/XAU explicitly; ambiguous lookups reject | keep venue explicit in all trainers, feature pipelines and research consumers |
| Broker contract-size enforcement | `market_context_factory.py`, `market_context.py`, `risk_adapter.py`, single- and multi-symbol engines | INTEGRATED (PRs #36–#38) | verify local migration/spec import and historical effective windows; broker snapshot remains unverified until validated |
| Dedicated Price Action graph agent | `aat_data.price_action`, `aat_intel.agents.price_action`, graph build; PR #39 | INTEGRATED (context only; excluded from directional vote) | multi-timeframe confluence and zone lifecycle; performance evaluation paused |
| Independent Price Action strategy | `price_action_structure` generator family; PR #44 | INTEGRATED; not added to H1 research batch | performance evaluation deferred until backtest pause is lifted |
| Point-in-time News Event Risk Agent | aat_fred.calendar, aat_data.gateway.get_releases, aat_intel.agents.event_risk, LangGraph; current change | INTEGRATED as advisory context only; Normal/Caution/Restricted/Blocked, currency relevance, precise vs date-only event handling, published/received-time eligibility | execution-level entry gating, asset-specific policy calibration and outcome-based thresholds remain pending Phase 7 / later validation |
| Dedicated Session / ADR graph agent | `aat_data.sessions`, `aat_intel.agents.session`, graph build; PR #43 | INTEGRATED (context only; excluded from directional vote) | explicit London/NY generated families and feature coverage; evaluation paused |



## PR #40 multi-market research update — 2026-12-30

- Bybit Spot BTC/ETH now has an explicit per-symbol venue/cost configuration; crypto backtests and research fail closed without a point-in-time Market Context.
- The seeded Bybit cost assumptions are proxies (5 bps spread, 5.5 bps commission per side, modeled slippage), not verified historical spreads or the user's account fee tier. USD/USDT parity and zero Spot funding are explicit assumptions.
- The H1 batch includes eight strategy families, including ADX Trend, across Forex, Gold and Crypto. The batch has not yet been run against the user's local database in this session.
- Forex/Gold backtests before contract-size PnL correction are invalid for profitability assessment and must be regenerated. Do not re-extract historical bars.


## PR #39 Price Action status — 2026-12-30

| Capability | Main-branch evidence | Status | Remaining proof |
|---|---|---|---|
| Causal Price Action Engine | `libs/data/src/aat_data/price_action.py` | INTEGRATED | validate all features across Forexer FX, XAU and Bybit; expand MTF and zone lifecycle |
| PriceActionAgent in LangGraph | `libs/intelligence/src/aat_intel/agents/price_action.py`, `graph/build.py` | INTEGRATED as contextual-only evidence | calibrate feature usefulness before any directional vote; currently explicitly excluded |
| Independent Price Action strategy | `price_action_structure` required by governing specification | NOT IMPLEMENTED | add generated strategy, configurable scoring and OOS walk-forward evidence |
| Session & ADR specialist agent | current session utilities/helpers | NOT INTEGRATED | independent engine, agent, session/ADR filters and generated families |

PR #39 CI passed, including integration tests proving the agent is present in the analysis graph and its output is not used as a directional vote. This does not prove trading edge or complete Phase 2.


## Session and Price Action specialist status — main commit 07af925 / PR #44 — 2026-12-30

| Capability | Main-branch evidence | Status | Remaining proof |
|---|---|---|---|
| Session & ADR Engine | `libs/data/src/aat_data/sessions.py` | INTEGRATED; timezone/DST-aware, overlapping sessions, 17:00 New York rollover, ADR excludes current day | validate instrument-specific sessions, holiday calendars and DST boundary cohorts |
| SessionAgent | `libs/intelligence/src/aat_intel/agents/session.py`, graph build | INTEGRATED as contextual-only evidence | independent Session strategy families and OOS evidence; no directional vote today |
| Price Action structure strategy | `price_action_structure` template in Strategy Generator; PR #44 | INTEGRATED with causal swing confirmation and configurable evidence scoring | add MTF confluence, zone lifecycle, H1 batch wiring and OOS validation |
| Session-specific generated strategies | existing session helpers and Asia/session ADR templates | PARTIAL | independent London momentum, New York continuation and session reversal families |

Main commit 07af925 passed CI. PR #44 passed lint, type-check, unit/contract/property tests, integration tests and dashboard build. These checks do not prove profitability. The H1 research batch has not been run on the user's local database in this session; no data was re-extracted.


## User-directed backtest pause — 2026-12-30

- The user explicitly requested that all backtest work stop until the remaining non-backtest development phases are complete.
- Do not run backtests, modify the research batch configuration, change the backtest engine, or re-extract historical data during this pause.
- PR #38 and PR #40 were merged into main by another process after the stop request. No further backtest work is authorized by those merges.
- After the remaining phases are complete, remind the user to return to backtest corrections and validation. Live execution remains disabled.


## Session strategy family implementation — implemented; evaluation deferred

Three independent generator families have been added: `london_momentum`, `new_york_continuation`, and `session_reversal`. Each consumes an explicit `session_context` payload shaped from the timezone-aware Session Engine output. London momentum requires a confirmed Asia range, London expansion, directional candle and remaining ADR. New York continuation requires the London session to be complete (no London/NY overlap at decision time), a directional break of the London range and remaining ADR. Session reversal requires a sweep and reclaim of the previous forex trading day's high/low with a rejection wick.

These are generated strategy templates, not evidence of a profitable edge. The current backtest engine does not inject `session_context`; no engine or research batch changes were made because the user explicitly paused backtest work. The templates are therefore not marked runtime-integrated or production-ready. Only CI validation is permitted; no manual tests or backtests were run.


## Agent-to-strategy hypothesis bridge — merged PR #63 (main commit 3da9056)

A new non-execution adapter, `aat_strategy_lab.agent_hypotheses.generate_agent_hypotheses`,
converts successful specialist `AgentMessage` records from one analysis graph run
into deterministic, traceable `AlphaHypothesis` objects. It preserves graph/run identity,
agent and model versions, source message IDs, input release/data-version references,
evidence references, instrument, asset class, timeframe and analysis timestamp.
It rejects mixed graph runs, duplicate agents, inconsistent analysis timestamps,
future messages and evidence published after the analysis cutoff.

Directional trend hypotheses require at least two agreeing independent sources
among Technical, Market Regime and calibrated Direction Model. Price Action
structure requires independent directional corroboration. Session/ADR hypotheses
require an active session, at least five completed ADR samples and no more than
85% ADR consumption. Macro, news, sentiment, event-risk, correlation and
fundamental messages are retained as contextual lineage only; they cannot create
a directional hypothesis on their own.

Status: MERGED and CI-VERIFIED as a callable hypothesis-generation boundary; not yet wired
into the autonomous research runtime. Runtime wiring is intentionally deferred
because the existing research cycle invokes optimization and backtesting, which
remain paused at the user's direction. This change does not edit the backtest
engine, research batches, or historical data.


## ALFRED vintage visibility correction — merged and CI-verified (PR #64)

ALFRED `realtime_start` is date-granular and does not provide an intraday publication timestamp. Treating its date as midnight UTC could expose a value before the source's release occurred. The adapter now delays date-only vintage visibility to the next UTC day boundary; the DataGateway also applies this rule to legacy rows already stored with vintage-date midnight. Estimated FRED lags remain excluded from point-in-time reads. This is a conservative availability policy, not an assertion about the exact intraday release time.


## Meta-Learner artifact portability — merged PR #65, CI-verified

The MetaLearner now exports and restores a versioned JSON artifact without Python pickle:
- LightGBM models use native Booster model text.
- The NumPy logistic fallback stores finite numeric weights and bias.
- Calibration parameters, feature configuration, model reference and training metrics are preserved.
- Unknown artifact versions, malformed JSON, unsupported model kinds and invalid numeric state fail closed.

This is an artifact-format foundation only. It does not yet register or activate a Meta-Learner candidate, add a runtime Agent, connect the output to opportunity ranking, or implement drift monitoring. Those steps remain separate and must retain the user's backtest pause and live-execution disablement.


## Meta-Learner registry integration — merged PR #66, CI-verified

The versioned MetaLearner artifact now has explicit registry adapters:
- `save_meta_learner_candidate` persists the artifact, its chronological training metrics and evaluation report under the instrument/timeframe scope.
- Candidate persistence is hard-coded inactive; this API exposes no activation switch.
- `load_meta_learner_candidate` loads an exact registry version, verifies the artifact SHA-256 and model reference, and restores the learner.
- PostgreSQL integration coverage verifies prediction parity after registry round-trip and confirms the candidate remains absent from active-model lookup.

This is candidate storage/reload, not runtime inference integration or approval for promotion. PR #66 passed Ruff, formatting, type checking, architecture contracts, forbidden-import checks, unit/contract/property tests, PostgreSQL integration, secret scanning and dashboard type-check/build before merge. Walk-forward stability, baseline-relative performance, calibrated probability quality and positive after-cost economic evidence remain mandatory before any future activation. Backtests and research batches remain paused by user instruction.

## Post-PR #66 implementation audit — 2026-12-31

The MetaLearner now has a portable artifact and an inactive, exact-version registry persistence/reload path. It is not yet a runtime participant in the LangGraph analysis graph. No canonical production feature assembler currently connects the upstream Technical, Regime and Direction agent messages to the MetaFeatureRow contract. Training/inference feature parity, explicit point-in-time spread and transaction-cost semantics, and a MetaLearner inference consumer remain the next implementation boundary. Do not infer missing cost/liquidity inputs as zero or promote candidates using the existing generic acceptance gate without dedicated walk-forward and after-cost evidence. Runtime integration must remain advisory and must not invoke research batches, backtests or live execution.


## MetaLearner persisted snapshot foundation — PR work in progress

- Migration `0022_meta_training_rows` adds an append-only, instrument/timeframe-scoped table with graph-run identity, exact decision timestamp, original agent messages, market context, canonical feature row, source references and a content hash.
- `aat_ml.meta_training_data.persist_meta_training_snapshot` reuses `assemble_meta_feature_row`; it requires explicit provenance references for volatility, liquidity, spread and transaction cost. It never derives liquidity from bar volume or fills missing costs.
- Identical retries are idempotent. A duplicate graph snapshot with different content is rejected rather than overwritten.
- Labels and OOF eligibility remain unset until a separate leakage-safe outcome-labeling process exists. This change does not train, activate, route decisions, run research or execute trades.
- This is persistence infrastructure only. It does not claim that actual production agent snapshots or market observations have been captured yet.


## MetaLearner message lineage capture — PR work in progress

- Migration `0023_agent_message_envelopes` adds nullable `intel.agent_runs.message_envelope`. Legacy rows remain NULL because confidence, horizon, evidence, agent version and other original envelope fields were never persisted in the legacy schema; they are not fabricated or backfilled.
- `aat_intel.service._persist` now writes the complete Pydantic `AgentMessage` JSON envelope alongside the legacy query columns for all new analysis runs.
- `load_persisted_meta_agent_messages` retrieves only the required technical, market-regime and direction-model messages for an exact graph run, instrument, timeframe and decision timestamp. It requires a successful graph and successful agents, validates the original envelope, and fails closed if any required envelope is absent or mismatched.
- Integration coverage verifies round-trip equality between emitted and persisted messages. This is forward capture; no historical rows are synthesized.
- The snapshot writer is now called automatically after successful graph persistence when required AgentMessage envelopes and source-backed market observations are available. PR #124 makes persistence outcomes observable and permits exact-scope advisory inference only for an active MetaLearner; no decision or execution authority is granted.


## MetaLearner source-provenance hardening — 2026-12-31

The persisted snapshot writer now requires a structured source-observation reference for each of volatility, liquidity, spread and transaction cost. Every reference must identify its source, observation, venue, exact instrument, canonical unit, consumed numeric value, observation timestamp and receipt timestamp. Both timestamps must be timezone-aware and no later than the graph decision time; receipt cannot precede observation. The recorded value must match the value placed in MetaMarketContext. Expected units are fractional return for volatility/spread/transaction cost and normalized_score_0_1 for liquidity.

This is validation of provenance supplied by an existing data provider, not a provider and not a data-ingestion path. It does not infer liquidity from OHLCV/tick volume, invent missing costs, or query external sources. Until a trustworthy existing source can supply these observations, snapshot persistence fails closed. No extraction, model activation, backtest or execution was added.


## Spread source lineage — migration 0024 — 2026-12-31

The spread table now has nullable `source` and `version` fields. The read-only Forexer MT5 recorder writes `forexer_mt5_ticks` / version 1, and DataGateway exposes those fields with the spread observation. Existing rows are intentionally left NULL; their origin cannot be safely reconstructed from the old schema. This change only changes schema and future persistence metadata. It does not run the recorder, backfill history, or extract data.

This closes one provenance gap for future Forexer spread observations, but it does not create a complete Market Context Provider. Liquidity still requires a genuine source observation with a defined unit and point-in-time lineage; tick volume or bar volume must not be relabeled as order-book liquidity. Commission and contract-cost conversion still need source/effective-window validation.


## Drift monitoring hardening — merged PR #76 — 2026-12-31

The deterministic drift utilities in `aat_strategy_lab.drift_detection` now
fail closed when evidence is missing or undersized. Empty/undersized reference
or current windows are marked `insufficient_data` with an inconclusive
`drift_detected=null`, not reported as healthy/no drift. Non-numeric and
non-finite observations are rejected; PSI configuration is validated; the
two-sample KS distance uses an O(n log n) implementation; and reports retain
missing feature windows explicitly.

Unit tests cover empty and undersized samples, invalid values, constant
distributions, shifted distributions and missing feature windows. This is a
generic drift-monitoring primitive, not yet a production MetaLearner monitor:
there is no automatic feature-window collection, model-performance feed,
alerting or retraining proposal orchestration. No data was extracted, no
model was trained or activated, and no backtest or deployment was run.


## 2027-01-01 execution safety audit

| Capability | Current code evidence | Status | Required behavior / gate |
|---|---|---|---|
| Flatten retry idempotency | `libs/execution/src/aat_exec/engine.py::flatten_position`, `flatten_key`; position/order state machines | INTEGRATED (PR #119) | A repeated request returns an unresolved/active order; unknown outcomes are reconciled; only confirmed terminal rejection/cancellation permits a distinct retry key. Repeated EXIT_SENT while EXITING is a safe idempotent state transition. |
| R018 on risk-reducing exits | `libs/risk_kernel/src/aat_risk/rules.py::evaluate_rules`; `docs/06-risk-kernel.md` | INTEGRATED (PR #119) | R018 rejects entry only. Exit/reduce/flatten retain spread telemetry but missing/stale/wide spread must not block reducing exposure. |



## 2027-01-01 Phase 1 venue identity audit

| Capability | Current code evidence | Status | Required behavior / gate |
|---|---|---|---|
| Analysis instrument resolution | `libs/intelligence/src/aat_intel/service.py::resolve_instrument`; `aat_intel.cli` | INTEGRATED (PR #120) | Bare symbols resolve only when unique; duplicates require explicit Venue. CLI defaults must identify intended Forexer/Bybit Venue and never fall back to Yahoo silently. |
| Correlation identity and persistence | `libs/intelligence/src/aat_intel/agents/correlation.py`; `CorrelationPayload`; `_persist_correlation` | INTEGRATED (PR #120) | Matrix keys retain Venue, symbol and canonical instrument_id; feature rows persist against the exact instrument_id that produced the bars. Duplicate symbols across venues remain separate. |


## Portfolio currency exposure and point-in-time cross-market context — PR #144

| Capability | Main-branch code target | Status | Boundary / remaining evidence |
|---|---|---|---|
| FX currency exposure map | `libs/portfolio/src/aat_portfolio/exposure.py::build_currency_exposure_map` | READ-ONLY DATABASE INTEGRATION IMPLEMENTED; synthetic + integration tests added | `portfolio_currency_exposure` reads scoped open FX positions from `trading.positions` and PIT marks/conversions from already stored `market_data.bars`. Exact pairs on the explicitly selected conversion venue (Forexer by default); no external fetch, migration, venue substitution or triangulation. Missing/stale conversions remain unavailable; stale position marks fail closed. |
| Cross-market correlation and lead/lag | `libs/data/src/aat_data/cross_market.py`, `libs/intelligence/src/aat_intel/agents/correlation.py` | PIT boundary exposed | Correlation agent supplies the decision cutoff as `as_of` and retains the last common closed-bar timestamp in its matrix reference; insufficient lead/lag history is explicitly unavailable. Venue/instrument identity remains preserved. |
| FX relative currency strength | `fx_currency_strength` in `aat_data.cross_market` (PR #129) | INTEGRATED | Historical relative momentum only; per-Venue isolation and pair-coverage gate remain. It is not a position exposure measure or trade signal. |


## Online analytical Strategy Runtime — implementation

| Capability | Main-branch code target | Status | Boundary / remaining evidence |
|---|---|---|---|
| Dependency-light runtime package | libs/strategy_runtime/src/aat_strategy_runtime | INTEGRATED | Canonical registry/generator/AST sandbox; aat_strategy_lab retains compatibility exports. PEP 561 typing marker included. |
| Online family invocation | aat_strategy_runtime.runtime.evaluate_strategy_runtime; aat_intel.service.analyze | INTEGRATED | Exact instrument/Venue/timeframe; stored bars received and closed by as_of; complete lineage for the exact consumed window; deterministic snapshot hash; bounded spawn worker; latest-bar output only. Forex/Gold/Crypto. |
| Session-dependent strategies | aat_strategy_runtime.runtime._session_family_context_status | INTEGRATED, FAIL-CLOSED | Requires the actual PIT SessionAgent payload. Per-family session applicability is distinguished from missing/invalid levels or ADR; missing evidence degrades the batch. No synthetic ADR or UTC-hour proxy. |
| Candidate evidence and abstention | StrategyRuntimeCandidate, StrategyRuntimeBatch | INTEGRATED | Deterministic identity, parameters, source/ingest refs, timestamps and snapshot hash. Probability, net EV and expiry remain null; all candidates are explicitly non-executable. |
| Runtime persistence | intel.strategy_runtime_runs, migration 0034_strategy_runtime_runs | INTEGRATED, CI VERIFIED | Insert-only/idempotent result keyed to graph run; additive migration is committed but not applied to any user database. |
| Signal Pipeline handoff | Separate StrategySignal / economics / model gates | BLOCKED BY DESIGN | No calibrated probability, net expected value, verified cost/liquidity or expiry policy is inferred; candidates are not forwarded as executable signals. |


## Runtime-to-Signal Decision Pipeline — PR #146

| Capability | Main-branch code target | Status | Boundary / remaining evidence |
|---|---|---|---|
| Runtime candidate bridge | `aat_strategy_lab.runtime_signal_pipeline.process_runtime_batch` | INTEGRATED, FAIL-CLOSED | Exact candidate/batch identity, Venue, instrument, timeframe, `as_of` and snapshot hash are checked before StrategySignal creation. |
| Direction Model evidence | `RuntimeDecisionEvidence`, `strategy_signal_adapter.py` | CONTRACT INTEGRATED | Requires active model, accepted calibration, model ref/version and direction probability. Probability is carried separately from confidence. No active model was provisioned or activated by this change. |
| Economic and liquidity gate | `RuntimeDecisionEvidence`, `runtime_signal_pipeline.py` | INTEGRATED, FAIL-CLOSED | Requires positive net EV in one explicit valuation currency, verified cost and liquidity source refs, timestamps no later than decision time and a 120-second freshness bound. No proxies or synthetic defaults. |
| Aggregator provenance | `signal_aggregator.py`, `signal_aggregator_adapter.py` | INTEGRATED | Mixed model/calibration/economic evidence is rejected; provenance and timestamps flow to coordinator/audit metadata. |
| Risk and Paper handoff | `process_strategy_outputs`, `SignalCoordinator`, existing Risk Kernel and Paper adapter | INTEGRATED, SYNTHETIC E2E VERIFIED | Coordinator remains the only handoff, with signed RiskDecision, portfolio/account binding and idempotency. End-to-end test uses synthetic evidence and the in-memory Paper adapter only. |
| Backtest and execution gate | Runtime candidate blocker `backtest_validation_deferred` | BLOCKED BY DESIGN | Evidence-backed blockers may be resolved, but the deferred backtest blocker is preserved. Production runtime candidates therefore cannot reach coordinator until the separately authorized backtest phase. Paper/live readiness is not certified. |


## Historical main reconciliation — PRs #147–#149 (2027-01-02; superseded by PRs #152–#154)

| Capability | Main evidence | Status | Remaining boundary |
|---|---|---|---|
| Strategy-family catalogue persistence | `infra/migrations/versions/0035_strategy_family_catalogue.py`; PR #147 | INTEGRATED | Do not infer regime eligibility. The exact user-approved Family-to-Regime matrix is not available in repository evidence; retain fail-closed behavior until the exact table is supplied. |
| Point-in-time Session Context in strategy execution | PR #147 changes to engine, portfolio engine, stress, optimizer and walk-forward | INTEGRATED | Local data coverage and historical performance remain unverified; no backtest is authorized yet. |
| Volatility stress calculation | PR #147: compounded log-return shock handling | INTEGRATED | Stress calibration and economic sensitivity are deferred to the authorized research phase. |
| Stop/target invariants | PR #147: single and portfolio engine validation | INTEGRATED | Source-level validation is not profitability evidence. |
| Walk-forward strategy-family identity | PR #147: family identity retained in folds and optimizer | INTEGRATED | No walk-forward research execution during the current pause. |
| Opportunity ranking input validation | PR #148: finite/range/price-level validation and fail-closed rejection | INTEGRATED | Economics still require explicit, source-backed payoff, loss and cost evidence. |
| Position-specific signed flatten | PR #149: position_id bound into TradeIntent/hash, risk context and exit validation; recovery requires authoritative venue-position match | INTEGRATED | Operational broker behavior and local state reconciliation are not certified without authorized environment access. |
| Runtime-to-Signal handoff | PR #146; existing `runtime_signal_pipeline`, SignalCoordinator and synthetic E2E path | INTEGRATED, FAIL-CLOSED | Active calibrated model and verified cost/liquidity providers are not provisioned; `backtest_validation_deferred` remains. PR #150 was closed without merge and adds no required production capability. |

### Pre-backtest blockers (do not mark G0–G10 complete)

- Exact Family-to-Regime table recovered from the user's saved correction Artifact and implemented in PR #152 defaults: `adx_trend` → bull/bear/trend_transition; `price_action` and `price_action_structure` → bull/bear/sideways/trend_transition; `asia_range_breakout` → sideways/low_volatility/trend_transition; `session_adr` → bull/bear/sideways; `london_momentum` and `new_york_continuation` → bull/bear/trend_transition; `session_reversal` → sideways/low_volatility; `crisis_shock` remains empty. `create_family_regime_policy_version` supports a new append-only persisted version with explicit approver; it has not been run against any user DB.
- G10 local read-only inventory (Forexer/Bybit files and local PostgreSQL) is not verified in this repository-only session.
- Commission, swap/financing and historical cost provenance remain unverified where source evidence is absent.
- Licensed provider credentials, entitlement, account-approved queries and actual/consensus event coverage remain unverified; adapters and fixtures do not prove live connectivity.
- Paper activation and any broker order remain prohibited before the prescribed gates and explicit authorization.
- Backtest engine validation and research execution remain deferred until G10 and the user's return-to-backtest instruction.


## PR #152 — risk policy and backtest diagnostics implementation

| Capability | Code evidence | Status in PR #152 | Boundary |
|---|---|---|---|
| Approved Family-to-Regime defaults | `aat_risk.policy.DEFAULT_ALLOWED_FAMILIES_BY_REGIME` | IMPLEMENTED | `crisis_shock` remains empty; no additional families are inferred. |
| Persisted policy versioning | `aat_risk.store.create_family_regime_policy_version` | IMPLEMENTED AS EXPLICIT OPERATOR FUNCTION | Requires a supplied approver; no existing policy row was mutated in this work. |
| Required family identity | `aat_strategy_lab.risk_adapter`, `engine`, `portfolio_engine`, `optimizer`, `walkforward`, `sensitivity`, `research` | IMPLEMENTED | Missing family now fails closed rather than defaulting to `mean_reversion` or being added to every regime. |
| Risk rejection diagnostics | `BacktestResult.metrics["risk_gate"]` in single and portfolio engines | IMPLEMENTED | Counts generated/evaluated/approved/resized/rejected signals and per-rule rejection codes. No backtest was run. |



## Current main reconciliation — PRs #152–#156 (2027-01-02)

| Capability | Main evidence | Status | Remaining boundary |
|---|---|---|---|
| Family-to-Regime risk eligibility | PR #152: DEFAULT_ALLOWED_FAMILIES_BY_REGIME and explicit append-only policy version helper | INTEGRATED | Exact user-approved matrix is in defaults. The version helper has not been executed against any user database; no policy row was changed. |
| Paper reduce-only enforcement | PR #153: PaperBrokerAdapter._reduce_only_rejection and fill_resting revalidation | INTEGRATED, CI VERIFIED | Wrong-side, no-position and oversized reduce-only requests reject. Outstanding resting exits reserve quantity; immediate market exits can close against a protective stop reservation, after which the execution engine cancels the stop. This is in-memory Paper behavior, not venue certification. |
| Read-only market-data audit | PR #154: tools/market_data/audit_deep_quality.sql and docs/11-market-data-quality-audit.md | IMPLEMENTED, CI VERIFIED | Adds bar receipt-time diagnostics, spread provenance/coverage, broker specification completeness and commission/swap unknown/verified coverage. The script has not been run against the user's local database. |
| Paper average entry-price accounting | PR #156: PaperBrokerAdapter.positions | INTEGRATED, CI VERIFIED | Partial closes preserve the remaining position's entry basis; net reversals open at the reversal fill price. Existing test covers partial-close accounting. |
| Runtime-to-Signal path | PR #146, existing bridge and synthetic E2E coverage | INTEGRATED, FAIL-CLOSED | Requires active calibrated model and fresh verified cost/liquidity evidence. The deferred backtest blocker remains authoritative. |
| Backtest admission | GOVERNING_SPECIFICATION_v1.2.md G10/G11 | BLOCKED BY USER INSTRUCTION | No backtest, optimization, research batch or training on market data until local G10 is completed and the user explicitly resumes the deferred phase. |

### Current external/environment evidence still required

- Run the expanded G10 audit read-only against the actual local PostgreSQL database and review exact instrument/Venue/timeframe counts, first/last timestamps, duplicate/gap/OHLC/receipt-time results, spread history, Forexer specifications, commission/swap completeness and cost/liquidity coverage. Repository CI fixtures are not a substitute.
- Confirm actual Bybit and Forexer data coverage and source permissions in their respective environments; do not infer coverage from code or historical repository snapshots.
- Verify licensed news and economic-data account entitlements, provider query coverage and actual/consensus/revision availability. No live provider connection is certified.
- Verify local Paper isolation, startup/restart/reconciliation/recovery and end-to-end operational behavior before any Paper activation. No Paper activation is authorized here.
- The active MetaLearner/Direction model and accepted calibration are not provisioned. No training or model activation was performed.
- No Vercel deployment was created for PRs #153–#156. Root and dashboard vercel.json both set Git deploymentEnabled=false.


## Meta-Learner Phase 6 code reconciliation — `feat/meta-learner-phase6-completion`

The Phase 6 source path now includes the complete explicit operator lifecycle: persisted graph snapshots → independently verified outcome labels → trusted OOF dataset → inactive candidate training → purged multi-window evaluation → baseline-relative model acceptance → advisory inference. The candidate-training entry point is `aat_ml.meta_training_runner.train_meta_learner_candidate`; it is callable only when an operator explicitly invokes it and was not run during this change.

Advisory inference is now recorded in append-only `ml.meta_inference_logs` (migration 0037). Each record binds the exact snapshot and graph run, model identity/version, canonical feature-row hash, ordered feature-schema hash, feature-vector hash when computable, status and output. Repeated identical attempts are idempotent; a conflicting retry for the same snapshot/model/status fails rather than overwriting evidence. This supplies an auditable training/inference feature-parity fingerprint without granting the Meta-Learner decision or execution authority.

No model training, walk-forward evaluation, research batch, market-data extraction, migration application, backtest, Paper activation or broker order was executed. Missing costs and incomplete provenance remain blockers rather than being imputed. The code path is not a profitability claim and does not authorize promotion or activation.


## Current reconciliation — PR #158 and local read-only audit (2027-01-02)

This section supersedes stale status/gap statements in earlier dated snapshots above.

| Capability | Current evidence | Current status | Remaining proof / constraint |
|---|---|---|---|
| Session strategy families | `aat_data.session_patterns`, `SessionAgent`, deterministic strategy runtime; Asia range breakout, liquidity sweep/reclaim, London momentum expansion, New York continuation/reversal | INTEGRATED as non-tradable candidates for Forex, Gold and Crypto; PR #140 adds Crypto UTC-day semantics | No backtest-adapter wiring or performance evaluation during the backtest pause; do not describe candidates as validated strategies |
| Official economic calendars | FOMC/Fed, BLS, BEA, ECB, BOE, BOJ, Eurostat, ONS and Japan CPI source adapters | CODE-INTEGRATED; source/parser tests exist | Japan labor/non-CPI schedule breadth, actual/consensus provider and live source connectivity remain unverified |
| Gold ETF / supply-demand context | Point-in-time contracts and Macro Agent evidence attachment | CONTRACT + ANALYSIS INTEGRATED | No entitled ETF-flow or physical supply/demand provider connected; no directional score from incompatible units |
| Derivatives context | Bybit funding, OI, long/short ratio, liquidations, immutable order-book snapshots, taker-flow parser and evidence-only Derivatives Agent | CODE-INTEGRATED | No live extraction or actual coverage verification until coding freeze ends; recent taker-flow observations are not a fixed-duration volume series |
| FX relative momentum and portfolio currency exposure | PR #129 relative momentum; PR #144 exact contract-sized position exposure and PIT FX conversion | CODE-INTEGRATED | Broader pair coverage and actual stored observation freshness remain to be checked after coding freeze; no venue mixing |
| Strategy Runtime → Opportunity → Signal/Risk | `run_strategy_decision_cycle` in `runtime_signal_pipeline.py`; PR #145 runtime, PR #146 guarded batch bridge, deterministic opportunity construction/ranking, StrategySignal aggregation and sole SignalCoordinator hand-off | CODE PATH INTEGRATED; EXECUTION BLOCKED BY DESIGN | Requires exact PIT bars/source refs and independently proven active calibrated model, verified cost/liquidity and expiry evidence. `backtest_validation_deferred` remains binding; no signal promotion or order execution until backtest validation is explicitly resumed and approved. Operational caller/worker invocation is not yet enabled |
| Meta-Learner lifecycle | PR #158: trusted-label/OOF-gated explicit candidate runner, inactive candidate persistence, append-only inference audit with feature/schema/vector hashes | PHASE 6 CODE PATH IMPLEMENTED | No training or walk-forward job has been run; no active calibrated model; trusted after-cost outcomes and economic promotion evidence remain outstanding; migration 0037 is not applied to user DB |
| Forexer spread and cost assumption | Local `aat_dev` read-only query: 20,518 spread observations across four symbols; costs/spec records unverified | SPREAD SAMPLE PRESENT; provisional user-approved assumption is commission=0 and swap=0 | Sample spans about 2h08m, not a full session/day; assumptions are not broker-verified; slippage remains a separate execution-cost uncertainty |
| Local market-data inventory | User-supplied read-only G10 inventory: 54 venue/symbol/asset/timeframe groups; Forexer FX/Gold and Bybit BTC/ETH present; structural OHLCV checks clean for reviewed series | INVENTORY REVIEWED, NOT FULL G10 CERTIFICATION | Complete expanded audit script and every G10 acceptance criterion are not certified; no gap repair or new extraction during coding freeze |
| Trade outcome / learning loop | PR #162: exact decision→position→fill links→MetaTrainingRow attribution, immutable commission/financing coverage and cost events, policy-versioned fee-adjusted labels, and advisory drift/retraining proposals | CODE PATH INTEGRATED; OPERATIONAL EVIDENCE BLOCKED | requires migration 0038, linked closed positions, reported fill fees or verified commission-ledger coverage, and verified financing coverage; no model training or promotion is automatic |
| Paper operations | Execution state machine and safety hardening integrated | CODE-INTEGRATED, NOT OPERATIONALLY CERTIFIED | Reconciliation, restart/recovery and continuous Paper evidence still required; no Paper activation without explicit user approval; Live remains disabled |

### Current non-backtest priority order

1. **Code path completed:** use the unified `run_strategy_decision_cycle` entry point for Strategy Runtime discovery → net-EV opportunity ranking → StrategySignal aggregation → SignalCoordinator/Risk Kernel. Keep operational invocation disabled until approved evidence is provisioned; deferred backtest validation remains a hard blocker.
2. Complete trade-outcome attribution and the learning/monitoring loop without training or promoting a model.
3. Close remaining code-level fundamental/provider gaps (Actual/Consensus contracts/adapters, Japan release calendar breadth, source-quality/correction handling) without connecting credentials or extracting data.
4. Complete remaining Paper operational recovery/reconciliation/monitoring code while keeping activation disabled.
5. After all non-backtest work is complete, remind the user to resume backtest-engine correction and validation. Until explicit resumption, do not run backtests/research or modify the backtest engine.

No new data, user database migration/write, model training, backtest, research batch, Paper activation, broker order or Vercel deployment was performed for this reconciliation.


---

# Authoritative code reconciliation — 2027-01-03

**Inspected main:** `c58911227028f28c0b57d72e292208214ba3108b` (PR #162 merged).  
**Full source-level findings:** [code-audit-2027-01-03.md](code-audit-2027-01-03.md). This section supersedes older status statements above wherever they conflict.

| Capability | Current code status | Do not reopen as new work | Actual remaining boundary |
|---|---|---|---|
| PIT DataGateway and canonical data contracts | CODE-INTEGRATED | Rebuilding generic `as_of` / `received_at` read filters | Formal local data certification, migrations and runtime environment remain separate |
| Bybit derivatives and taker-flow parsing/storage | CODE-INTEGRATED | Rewriting existing REST parsers, order-book snapshots or derivatives agent | Live coverage/freshness and authorized migration are unverified |
| News provider contracts and official calendars | CODE-INTEGRATED / PARTIAL | Rebuilding LSEG/Bloomberg adapter shells or existing official calendar parsers | Entitlements, actual/consensus provider and live coverage remain open |
| Gold ETF/supply-demand evidence contract | CODE-INTEGRATED contract only | Rebuilding the downstream release schema / Macro Agent evidence consumer | Real provider adapter and entitled data source remain open |
| Session, ADR, Price Action and strategy runtime | CODE-INTEGRATED with coverage gaps | Rebuilding Strategy Runtime, sandbox or PIT family execution | Verify exact family/profile/context coverage; no OOS claims |
| Runtime → Opportunity → StrategySignal → Economics → SignalCoordinator → Risk | CODE-INTEGRATED, FAIL-CLOSED | Rebuilding the already merged decision-cycle orchestration | Valid model/cost/liquidity/expiry evidence absent; backtest blocker intentionally retained |
| OOF and MetaLearner lifecycle | CODE-INTEGRATED | Rebuilding OOF folds, purge/embargo, specialist OOF persistence, trusted evidence, Meta dataset/training/evaluation/inference plumbing | No real training, research OOF run, active calibrated model or promotion was executed |
| Trade outcome attribution and learning feedback | CODE-INTEGRATED in PR #162 | Rebuilding position/fill attribution, fee-aware labels or drift proposal plumbing | Migration 0038 not applied; historical fee/financing completeness remains an evidence gate |
| Risk Kernel / signed execution / reduce-only / flatten | CODE-INTEGRATED with policy/operational gaps | Rebuilding signed intent and position-scoped flatten safety | XAU-USD absent from default allowed instruments; recovery and operational Paper remain unverified |
| Paper adapter | CODE-INTEGRATED in-memory adapter | Rebuilding deterministic Paper fill and reduce-only mechanics | Durable persistence/restart recovery and isolated environment are not certified |
| MT5 adapter | READ-ONLY ONLY | Treating it as an order-capable broker adapter | Submit/cancel deliberately disabled; separate authorized adapter/approval would be required |
| Backtest engine | IMPLEMENTED, VALIDATION DEFERRED | Rewriting without a demonstrated defect | Engine correction/validation and all research remain deferred by user |
| G0–G10 | NOT FULLY CERTIFIED | Repeating code audits of capabilities marked integrated above | Complete Gate evidence, local DB revision and environment checks still required |

## Explicit source-level blocker

`libs/risk_kernel/src/aat_risk/policy.py::DEFAULT_ALLOWED_INSTRUMENTS` currently contains EUR-USD, GBP-USD, USD-JPY, BTC-USD and ETH-USD, but not XAU-USD. The approved product scope includes Gold. Treat this as a concrete policy coverage defect to resolve before claiming default-policy support for XAU-USD. Do not loosen risk limits or alter the approved family/regime matrix as a side effect.

## Permanent anti-duplication rule

Items marked CODE-INTEGRATED above are closed implementation work. Future PRs must cite this matrix and the full audit, then target only a concrete source-backed defect or a newly authorized requirement. A new audit of an integrated subsystem is not a prerequisite for every next phase. Update this reconciliation after each merged PR with the new main SHA.
