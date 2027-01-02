# AAT Current-State Audit

**Audit date:** 2026-12-30  
**Repository/ref inspected:** `alizebarjad-ai/trading` / PR #35 head (existing development branch)  
**Inspected commit:** `ee3ab88ea935155ed2c130015db0730cb9d1274f`  
**Method:** read-only source and documentation inspection. No local workstation, PostgreSQL, broker account, or running-service access was available in this audit. No tests were run.

## Executive finding

The repository contains substantial working foundations: point-in-time data access, a LangGraph analysis graph, technical/regime/direction agents, HMM and LightGBM training, model registry, several strategy families, backtest/validation components, a separate risk kernel, and an execution state machine with a Paper adapter.

It is **not yet evidenced as one autonomous end-to-end trading and learning system**. The principal gaps are the verified data-source path for Forexer across research and backtesting, complete FX/gold fundamental coverage, broader agent-to-strategy-to-opportunity orchestration, production-grade opportunity economics, and the post-trade learning/retraining lifecycle.

## Evidence reviewed

- Contracts and agent graph: `libs/core/src/aat_core/contracts/`, `libs/intelligence/src/aat_intel/graph/build.py`, `libs/intelligence/src/aat_intel/service.py`, `libs/intelligence/src/aat_intel/agents/`.
- Data access: `libs/data/src/aat_data/gateway.py`, `libs/data/src/aat_data/canonical.py`.
- ML: `libs/ml/src/aat_ml/train.py`, `direction.py`, `regime.py`, `registry.py`, `meta_model.py`.
- Research: `libs/strategy_lab/src/aat_strategy_lab/blocks.py`, `research.py`, `opportunity_engine.py`, `costs.py`, `backtest.py` and validation modules.
- Risk and execution: `libs/risk_kernel/`, `apps/risk-kernel/`, `libs/execution/`, `apps/execution/`.
- Architecture baseline: `docs/01-repo-structure.md`, `04-agent-protocol.md`, `06-risk-kernel.md`, `07-strategy-lab.md`, `08-testing-and-delivery.md`, `09-fx-gold-fundamental-intelligence.md`, `docs/adr/`.

## Verified implementation observations

### Data

- `DataGateway.get_bars` reads by immutable `instrument_id`, timeframe, `ts <= as_of`, and `received_at <= as_of`. This is a useful point-in-time boundary.
- `DataGateway.get_instrument(symbol, venue)` explicitly resolves an instrument by both symbol and venue.
- `DataGateway.list_instruments` exposes venue and contract metadata.
- Bars are subsequently read by `instrument_id`; therefore the key risk is upstream code resolving a symbol to an instrument without an explicit venue, not the bars query itself.
- Historical spread access exists in the gateway. Availability, continuity, source coverage, and actual cost-model consumption must be verified against the local database before any result is accepted.
- The checked-in status document still contains a Yahoo-primary FX description. This conflicts with the current project directive that Forexer is primary for FX and gold. Documentation must distinguish legacy Yahoo ingestion from the intended Forexer research source.

### Intelligence and agents

- The LangGraph graph fans out to a bounded set of agents and aggregates structured messages. Execution is deliberately not a graph node.
- The chief currently combines technical/regime votes and, when available, the direction model. Macro, news, sentiment, and correlation outputs are attached as context and some conflicts reduce confidence.
- The current vote is not a full deliberative multi-agent arbitration engine. Several contextual agents do not independently determine a calibrated directional probability.
- The documented fundamental agent is equity-oriented. Separately, the main-branch Macro Agent is already connected to FRED releases and the CFTC gold COT release path: it computes FX relative-rate context, gold real-yield/USD/VIX context, and attaches CFTC managed-money positioning as non-directional evidence. This is a meaningful implementation already present in main, not merely branch work. Remaining gaps include a complete high-impact event calendar, official BOJ source coverage, ETF flows, structured gold supply/demand, and stronger source/vintage quality.
- Dedicated Session and Price Action agents are not proven to be part of the production graph merely because strategy blocks or analysis utilities exist.

### Machine learning

- `train.py` trains HMM regime and LightGBM direction models and stores model artifacts/evaluations through the registry.
- The direction model has a time-ordered train/calibration/test design and calibration logic. This is a real baseline, not evidence of the full requested ML lifecycle.
- `meta_model.py` exists, but the inspected main training entry point does not orchestrate a complete OOF meta-learner training, evaluation, registration, and promotion cycle.
- Forecasting models for return distributions, volatility, event impact, strategy performance, and trade outcome are not established as one integrated, promoted model suite.
- A model class or registry entry is not sufficient evidence that the live analysis graph consumes the model.

### Strategy research and opportunity selection

- The block library declares seven families: trend following, momentum, breakout, mean reversion, Asia range breakout, price action, and session ADR.
- The research cycle and research-agent search space are narrower than the declared family catalogue. Family declaration does not prove that each family is discoverable, generated, backtested, and promoted.
- The opportunity engine currently uses a simplified risk estimate (half the absolute payoff) in `compute_expected_value`, and its default transaction cost is zero. Those defaults are not acceptable for final trading decisions.
- At audit time, the contextual bandit used Python's process-randomized `hash()` and opportunity IDs included wall-clock time. Both were corrected in the follow-up deterministic-ID change: the bandit now derives a stable SHA-256 seed (or accepts an explicit seed), and opportunity IDs are content-derived with optional `as_of` / `decision_ref` scoping. The simplified EV/risk and zero-cost defaults remain unresolved.
- Opportunity ranking is a heuristic score, not a calibrated net expected-value estimate incorporating a validated return distribution, executable entry/exit prices, venue costs, and portfolio capacity.

### Risk and execution

- Risk Kernel is a distinct service and the architecture explicitly prevents agents/LLMs from changing risk policy or submitting orders.
- Execution has order/position state machines, idempotency, unknown-submit handling, reconciliation, recovery, and a Paper adapter.
- The existence of a generic Paper adapter does not prove that Forexer MT5 live execution is implemented. The current main-branch adapter set must be inspected separately from feature branches.
- No live-trading readiness is claimed by this audit.

## Branch divergence

That paragraph describes the initial main snapshot before branch reconciliation. On 2026-12-30 the strategy/backtest, FX conversion, history-quality, Forexer research, broker-specification, MT5 exporter and spread-recorder changes were selectively integrated through PRs #3, #4, #19, #22, #23, #28 and #30. The divergent FX/gold macro branch was not merged wholesale because its substantive macro/CFTC code already existed in main; its unique Forexer research/cost changes were integrated through PR #23. The stale execution-safety branch was reviewed and closed without importing older walk-forward or instrument behavior.

## Verification limits

This audit did not connect to the user's Windows machine, local `aat_dev` database, Forexer terminal, Bybit account, or running services. It did not inspect uncommitted local changes, query current local row counts, run a test, execute a backtest, or validate deployment state. Those items remain **BLOCKED / NOT VERIFIED**, not implicitly passed.

## Immediate engineering priorities

1. Replace the Opportunity Engine's simplified half-payoff risk and default-zero transaction cost with explicit, validated payoff, loss, spread, commission, financing, slippage and account-currency economics. Missing inputs must reject the opportunity.
2. Trace the full path from specialist-agent and ML outputs into strategy hypotheses, strategy evaluation and opportunity generation; persist evidence/model/strategy/cost versions.
3. Integrate dedicated Session and Price Action agents into the LangGraph analysis graph. Existing strategy blocks/utilities are not a substitute for graph-connected agents.
4. Expand strategy discovery and automated evaluation across all declared families, including ADX/trend, Asia/London/New York sessions, breakout and price action.
5. Complete OOF Meta-Learner training, calibration, registry, inference and controlled promotion.
6. Implement realized trade-outcome attribution, model/strategy drift monitoring, retraining proposals and promotion/rollback gates.


## Follow-up correction — deterministic opportunity identity

Commit after the audit: `fix: make opportunity selection reproducible`.

- Contextual bandit uses SHA-256 over canonical JSON instead of process-randomized `hash()`; callers may supply an explicit integer seed.
- Opportunity IDs are derived from canonical decision content, with optional `as_of` and `decision_ref` inputs. Identical inputs now produce identical IDs; callers should supply the decision timestamp/reference to distinguish successive otherwise-identical decisions.
- The change was committed without running tests, in accordance with the project instruction not to run new tests. The simplified EV/risk model and default zero cost are still explicitly non-production and remain a higher-priority gap.


## Migration graph reconciliation completed

PR #28 resolved the competing Alembic revision by adding
`infra/migrations/versions/0020_broker_instrument_specs.py` with
`down_revision = 0019_gold_asset_class`. The duplicate gold constraint rewrite
was removed. The migration is additive and creates broker specification/cost
tables only. It has **not** been applied to the user's local database; the
current local Alembic revision and a fresh backup must be checked before any
application. The MT5 importer is also code-integrated but has not been run.

The broker snapshot is point-in-time and marked unverified. A specification
received today cannot establish contract terms for earlier historical bars.
Commission remains unknown; reported swap values are unverified observations.
The research cost configurations remain estimates, not broker-validated
financing/commission models.


## Governing-specification alignment audit — 2026-12-30

**Authority:** `GOVERNING_SPECIFICATION.md` (user-provided version 1.0; merged by PR #34). This section supersedes earlier priority statements where subsequent main-branch changes have altered the evidence.

### Phase 0 — repository and architecture baseline

The project has substantial implementations across data ingestion, point-in-time bar access, intelligence agents, LightGBM/HMM, strategy research, backtesting, Risk Kernel, execution state machines and Paper adapters. It is not yet a proven end-to-end autonomous research-to-trade-to-learning loop. Existing local Forexer/Bybit history is valuable evidence and must be inspected read-only; it must not be re-extracted as a routine repair.

The repository-level audit cannot certify local database migration state, local bar counts, broker-terminal connectivity, current spread capture, or running services. Those remain operationally unverified until the existing local environment is inspected without mutation.

### Phase 1 — data and validation prerequisites

Implemented source-level foundations:

- `DataGateway.get_bars` constrains both bar close time and receipt time to `as_of`; canonical instrument lookup supports explicit venue selection.
- `DataGateway.get_releases` constrains publication and receipt time. PR #35 additionally excludes releases explicitly marked `usable_for_point_in_time=false`, preventing estimated FRED publication lags from entering historical macro analysis.
- ALFRED vintage retrieval and storage exist. The FRED sync path still supports an estimated-lag fallback when no ALFRED API key is configured; those rows are retained as non-PIT evidence and must not be used by historical decision paths.
- Strategy walk-forward code includes a purge derived from label horizon/maximum holding period and an embargo between validation and test windows.
- The LightGBM direction model uses chronological train/calibration/test partitions and a purged/embargoed calibration-CV gate for isotonic calibration. It is not yet a complete rolling multi-window model acceptance process.
- Strategy Lab has explicit venue-specific cost models, a strict market-context factory, point-in-time FX conversion, walk-forward, stress, sensitivity, Monte Carlo and G1–G12 gates.

Remaining Phase 1 blockers:

1. ML training previously resolved instruments by symbol with `LIMIT 1`; PR #35 replaces that with explicit default venue mappings (Bybit for BTC/ETH, Forexer for FX and XAU) and fail-closed ambiguity handling. This must remain enforced in every future trainer and consumer.
2. Training previously activated HMM/LightGBM models immediately when a narrow metric gate passed. PR #35 now stores inactive candidates only. The existing registry gate is still not a substitute for the specification's full multi-window, baseline-relative, regime-stability and economic-after-costs acceptance gate. No candidate should be promoted until that gate is implemented and evidenced.
3. ALFRED actual vintage dates are available only on the API-key path. Estimated fallback observations are now excluded from PIT reads, but historical macro coverage is incomplete without vintage data.
4. Local Forexer source coverage, timestamps, duplicates, gaps, spread observations and importer/migration state have not been re-queried in this repository audit. No local database changes or data extraction were performed.
5. PRs #36–#38 removed the unsafe contract-size fallback from Forex/Gold backtest paths: single-symbol and portfolio backtests require point-in-time market context, pass effective broker specifications to Risk Kernel, and reject contract-size/volume-step mismatches. The generic `CostModel` dataclass still has a 1.0 default for generic instruments, but it is not an allowed Forex/Gold fallback. Local effective specification coverage remains unverified.
6. Opportunity economics helper `economics.py` now validates explicit payoff/loss, cost model, contract size, volume step and point-in-time FX conversion. It is not yet connected to the runtime opportunity-generation/ranking path; legacy opportunity scoring must not be treated as economically validated.
7. PR #38 corrected realized PnL, unrealized PnL and financing calculations to multiply by contract size in both single-symbol and portfolio engines. Forex/Gold profitability reports generated before this correction are invalid and must be regenerated.
8. PR #40 added explicit Bybit BTC/ETH Spot research configuration and requires a point-in-time Market Context for crypto backtests. Spread, commission and slippage are provisional research assumptions; USD/USDT parity is assumed, and no historical Bybit bid/ask series or account fee tier has been verified.

### Subsequent phases — source-level status

- PR #39 integrated a causal Price Action Engine and PriceActionAgent into LangGraph; PR #44 added the independent `price_action_structure` generator family with configurable evidence scoring. The agent remains contextual-only and excluded from directional voting. Phase 2 is still partial: multi-timeframe confluence, broader zone lifecycle and OOS validation remain open.
- Main commit `07af925` integrated the Session & ADR Engine and SessionAgent. Session windows use IANA timezones/DST, overlaps are preserved, Forex trading day rolls at 17:00 New York, and ADR excludes the current trading day. SessionAgent is contextual-only and excluded from directional voting. Independent Asia/London/New York strategy families, holiday calendars and OOS validation remain open.
- News/macro intelligence is integrated in part. The event calendar remains incomplete (notably CPI/NFP/GDP and broader central-bank coverage); FinBERT is not installed/operational in the documented local environment; gold ETF flows and structured supply/demand are incomplete.
- Meta-model components exist, but OOF training, evaluation, registry, inference and controlled promotion are not an integrated lifecycle.
- Opportunity-to-portfolio-to-Risk Kernel-to-Execution and post-trade learning/attribution remain incomplete as one evidenced autonomous loop.
- No Live activation is authorized by this audit or by the governing specification.

### Execution order now in force

Follow the governing specification's order: complete Phase 0 gap analysis; close Phase 1 point-in-time data, venue selection, purging/embargo, calibration, model acceptance and realistic-cost prerequisites; then proceed to Price Action (Phase 2), Session & ADR (Phase 3), news/economic coverage (Phase 4), derivatives/cross-market data (Phase 5), model expansion (Phase 6), aggregation (Phase 7), independent strategy and portfolio validation/Paper (Phase 8), and final explicit approval (Phase 9). Do not skip ahead because a strategy family or agent stub exists.


## Post-merge verification boundary — PRs #36–#40 — 2026-12-30

PRs #36–#40 are merged in main. CI has passed on the PRs, including lint, type-check, architecture contracts, unit/contract/property tests, integration tests and dashboard build. This is repository CI evidence only. No local database migration, broker-spec import, live terminal access, or real-data Forexer/Gold/Bybit walk-forward batch was performed in this session. Existing historical bars must be reused without re-extraction.

Forex/Gold profitability reports created before the contract-size PnL correction must be regenerated before any strategy ranking or promotion. Bybit Spot reports must use the explicit market configuration and stress the provisional cost assumptions; do not treat them as validated broker economics.


## Phase 2 Price Action integration — PR #39 — 2026-12-30

Main now contains a causal Price Action Engine (`libs/data/src/aat_data/price_action.py`) and a graph-connected PriceActionAgent (`libs/intelligence/src/aat_intel/agents/price_action.py`). The engine uses closed canonical bars, an explicit timezone-aware `as_of`, chronological unique timestamps and right-hand swing confirmation. The agent publishes structure, break, liquidity, FVG, order-block, supply/demand and candle-pattern context to the chief message, but explicitly does not contribute to directional voting.

This closes the initial engine/agent integration milestone only. The governing specification's independent `price_action_structure` strategy, configurable scoring, multi-timeframe confluence, broader zone lifecycle and OOS evidence remain open. Session & ADR still needs its own engine/agent and independent generated strategy families; helper functions are not equivalent to a graph-connected specialist agent.


## Session & ADR engine/agent integration — main commit 07af925 — 2026-12-30

`libs/data/src/aat_data/sessions.py` calculates Asia/Tokyo, London and New York session context using IANA timezones, so DST transitions are represented by timezone rules rather than fixed UTC offsets. Session overlap is explicit. Forex trading day rollover is 17:00 America/New_York. ADR uses only completed trading days and excludes the current trading day. Daily timeframe analysis can suppress intraday labels while retaining explicit availability metadata.

`SessionAgent` is wired into the default LangGraph fan-out and its payload is attached to the chief summary. It is explicitly context-only (`directional_vote_input=false`). This is not a strategy family: independent Asia range breakout, London momentum, New York continuation and reversal generation, holiday/session conventions, and OOS validation remain open. The commit passed main CI (checks, integration and dashboard).

## Independent Price Action strategy — PR #44 — 2026-12-30

The `price_action_structure` family is now distinct from the legacy `price_action` template. It uses right-bar-confirmed swings, close-through BOS, prior-range liquidity sweeps, FVG retests and candle confirmation. Weighted scores are evidence values, never calibrated probabilities. Structural/ATR stops, cooldown and time/structure exits are implemented. The legacy template remains for artifact compatibility; the existing H1 batch configuration was deliberately not changed in PR #44. Multi-timeframe confluence and OOS performance evidence remain open.


## User-directed backtest pause — 2026-12-30

The user explicitly instructed that backtest work stop until all remaining non-backtest development phases are complete. This instruction supersedes the earlier execution order recorded in this audit.

During the pause:
- Do not execute backtests or walk-forward research.
- Do not modify the backtest engine or research batch configuration.
- Do not re-extract existing Forexer, Gold or Bybit history.
- Continue with non-backtest phases: Session strategy families, economic event calendar and official BOJ sources, gold ETF/supply-demand data, derivatives/cross-market context, OOF Meta-Learner lifecycle, agent/strategy discovery integration, and trade-outcome learning/monitoring.
- After those phases are complete, remind the user to return to backtest corrections and validation.

PR #38 and PR #40 were merged by another process after the pause request. Those merges do not override the user's instruction. Live execution remains disabled.


## Follow-up audit — 2027-01-02

**Repository/ref inspected:** alizebarjad-ai/trading / main  
**Inspected commit:** b8bb49955c327b99379571a78500bd09b846261d  
**Change:** PR #145, "Add point-in-time online Strategy Runtime for FX, Gold and Crypto".  
**CI evidence:** PR run 1270 and post-merge main run 1271; checks, integration and dashboard all succeeded.

### Verified Strategy Runtime outcome

- The canonical online runtime is now a dependency-light package at libs/strategy_runtime/src/aat_strategy_runtime. The research/backtest package consumes it through compatibility exports; Intelligence invokes it without a dependency on Risk Kernel or Execution.
- The analysis service discovers and runs compatible families for exact FX, Gold and Crypto profiles using only stored bars that were both closed and received by as_of.
- Runtime input lineage is checked against the exact consumed bar window, including source, ingest run, first/last timestamps, row count and receipt time. The snapshot hash and candidate identity are deterministic.
- Each family is warmed on its causal historical bar sequence in a separate spawn worker with an AST allowlist and hard timeout. Only the latest closed-bar output is returned.
- Session-dependent families require the actual point-in-time SessionAgent payload and their own required session levels/ADR. A family outside its active window is marked not_applicable; missing evidence is unavailable_context and degrades the batch.
- Runtime results are returned in the analysis report and persisted idempotently in intel.strategy_runtime_runs through migration 0034_strategy_runtime_runs.
- Candidate output is analytical only. Probability, net expected value and expiry remain absent; no Signal Pipeline handoff, risk sizing, fill simulation, broker order or execution occurs. Equity is excluded from this runtime scope.

### Environment and evidence boundary

- Migration 0034 is present in the repository but was not applied to a user database. Runtime result persistence requires the authorized schema migration before use in an environment still at revision 0033.
- CI used isolated PostgreSQL fixtures. No user database was read or modified for this change.
- No new market data was downloaded, no backtest or model-training job was run, no Vercel deployment occurred, and no broker action was taken.


## Follow-up audit — Runtime-to-Signal Decision Pipeline — 2027-01-02

**Repository/ref inspected:** `alizebarjad-ai/trading` / `main`  
**Merged PR:** #146 — Connect point-in-time Strategy Runtime to the guarded decision pipeline  
**Main commit:** `92bf221c6e57752aad193a514782b3ab14a4ac6d`  
**PR CI:** run 1289; checks, integration and dashboard succeeded.

### Verified implementation

- Added `runtime_signal_pipeline.process_runtime_batch` as the fail-closed bridge from StrategyRuntimeBatch/StrategyRuntimeCandidate to the existing StrategySignal pipeline.
- Candidate identity must match the runtime batch across instrument ID, symbol, Venue, asset class, timeframe, as_of, data_ts and snapshot hash.
- The bridge requires an active Direction Model, accepted calibration, exact model snapshot/time lineage, a finite direction probability, verified and fresh cost/liquidity evidence, explicit valuation currency, positive net expected value and an expiry-policy reference.
- Net expected value is computed from explicit same-currency payoff, loss and transaction-cost inputs. Confidence remains a separate aggregation field; it is not substituted for probability.
- Four evidence-related runtime blockers can be cleared only by matching evidence. The `backtest_validation_deferred` blocker is deliberately retained.
- Aggregation rejects inconsistent model, calibration or economic evidence. SignalCoordinator metadata and audit provenance retain model, calibration, valuation, cost, liquidity and expiry references/timestamps.
- Added an end-to-end synthetic test from Runtime bridge through aggregation and the real SignalCoordinator/Risk Kernel to the in-memory PaperBrokerAdapter. The test removes the deferred blocker only from its synthetic fixture; production candidates remain blocked.

### Limits and safety boundary

- No live or active Direction Model was provisioned, trained or activated. No cost or liquidity provider was connected. The bridge is implemented but cannot pass without real upstream evidence.
- Current runtime candidates still carry `backtest_validation_deferred`; no candidate can be handed to the coordinator in production before the separately deferred backtest gate.
- No Paper readiness or live readiness is claimed. No user DB migration, market-data download, backtest, model-training job, real broker order or deployment was performed.


**Documentation follow-up:** implementation matrix, STATUS, current-state audit, docs index and ADR-0010 were updated in main commit `cc90ffc0226bfe7d7d124e37059dba043514d165`. Documentation CI run 1291 completed successfully in checks, integration and dashboard.


## Current main audit — 2027-01-02 (post PR #149)

**Repository/ref inspected:** `alizebarjad-ai/trading` / `main`  
**Current main commit:** `2f384a543e7d6b6d1efb7187fa44b4d3a359df9d`  
**Method:** read-only GitHub source, commit, branch, PR and workflow inspection. No local workstation, local PostgreSQL, Forexer terminal, Bybit account or licensed-provider session was accessed. No new tests were authored or run during this audit.

### Main-branch changes confirmed after the previous audit

- PR #147 is merged. It persists the strategy-family catalogue and applies point-in-time Session Context through the strategy engine, portfolio engine, stress and walk-forward/optimizer paths; it also corrects compounded volatility stress and stop/target invariants.
- PR #148 is merged. Opportunity ranking rejects invalid/non-finite values and invalid price levels rather than allowing NaN/boolean/range violations through.
- PR #149 is merged. Flatten is position-specific and uses a signed Risk Kernel intent. Position identity is included in the intent contract/hash and loaded into risk context. Recovery close is restricted to an authoritative matching venue position; reconciliation exceptions are limited to the explicit reduce-only emergency-exit case.
- Main's latest workflow run inspected for merge commit `2f384a5` completed successfully (run `53314902547`).
- No PR is open. PR #150 was closed without merge; its additional integration test is not part of main. The existing PR #146 synthetic E2E path remains the repository evidence for the Runtime-to-Signal-Coordinator handoff.
- The Vercel project was configured with `commandForIgnoringBuildStep: "exit 0"` and preview deployments disabled to prevent deployments while dashboard work is inactive. Existing deployment history was inspected; this audit created no deployment.

### Current readiness assessment

The repository has substantial integrated code for data provenance, official economic calendars, licensed-news adapter contracts, Bybit derivatives, FX cross-market context, Session/Price Action/ADX families, online Strategy Runtime, Runtime-to-Signal handoff, opportunity input/economics validation, MetaLearner snapshots/labels/OOF/walk-forward primitives, Risk Kernel and signed execution safety.

This is not yet a passed G0–G10 acceptance. In particular:

1. **Family-to-Regime policy:** the exact table was recovered from the user's saved correction Artifact and prior approval context. It specifies: `adx_trend` in bull/bear/trend_transition; `price_action` and `price_action_structure` in bull/bear/sideways/trend_transition; `asia_range_breakout` in sideways/low_volatility/trend_transition; `session_adr` in bull/bear/sideways; `london_momentum` and `new_york_continuation` in bull/bear/trend_transition; `session_reversal` in sideways/low_volatility; `crisis_shock` remains empty. `policy.py` has not yet been updated at this audit ref; implementation and versioned persistence remain the next code task.
2. **Local data audit G10:** actual local PostgreSQL revision, Forexer/Bybit coverage, gaps, spread history and cost completeness have not been verified from this repository-only session. No local writes or extraction occurred.
3. **Costs and liquidity:** Opportunity and Runtime-to-Signal paths fail closed without explicit verified economics and liquidity evidence. This is correct safety behavior, but provider coverage and historical commission/swap remain unverified.
4. **Licensed news/economic data:** adapters and official calendar contracts exist, but account credentials, entitlement, approved queries, actual/consensus/revision coverage and live connectivity are not certified. No provider request or new data retrieval occurred.
5. **Paper and end-to-end operational readiness:** signed flatten and the in-memory Paper adapter exist, but broker connectivity, Paper credential/database isolation, restart/recovery and full local dev cycle are not certified. No Paper activation or order occurred.
6. **Backtest:** remains intentionally deferred. No engine change, strategy research, training job, backtest or market-data extraction was performed.

### Required next actions and dependencies

- Obtain the exact Family-to-Regime table from the user's Artifact before changing Risk Kernel defaults.
- Complete remaining source-level coding gaps only where the current code audit demonstrates a concrete omission; use existing in-plan tests only and do not add a new test suite.
- After all non-backtest coding gates, perform G10 read-only inventory against the user's local data environment. This requires actual authorized access to that local environment; GitHub source inspection cannot substitute for it.
- Only after G10, report readiness and remind the user to resume the separately deferred backtest-engine correction/validation phase.


## Approved Family-to-Regime and backtest rejection diagnostics — PR #152

**Code commit:** `3deb21af74c390dbcc8eb8f7c55c0f2f84271d5e` plus family-identity propagation commit `aae3ffb8d85c1d553a89a2ca0f2be1f38e9537f6`.

- `libs/risk_kernel/src/aat_risk/policy.py`: exact user-approved family/regime matrix added to default policy parameters. Crisis-shock remains a hard empty set.
- `libs/risk_kernel/src/aat_risk/store.py`: explicit `create_family_regime_policy_version` clones the latest applicable policy, replaces only the family map and delegates to append-only `create_policy` with an explicit approver and audit event. It is not auto-run and no user DB was mutated.
- `libs/strategy_lab/src/aat_strategy_lab/risk_adapter.py`: removed legacy default-to-mean-reversion and all-regimes family injection. Missing family is rejected.
- `engine.py` and `portfolio_engine.py`: require strategy family and expose `metrics.risk_gate` counts, including rejection counts by Risk Kernel rule code.
- `optimizer.py`, `walkforward.py`, `research.py`, and `sensitivity.py`: family identity is mandatory and preserved through optimization, walk-forward folds and sensitivity perturbations; research passes the explicit family into walk-forward and stress/sensitivity consume family-bearing parameters.
- Existing unit-test helper/call sites were updated to supply family identity. No new tests were added and no backtest, optimization batch, research batch, or training run was executed.


## Current main audit — 2027-01-02 (post PRs #152–#156)

**Repository/ref inspected:** alizebarjad-ai/trading / main  
**Current main commit:** 805a3856e3ac79c950d34b468544782febb10f6e  
**Method:** read-only source, PR and workflow inspection. No local workstation, local PostgreSQL, Forexer terminal, Bybit account or licensed-provider session was accessed.

### Main-branch changes confirmed

- PR #152 is merged. Risk Kernel defaults now contain the exact user-approved Family-to-Regime matrix. The append-only policy-version helper is explicit and was not executed against any user database.
- PR #153 is merged. PaperBrokerAdapter enforces reduce-only direction and quantity, reserves remaining quantities of resting reduce-only orders, and rechecks them at fill time. Immediate market exits may close a position despite a protective stop reservation; the execution engine then cancels the resting stop. PR CI run 1364 and post-merge run 1365 passed checks, integration and dashboard.
- PR #154 is merged. The read-only deep audit now reports bar receipt timestamps and delays, spread observation provenance and coverage, broker instrument-specification completeness, and commission/swap unknown and verification counts. PR CI run 1369 passed checks, integration and dashboard. Post-merge run 1370 passed checks, integration and dashboard.
- PR #155 is merged. STATUS, implementation matrix and current-state audit now distinguish source-level implementation from local/provider/operational evidence; PR CI run 1374 passed all three groups.
- PR #156 is merged. Paper position accounting now derives average entry from the remaining open net position, preserving basis on partial closes and using the reversal fill price when a netting fill crosses zero. The existing Paper adapter test was expanded; no new test function was added. PR CI run 1377 passed all three groups; post-merge run 1378 was in progress at the time of this documentation update.
- PR #150 remains closed and unmerged. No replacement test suite was created.
- Vercel deployment records for the PR #153–#156 merge commits were empty. Both repository-level vercel.json files disable Git deployments.

### Updated readiness assessment

Source-level coding for the Family-to-Regime policy, Paper reduce-only enforcement and Paper average-entry accounting is integrated. G10 audit tooling is more complete, but G10 itself is not passed because the script has not been run against the user's local PostgreSQL database and local market-data files.

The following remain unverified and must not be reported as complete:

1. **G10 local data inventory:** exact local database revision; Forexer/Bybit instrument and timeframe coverage; bar gaps, duplicates, OHLC integrity and receipt-time lineage; historical spread coverage and provenance; broker specifications; commission, swap and liquidity completeness.
2. **Provider connectivity and entitlement:** licensed news and economic providers, approved account queries, actual/consensus/revision coverage, and gold ETF/supply-demand feeds. Contracts and fixtures do not establish live provider availability.
3. **MetaLearner/Direction readiness:** no active calibrated production model was provisioned or activated. No training or research run was performed.
4. **Paper operational readiness:** local credential/database isolation, restart/recovery, reconciliation and full dev end-to-end operation have not been verified. No Paper activation or broker order was performed.
5. **Backtest phase:** still deferred. No backtest engine correction, strategy backtest, optimization, research batch, or market-data training run was performed.

### Required sequence

- Use the expanded read-only audit against the actual local data environment; do not mutate or backfill data during this audit.
- Resolve only source-backed coding gaps that remain within the non-backtest phases, using existing in-plan checks and no out-of-plan test suite.
- Keep provider-dependent gates blocked until real credentials, entitlement and data coverage are verified.
- After G10 is actually complete, report the exact readiness state and remind the user to resume the separately deferred backtest-engine correction/validation phase. Do not start that phase without the user's explicit approval.
