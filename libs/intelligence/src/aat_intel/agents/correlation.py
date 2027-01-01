"""Correlation agent (docs/04 §3): cross-instrument correlation and cross-market context.

Runs after the fan-out agents so it can condition on the market regime from
`market_regime_agent` (through `ctx.upstream`). Reads closed bars of every
seeded instrument with enough common history at `ctx.as_of`, computes Pearson
correlation of 1-bar returns over the last `window_bars` common bars, and
compares a short window with the long window to flag correlation shifts.

The agent has no side effects: the service persists the matrix into
`feature_store` after the graph run.
"""

from __future__ import annotations

import hashlib
import statistics
from itertools import combinations
from typing import Any

from aat_core.config.constants import AgentName, AgentStatus
from aat_core.contracts.agent import (
    AgentMessage,
    ChangeAlert,
    CorrelationPayload,
    EvidenceRef,
    TopPair,
)
from aat_data.cross_market import cross_market_summary

from aat_intel.agents.base import AgentContext, agent_message, degraded_message, load_bars_for

AGENT_VERSION = "1.2.0"
WINDOW_BARS = 60
SHORT_WINDOW_BARS = 20
MIN_RETURNS = 30
CHANGE_THRESHOLD = 0.4
TOP_PAIRS = 3
MIN_INSTRUMENTS = 2


def _corr(a: list[float], b: list[float]) -> float:
    try:
        value = statistics.correlation(a, b)
    except statistics.StatisticsError:
        return 0.0  # a constant series has no defined correlation
    return round(max(-1.0, min(1.0, value)), 4)


class CorrelationAgent:
    name = AgentName.CORRELATION.value
    version = AGENT_VERSION

    def __call__(self, ctx: AgentContext) -> AgentMessage:
        if ctx.gateway is None:
            return degraded_message(
                agent=AgentName.CORRELATION, version=AGENT_VERSION, ctx=ctx, reason="no data source"
            )
        closes: dict[str, dict[Any, float]] = {}
        instrument_ids: dict[str, str] = {}
        instrument_symbols: dict[str, str] = {}
        instrument_venues: dict[str, str] = {}
        for inst in ctx.gateway.list_instruments():
            bars = load_bars_for(
                ctx.gateway, inst.instrument_id, ctx.timeframe, ctx.as_of, count=WINDOW_BARS + 10
            )
            if len(bars) >= MIN_RETURNS + 1:
                instrument_key = (
                    f"{inst.venue.strip().lower()}:{inst.symbol.strip().upper()}:{inst.instrument_id}"
                )
                closes[instrument_key] = {b.ts: float(b.close) for b in bars}
                instrument_ids[instrument_key] = inst.instrument_id
                instrument_symbols[instrument_key] = inst.symbol
                instrument_venues[instrument_key] = inst.venue
        if len(closes) < MIN_INSTRUMENTS:
            return degraded_message(
                agent=AgentName.CORRELATION,
                version=AGENT_VERSION,
                ctx=ctx,
                reason=f"need {MIN_INSTRUMENTS} instruments with history, got {len(closes)}",
            )
        common = sorted(set.intersection(*(set(m) for m in closes.values())))
        if len(common) < MIN_RETURNS + 1:
            return degraded_message(
                agent=AgentName.CORRELATION,
                version=AGENT_VERSION,
                ctx=ctx,
                reason=f"insufficient common bars: {len(common)}",
            )
        common = common[-(WINDOW_BARS + 1) :]
        instrument_keys = sorted(closes)
        returns: dict[str, list[float]] = {
            key: [closes[key][common[i]] / closes[key][common[i - 1]] - 1.0 for i in range(1, len(common))]
            for key in instrument_keys
        }
        matrix: dict[str, dict[str, float]] = {
            a: {b: 1.0 if a == b else _corr(returns[a], returns[b]) for b in instrument_keys}
            for a in instrument_keys
        }
        aligned_closes = {key: [closes[key][ts] for ts in common] for key in instrument_keys}
        cross_market = cross_market_summary(aligned_closes)

        pairs: list[tuple[float, str, str]] = [
            (matrix[a][b], a, b) for a, b in combinations(instrument_keys, 2)
        ]
        pairs.sort(key=lambda p: (-abs(p[0]), p[1], p[2]))
        top_pairs = [TopPair(a=a, b=b, correlation=c) for c, a, b in pairs[:TOP_PAIRS]]

        alerts: list[ChangeAlert] = []
        for long_c, a, b in pairs:
            short_c = _corr(returns[a][-SHORT_WINDOW_BARS:], returns[b][-SHORT_WINDOW_BARS:])
            delta = round(short_c - long_c, 4)
            if abs(delta) >= CHANGE_THRESHOLD:
                alerts.append(
                    ChangeAlert(a=a, b=b, short_correlation=short_c, long_correlation=long_c, delta=delta)
                )

        regime_name: str | None = None
        regime_msg = ctx.upstream.get(AgentName.MARKET_REGIME.value)
        if regime_msg is not None and regime_msg.status is AgentStatus.OK:
            regime_name = str(regime_msg.payload.get("regime")) if regime_msg.payload.get("regime") else None

        n_returns = len(common) - 1
        last_ts = common[-1]
        universe_material = "|".join(instrument_keys)
        universe_hash = hashlib.sha256(universe_material.encode("utf-8")).hexdigest()[:12]
        matrix_ref = f"corr:v3:{ctx.timeframe}:{last_ts.isoformat()}:{n_returns}:{universe_hash}"
        payload: dict[str, Any] = CorrelationPayload(
            matrix_ref=matrix_ref,
            timeframe=ctx.timeframe,
            window_bars=n_returns,
            last_bar_ts=last_ts,
            instruments=instrument_keys,
            instrument_ids=instrument_ids,
            instrument_symbols=instrument_symbols,
            instrument_venues=instrument_venues,
            matrix=matrix,
            top_pairs=top_pairs,
            regime_conditioned=regime_name,
            change_alerts=alerts,
            cross_market=cross_market,
        ).model_dump(mode="json")
        return agent_message(
            agent=AgentName.CORRELATION,
            version=AGENT_VERSION,
            ctx=ctx,
            status=AgentStatus.OK,
            confidence=round(min(1.0, n_returns / WINDOW_BARS), 4),
            horizon="days",
            payload=payload,
            evidence=[
                EvidenceRef(
                    kind="correlation_matrix",
                    ref=matrix_ref,
                    published_at=last_ts,
                    note=f"{len(instrument_keys)} instruments, {n_returns} returns",
                )
            ],
            rationale=f"{len(alerts)} correlation shift alerts",
            model_ref="correlation_pearson_cross_market:v3",
        )
