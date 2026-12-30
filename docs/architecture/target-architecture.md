# AAT Target Architecture

**Status:** target design; not a claim that every component is implemented.  
**Authority:** the existing architecture baseline and ADRs remain authoritative where this document does not explicitly identify a gap.

## Operating principles

1. All decisions are point-in-time: data must have been published and received by the decision timestamp.
2. Every market-data read is scoped by canonical instrument identity, venue, timeframe, and `as_of`.
3. Research, paper execution, and live execution share strategy and risk contracts, but have separate execution modes and credentials.
4. Agents produce evidence-bearing analysis only. They never submit orders or mutate risk policy.
5. Risk Kernel is the sole authority for order permission and sizing constraints.
6. No strategy/model is promoted from in-sample performance. Promotion requires reproducible OOS evidence and controlled paper/forward evaluation.
7. Missing cost, stale data, incomplete analysis, unknown order state, or failed dependencies must degrade or reject, never silently default to zero or success.

## Logical flow

```text
Forexer MT5 ─┐
Bybit ───────┼─> Ingestion / Raw Evidence / Quality & Lineage
FRED/CFTC ───┤                 |
Official News┘                 v
                     Canonical Point-in-Time Store
                               |
                    Features & Market Context
                               |
        ┌──────────────────────┼──────────────────────┐
        v                      v                      v
 Technical / PA /       Macro / Fundamental     News / Sentiment /
 Session / Regime       / Cross-Asset           Volatility / Events
        └──────────────────────┼──────────────────────┘
                               v
                  ML Forecasts + OOF Meta-Learner
                               |
                    Chief Intelligence / Conflict
                       & Evidence Resolution
                               |
                 Strategy Discovery / Evaluation
                               |
                 Validated Strategy + Cost Model
                               |
                    Opportunity / EV Ranking
                               |
                   Portfolio Compatibility Check
                               |
                         Risk Kernel
                               |
                    Execution Orchestrator
                       /              \
                Forexer MT5          Bybit
                                     /
                     Fills / Reconciliation
                               |
                 Trade Outcomes / Audit / Monitoring
                               |
                 Drift → Retrain Candidate → Gate
                               |
                    Controlled Promotion / Rollback
```

## Component boundaries

| Layer | Owns | Must not own |
|---|---|---|
| Data | ingestion, raw payloads, canonical instruments, quality, lineage, point-in-time reads | trading decisions |
| Market analysis | deterministic indicators, market structure, session and cross-asset context | order submission |
| Intelligence agents | evidence-backed specialist analysis and uncertainty | risk policy or broker credentials |
| ML | feature/label pipelines, training, calibration, OOF predictions, registry | direct execution |
| Strategy Lab | hypothesis, strategy generation, sandbox, backtest, robustness, lifecycle | bypassing Risk Kernel |
| Opportunity Engine | executable trade plan, net EV, uncertainty, expiration, ranking | final permission to trade |
| Portfolio | exposure, correlation, capacity, allocation proposal | changing hard risk controls |
| Risk Kernel | deterministic policy, sizing, limits, kill switch, signed decision | LLM calls |
| Execution | idempotent order lifecycle, broker adapter, fills, reconciliation, recovery | strategy generation or risk override |
| Learning | outcomes, attribution, drift, candidate retraining and promotion workflow | unreviewed activation |

## Required shared identities

Every analysis and research artifact must retain:
- canonical `instrument_id`, `symbol`, `venue`, and broker/venue symbol;
- timeframe and timezone convention;
- `as_of`, bar close timestamp, published/received timestamps where relevant;
- ingestion run, source, source/data version;
- feature-set version, model reference, agent version;
- strategy ID/version, parameter set, cost-model version;
- backtest/run ID and validation evidence.

## Agent orchestration

Independent agents run in parallel only when their input dependencies are satisfied. Each result carries status, version, confidence, horizon, evidence, and data/model references. A timeout, stale result, schema failure, or missing critical agent is explicit in the graph state. The Chief may report a partial/degraded assessment, but must not convert missing evidence into a directional vote.

Conflicts are represented explicitly by source, direction, horizon, confidence, and evidence. A conflict is not resolved by a simple uncalibrated sum. The Chief may abstain when evidence is inconsistent or stale.

## ML lifecycle

Training datasets are immutable snapshots with point-in-time features and labels. Meta-model training consumes out-of-fold predictions only. Evaluation is chronological and purged/embargoed where labels overlap. Candidate models are calibrated, compared with both a simple baseline and current champion, registered as candidates, then promoted only through an auditable gate. Inference records model version, feature version, calibration version, and prediction timestamp.

## Strategy lifecycle

LLM-generated hypotheses are proposals, not evidence of edge. Generated strategies pass syntax/AST and sandbox controls, deterministic backtests, realistic cost models, walk-forward and purged validation, parameter sensitivity, Monte Carlo/stress tests, multiple-testing controls, and untouched OOS evaluation. Rejected candidates remain recorded. Active versions are immutable; improvements create a new version and cannot silently replace a champion.

## Execution and learning

Execution accepts only signed, unexpired Risk Kernel decisions. Unknown submit outcomes are reconciled before any retry. Every fill, fee, swap/funding, slippage, stop modification, and exit reason is recorded. Learning compares forecast and realized outcomes, attributes costs and execution deviations, detects model/strategy drift, and creates candidates. It never changes active live models or strategies in place.

## Deployment gates

- Research: historical data and cost assumptions fully identified.
- Paper: deterministic run IDs, no live credentials, full risk and execution audit.
- Forward: continuous paper/shadow period, monitored data quality and operational availability.
- Live candidate: human approval, broker-specific contract verification, small risk caps, tested recovery and kill switch.
- Live: never enabled by a backtest result alone.
