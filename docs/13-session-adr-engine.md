# Session & ADR Engine

## Purpose and boundary

The Session & ADR Engine produces time-zone-aware session context and non-authoritative setup candidates from canonical closed bars. It is an analytical feature source for the Session Agent, not a risk decision or execution authority.

## Market windows

All session boundaries are local market times using IANA timezones, so daylight-saving transitions are handled by the timezone database:

- Asia / Tokyo: 09:00-18:00 Asia/Tokyo.
- London: 08:00-17:00 Europe/London.
- New York: 08:00-17:00 America/New_York.

Sessions are not mutually exclusive. A timestamp can belong to more than one session; in particular, London/New York overlap is represented explicitly rather than hidden by a priority rule.

The Forex trading day rolls at 17:00 America/New_York. The engine assigns each closed bar to that trading day before calculating ranges.

## Features

- Active session set at as_of, including simultaneous overlaps.
- Session high/low, bar count, first and last visible bar for Asia, London and New York.
- Per-day session history for recent trading days.
- Current and previous Forex trading-day ranges.
- Average Daily Range (ADR), using only the configured number of fully completed trading days.
- Current-day ADR consumption and remaining ADR.
- Explicit schema version, visible bar window and point-in-time provenance.

## Causality and validation

- Input is the canonical Bar type; timestamps represent candle close time.
- as_of must be timezone-aware. Bars after as_of are excluded.
- Bars must be strictly chronological and have unique timestamps.
- OHLC values must be finite, positive and internally consistent.
- The current trading day is never included in the ADR average.
- Daily timeframe runs can suppress intraday session labels while retaining the graph node and its explicit availability flag.

## Integration policy

SessionAgent is an independent LangGraph node. Its payload is attached to the chief summary as market context, but is explicitly excluded from the directional vote. Confidence describes feature coverage only, not the probability of a profitable trade.

## Independent session pattern features

The data layer now exposes a separate, deterministic pattern evaluator for:

- Asia range breakout after the Tokyo range is complete, filtered by the actual completed-day ADR.
- Liquidity sweep and close reclaim against completed Asia or prior-day levels.
- London momentum expansion while ADR capacity remains.
- New York continuation or reversal against the London range observed strictly before the signal bar.

The evaluator uses the same IANA-timezone session definitions and 17:00 New York Forex-day rollover as the session context engine. It returns research candidates with reference levels, ATR-based stop/target distances, ADR consumption and explicit provenance. It does not produce directional probabilities, order intents, risk approvals or execution authority.

SessionAgent exposes these candidates in a separate payload field. They remain excluded from the directional vote. The engine is not wired into the deferred backtest adapter and no strategy performance claim is made.

## Deliberate limitations

Instrument-specific parameter profiles, holiday calendars, futures sessions, volume-profile analysis and the later backtest-adapter integration remain future work. No backtest or paper-trading run is part of this phase.
