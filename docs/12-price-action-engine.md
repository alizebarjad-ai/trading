# Price Action Engine

## Purpose and boundary

The Price Action Engine converts closed OHLCV bars into deterministic, versioned analytical features. It is not a strategy, does not create an order intent, and has no access to the Risk Kernel or execution adapters. Its output is contextual evidence for downstream agents and strategy research.

## Current output

The first implementation emits:

- Confirmed swing highs and lows with HH/HL/LH/LL labels.
- Market structure state (bullish, bearish, neutral).
- The latest close-confirmed BOS or CHoCH event.
- Buy-side and sell-side liquidity sweeps.
- Equal-high and equal-low clusters.
- Three-candle fair-value gaps with open, mitigated, or filled state.
- Displacement-confirmed order-block candidates and supply/demand zones.
- Doji, pin-bar, engulfing, inside-bar, outside-bar, rejection, momentum, morning-star and evening-star patterns.
- ATR and explicit data provenance.

## Causality and data contract

- Input is the canonical Bar type. Bar timestamps represent candle close time.
- The analysis requires a timezone-aware as_of value and excludes bars after it.
- Input bars must be strictly chronological and have unique timestamps.
- OHLC values must be finite, positive, and internally consistent.
- A swing is not visible until the configured right-hand confirmation bars have closed. The output preserves both pivot_at and confirmed_at.
- The current break event is emitted only when the latest close crosses a confirmed swing level relative to the preceding close.
- Every snapshot includes a schema version, visible bar range, as_of, and provenance flags.

## Integration policy

The Price Action Agent runs as an independent LangGraph node. It exposes the same causal structure, liquidity, FVG, order-block and supply/demand evidence for the configured higher timeframe, alongside the higher-timeframe trend and alignment. The payload is attached to the chief intelligence summary for context, but it is explicitly excluded from the directional probability vote until a separate validation phase establishes reliable calibration and conflict rules.

The agent confidence field measures feature completeness only. It is not a directional probability, strategy expectancy, or evidence of profitability.

## Deliberate limitations

This phase does not implement strategy generation, parameter optimization, backtesting, paper trading, or live execution. Cross-timeframe zone scoring and calibrated confluence weights remain deferred until out-of-sample validation. The strategy template now detects a close-confirmed structure break, identifies the nearest opposing candle as an order-block candidate, tracks invalidation, and permits one later confirmed retest as a separately weighted entry component. The feature engine also returns a bounded collection of displacement-confirmed order blocks with active, mitigated or invalidated lifecycle state, evaluated only through the requested as-of time. No volume-profile or synthetic liquidity proxy is used. Instrument-specific thresholds remain configurable work for later calibration. No profitability claim is made.


## Independent Price Action structure strategy

The strategy catalogue now includes a separate `price_action_structure` family. It is not the legacy `price_action` template: it uses right-bar-confirmed swing points, close-through break-of-structure events, prior-range liquidity sweeps, fair-value-gap retests and candle confirmation. Entry scores are weighted evidence sums, not probabilities. The default score threshold requires confluence; parameter validation prevents a threshold that exceeds the maximum available score.

Stops combine ATR distance with the latest confirmed structural invalidation level. Exits use opposite structural breaks, invalidation of the latest confirmed swing or a maximum holding period. All calculations use only bars available at the current close; execution remains on the next bar through the existing event-driven backtest engine. The H1 research batch configuration remains unchanged while backtest work is paused; this family is available for later evaluation.

Implementation is not evidence of profitability. The family still requires cost-aware walk-forward, stress, regime-cohort and G1–G12 evaluation on existing Forexer, Gold and Bybit history.
