# ADR-0010 — Runtime-to-Signal Decision Pipeline

- Date: 2027-01-02
- Status: Accepted and integrated
- Governing authority: GOVERNING_SPECIFICATION_v1.2.md, priority 5 — Decision/Risk Pipeline
- PR: #146
- Main commit: 92bf221c6e57752aad193a514782b3ab14a4ac6d
- PR CI: run 1289; checks, integration and dashboard passed

## Context

Online Strategy Runtime produces analytical candidates with deterministic identity and point-in-time source lineage. It does not produce calibrated probability, verified transaction costs, liquidity evidence, net expected value or an expiry policy. The existing Signal Pipeline and SignalCoordinator must not infer these values or accept partially evidenced candidates.

## Decisions

1. **Explicit bridge.** `runtime_signal_pipeline.process_runtime_batch` is the only supported adapter from StrategyRuntimeBatch to the existing StrategySignal pipeline. It checks exact candidate/batch identity, Venue, instrument, asset class, timeframe, `as_of`, data timestamp and snapshot hash.
2. **Direction Model evidence.** Every candidate requires an active Direction Model, accepted calibration, model ref/version, exact model decision time and matching data snapshot. Direction probability is separate from strategy confidence and model agreement.
3. **Economic gate.** Gross payoff, expected loss and transaction cost must be finite explicit Decimal values in one valuation currency. Net expected value is calculated as:
   `p × gross_payoff − (1 − p) × expected_loss − transaction_cost`.
   Non-positive net EV is rejected. No heuristic probability or invented cost is accepted.
4. **Market evidence freshness.** Cost and liquidity each require a verified status, source reference and timezone-aware observation time. Observations must not be later than decision `as_of` and must be within 120 seconds. No proxy or fallback is substituted.
5. **Expiry and eligibility.** An explicit expiry-policy reference and future expiry timestamp are mandatory. Strategy identity, independence group and allowed regimes are required.
6. **Aggregation provenance.** Signals with inconsistent model, calibration, economic, cost or liquidity evidence are rejected rather than blended. Model probability and all source references/timestamps are preserved through the aggregate and coordinator audit metadata.
7. **Risk gateway.** SignalCoordinator remains the only route beyond aggregation. Existing signed RiskDecision verification, exact portfolio/account binding, idempotency, expiry and Paper-only execution mode are preserved.
8. **Deferred gate remains authoritative.** The bridge may resolve only probability, net-EV, cost/liquidity and expiry blockers when matching evidence is supplied. `backtest_validation_deferred` is never cleared by this adapter.

## Consequences

- Runtime candidates cannot silently become executable signals using confidence as probability or generic cost assumptions.
- The signal pipeline is connected to Runtime and the existing risk gateway, but production handoff remains blocked until real Direction Model/economic/liquidity evidence is available and the deferred backtest gate is completed.
- The end-to-end test uses synthetic evidence and the in-memory PaperBrokerAdapter. It verifies component wiring, not Paper readiness or profitability.
- No live data, user database migration, training, backtest, real order or deployment is part of this ADR.
