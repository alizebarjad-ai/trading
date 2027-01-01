# ADR-0009 — Online Strategy Runtime for FX, Gold and Crypto

- Date: 2027-01-02
- Status: Accepted and integrated
- Governing authority: GOVERNING_SPECIFICATION_v1.2.md, non-backtest Strategy/Runtime priority
- PR: #145
- Main commit: b8bb49955c327b99379571a78500bd09b846261d
- CI: PR run 1270 and post-merge run 1271; checks, integration and dashboard passed

## Context

The strategy family catalogue and code generator previously lived in the research/backtest package. The online analysis graph needed a bounded analytical invocation path without importing the backtest engine, Risk Kernel or Execution service. The runtime must preserve point-in-time data lineage and must not convert unvalidated strategy output into an executable trading decision.

## Decisions

1. **Separate package boundary.** aat-strategy-runtime owns the canonical family registry, generator, typed contracts and sandbox. aat-strategy-lab remains a consumer and keeps compatibility re-exports.
2. **Exact market identity.** Runtime profiles bind the immutable instrument ID, symbol, Venue, asset class and canonical timeframe. Current scope is Forex, Gold and Crypto; Equity is excluded.
3. **Point-in-time input.** Only stored bars closed and received by the decision as_of are eligible. Source/ingest identity, receipt time, exact consumed window and row count are checked. Snapshot and candidate IDs are deterministic and provenance-bound.
4. **Causal invocation.** Each strategy family is warmed over the ordered historical bar sequence; only the latest closed-bar output is returned. Execution uses a separate spawn worker, AST allowlist and hard timeout.
5. **Session gates.** Session-dependent families require the actual SessionAgent payload with matching as_of and last-bar timestamp, plus family-specific session levels and ADR. Out-of-window families are not_applicable; missing or invalid required evidence is unavailable_context and degrades the batch.
6. **Persistence.** Results are stored idempotently by graph run in intel.strategy_runtime_runs using additive migration 0034_strategy_runtime_runs. The migration is committed but was not applied to any user database.
7. **No implicit execution.** Candidates are analytical evidence only. Calibrated probability, net expected value and expiry remain null; no StrategySignal handoff, risk sizing, fills, PnL or broker orders are created. The Signal Pipeline remains gated on its separate model/economic validation work.

## Consequences

- Intelligence can invoke strategy families without depending on the backtest package or execution stack.
- Runtime output is auditable and reproducible against a specific stored-data snapshot.
- A database still at migration revision 0033 must receive the authorized migration 0034 before runtime result persistence is available.
- Completing this ADR does not certify profitability, live readiness, Paper readiness or the complete Strategy Signal/Risk pipeline.
