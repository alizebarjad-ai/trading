# Price Action Engine

## Purpose and boundary

The Price Action Engine converts closed OHLCV bars into deterministic, versioned analytical features. It is not a strategy, does not create an order intent, and has no access to the Risk Kernel or execution adapters. Its output is contextual evidence for downstream agents and strategy research.

## Current output

The first implementation emits:

- Confirmed swing highs and lows with HH/HL/LH/LL labels.
- Market structure state (bullish, bearish, neutral).
- The latest close-confirmed BOS or CHoCH event.
- Buy-side and sell-side sweeps/reclaims against rolling range, equal levels, previous completed day/week, and completed Asia-session high/low.
- Equal-high and equal-low clusters with touch count and confirmation time.
- Configurable calendar/session timezone and Asia-session boundaries; incomplete Asia sessions are not exposed as completed levels.
- Three-candle fair-value gaps with open, mitigated, or filled state.
- Displacement-confirmed order-block candidates and supply/demand zones.
- Doji, pin-bar, engulfing, inside-bar, outside-bar, rejection, momentum, morning-star and evening-star patterns.
- ATR, distances from the current close to confirmed swing levels, timeframe identity, and an explicitly uncalibrated swing-evidence strength descriptor.
- Next-bar confirmation events for directional candlestick patterns, with pattern and confirmation timestamps.
- Prior completed day/week and completed Asia-session liquidity levels, with same-bar sweep/reclaim events where applicable.

## Causality and data contract

- Input is the canonical Bar type. Bar timestamps represent candle close time.
- The analysis requires a timezone-aware as_of value and excludes bars after it.
- Input bars must be strictly chronological and have unique timestamps.
- OHLC values must be finite, positive, and internally consistent.
- A swing is not visible until the configured right-hand confirmation bars have closed. The output preserves both pivot_at and confirmed_at.
- The current break event is emitted only when the latest close crosses a confirmed swing level relative to the preceding close.
- Every snapshot includes a schema version, visible bar range, as_of, and provenance flags.

## Integration policy

The Price Action Agent runs as an independent LangGraph node. It exposes the same causal structure, liquidity levels and sweeps, FVG, order-block and supply/demand evidence for both the intermediate and higher timeframe, alongside their trend alignment with the current timeframe. The three levels are current, intermediate and higher timeframe; the agent loads both additional series as of the same timestamp and only closed bars are analyzed. Higher-timeframe bars are loaded as of the same timestamp and only closed bars are analyzed. The payload is attached to the chief intelligence summary for context, but it is explicitly excluded from the directional probability vote until a separate validation phase establishes reliable calibration and conflict rules. The payload is attached to the chief intelligence summary for context, but it is explicitly excluded from the directional probability vote until a separate validation phase establishes reliable calibration and conflict rules.

The agent confidence field measures feature completeness only. It is not a directional probability, strategy expectancy, or evidence of profitability.

## Deliberate limitations

This phase does not implement strategy generation, parameter optimization, backtesting, paper trading, or live execution. Cross-timeframe zone scoring and calibrated confluence weights remain deferred until out-of-sample validation. The feature engine reports prior-day and prior-week levels using the configured IANA timezone and Asia-session levels using explicitly configured session hours (defaults: UTC 00:00–08:00). These defaults are configuration choices, not universal market-session definitions. The strategy template now detects a close-confirmed structure break, identifies the nearest opposing candle as an order-block candidate, tracks invalidation, and permits one later confirmed retest as a separately weighted entry component. The feature engine also returns a bounded collection of displacement-confirmed order blocks with active, mitigated or invalidated lifecycle state, evaluated only through the requested as-of time. No volume-profile or synthetic liquidity proxy is used. Instrument-specific thresholds remain configurable work for later calibration. No profitability claim is made.


## Independent Price Action structure strategy

The strategy catalogue includes a separate `price_action_structure` family. It is not the legacy `price_action` template: it uses right-bar-confirmed swing points, close-through BOS and CHoCH events, prior-range liquidity sweeps/reclaims, fair-value-gap retests, displacement-confirmed order-block retests, compact supply/demand-base retests, and pin-bar, engulfing and three-candle star confirmations. Entry scores are weighted evidence sums, not probabilities. CHoCH and BOS have separate score components; Order Block and supply/demand zones have separate lifecycles and weights. The default score threshold requires confluence; parameter validation prevents a threshold that exceeds the maximum available score.

Stops combine ATR distance with the latest confirmed structural invalidation level. Targets use a confirmed structural swing level when it clears the configured minimum reward-to-risk; otherwise they fall back to the larger of the ATR target and the minimum reward-to-risk distance. Exits use opposite structural breaks, invalidation of the latest confirmed swing or a maximum holding period. All calculations use only bars available at the current close; execution remains on the next bar through the existing event-driven backtest engine. The H1 research batch configuration remains unchanged while backtest work is paused; this family is available for later evaluation.

Implementation is not evidence of profitability. The family still requires cost-aware walk-forward, stress, regime-cohort and G1–G12 evaluation on existing Forexer, Gold and Bybit history.
