# Unified Strategy Runtime Decision Orchestration

This document describes the integrated `aat_strategy_lab.run_strategy_decision_cycle` entry point. It chains exact point-in-time market bars and source lineage through Strategy Runtime discovery, candidate/evidence binding, net expected-value opportunity construction and ranking, StrategySignal aggregation, and the existing SignalCoordinator/Risk Kernel path.

Ranking is analytical only. The runtime's `backtest_validation_deferred` blocker remains binding and prevents StrategySignal promotion and coordinator hand-off. Missing or stale active-model, calibration, verified cost/liquidity, economics, expiry, instrument identity or provenance evidence fails closed.

The caller supplies bars, source references, evidence, aggregation context and a configured coordinator. This entry point performs no data acquisition, model training, migration, database write, backtest, research batch, Paper activation or broker order. The provisional Forexer commission=0/swap=0 assumption does not count as verified transaction-cost evidence.

Operational caller/worker activation, verified provider evidence, backtest correction/validation and Paper readiness remain separate gates.