# AAT Current-State Audit

**Audit date:** 2026-12-30  
**Repository/ref inspected:** `alizebarjad-ai/trading` / `main`  
**Inspected commit:** `c3206ccc91580eb59b5e5e77570828d46fb49a42`  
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
