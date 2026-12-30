"""Price Action Agent: causal market-structure and liquidity features, not trade signals."""

from __future__ import annotations

from aat_core.config.constants import AgentName, AgentStatus
from aat_core.contracts.agent import AgentMessage, EvidenceRef
from aat_data.price_action import analyze_price_action

from aat_intel.agents.base import AgentContext, agent_message, degraded_message, load_bars

AGENT_VERSION = "1.0.0"
MIN_BARS = 40


class PriceActionAgent:
    name = AgentName.PRICE_ACTION.value
    version = AGENT_VERSION

    def __call__(self, ctx: AgentContext) -> AgentMessage:
        if ctx.gateway is None:
            return degraded_message(
                agent=AgentName.PRICE_ACTION,
                version=AGENT_VERSION,
                ctx=ctx,
                reason="no data source",
                horizon="intraday",
            )
        bars = load_bars(ctx)
        if len(bars) < MIN_BARS:
            return degraded_message(
                agent=AgentName.PRICE_ACTION,
                version=AGENT_VERSION,
                ctx=ctx,
                reason=f"insufficient history: {len(bars)} bars (need {MIN_BARS})",
                horizon="intraday",
            )
        try:
            payload = analyze_price_action(bars, as_of=ctx.as_of)
        except (TypeError, ValueError) as exc:
            return degraded_message(
                agent=AgentName.PRICE_ACTION,
                version=AGENT_VERSION,
                ctx=ctx,
                reason=f"price-action analysis unavailable: {exc}",
                horizon="intraday",
            )
        structure = payload["structure"]
        # Confidence is feature completeness, not probability of a profitable direction.
        confirmed = int(structure["swing_count"])
        confidence = min(0.95, 0.4 + min(confirmed, 10) * 0.05)
        last_ts = bars[-1].ts
        evidence = [
            EvidenceRef(
                kind="bar_window",
                ref=f"{ctx.instrument_id}:{ctx.timeframe}:{payload['window_start']}..{payload['last_bar_at']}",
                published_at=last_ts,
                note=f"{len(bars)} closed bars; causal price-action features",
            )
        ]
        return agent_message(
            agent=AgentName.PRICE_ACTION,
            version=AGENT_VERSION,
            ctx=ctx,
            status=AgentStatus.OK,
            confidence=round(confidence, 4),
            horizon="intraday" if ctx.timeframe != "1d" else "days",
            payload={
                **payload,
                "directional_vote_input": False,
                "confidence_semantics": "feature_completeness_only",
            },
            evidence=evidence,
            rationale=f"structure={structure['trend']}; confirmed_swings={confirmed}",
            model_ref="price_action_engine:1.0.0",
        )
