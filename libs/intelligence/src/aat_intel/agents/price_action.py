"""Price Action Agent: causal market-structure and liquidity features, not trade signals."""

from __future__ import annotations

from aat_core.config.constants import AgentName, AgentStatus
from aat_core.contracts.agent import AgentMessage, EvidenceRef
from aat_data.price_action import analyze_price_action

from aat_intel.agents.base import AgentContext, agent_message, degraded_message, load_bars, load_bars_for

AGENT_VERSION = "1.4.0"
HIGHER_TIMEFRAMES = {"1m": "5m", "5m": "15m", "15m": "1h", "1h": "4h", "4h": "1d"}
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
        higher_timeframe = HIGHER_TIMEFRAMES.get(ctx.timeframe)
        higher_context: dict[str, object] = {
            "available": False,
            "timeframe": higher_timeframe,
            "alignment": "unavailable",
            "directional_vote_input": False,
        }
        higher_bars = (
            load_bars_for(ctx.gateway, str(ctx.instrument_id), higher_timeframe, ctx.as_of)
            if higher_timeframe is not None
            else []
        )
        if higher_timeframe is not None and len(higher_bars) >= MIN_BARS:
            higher_payload = analyze_price_action(higher_bars, as_of=ctx.as_of)
            higher_trend = str(higher_payload["structure"]["trend"])
            current_trend = str(structure["trend"])
            if current_trend in {"bullish", "bearish"} and higher_trend in {"bullish", "bearish"}:
                alignment = "aligned" if current_trend == higher_trend else "conflict"
            else:
                alignment = "undetermined"
            higher_context = {
                "available": True,
                "timeframe": higher_timeframe,
                "last_bar_at": higher_payload["last_bar_at"],
                "trend": higher_trend,
                "structure": higher_payload["structure"],
                "latest_break": higher_payload["latest_break"],
                "liquidity_sweeps": higher_payload["liquidity_sweeps"],
                "equal_levels": higher_payload["equal_levels"],
                "fair_value_gaps": higher_payload["fair_value_gaps"],
                "order_block": higher_payload["order_block"],
                "order_blocks": higher_payload["order_blocks"],
                "supply_demand_zones": higher_payload["supply_demand_zones"],
                "candle_patterns": higher_payload["candle_patterns"],
                "alignment": alignment,
                "directional_vote_input": False,
            }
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
                "higher_timeframe_context": higher_context,
                "higher_timeframe_alignment": higher_context["alignment"],
                "directional_vote_input": False,
                "confidence_semantics": "feature_completeness_only",
            },
            evidence=evidence,
            rationale=f"structure={structure['trend']}; confirmed_swings={confirmed}",
            model_ref="price_action_engine:1.3.0",
        )
