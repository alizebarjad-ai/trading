"""Price Action Agent: causal market-structure and liquidity features, not trade signals."""

from __future__ import annotations

from aat_core.config.constants import AgentName, AgentStatus
from aat_core.contracts.agent import AgentMessage, EvidenceRef
from aat_data.price_action import analyze_price_action

from aat_intel.agents.base import AgentContext, agent_message, degraded_message, load_bars, load_bars_for

AGENT_VERSION = "1.4.0"
INTERMEDIATE_TIMEFRAMES = {"1m": "5m", "5m": "15m", "15m": "1h", "1h": "4h", "4h": "1d"}
HIGHER_TIMEFRAMES = {"1m": "15m", "5m": "1h", "15m": "4h", "1h": "1d"}
MIN_BARS = 40


class PriceActionAgent:
    name = AgentName.PRICE_ACTION.value
    version = AGENT_VERSION

    def __call__(self, ctx: AgentContext) -> AgentMessage:
        gateway = ctx.gateway
        if gateway is None:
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
            payload = analyze_price_action(bars, as_of=ctx.as_of, timeframe=ctx.timeframe)
        except (TypeError, ValueError) as exc:
            return degraded_message(
                agent=AgentName.PRICE_ACTION,
                version=AGENT_VERSION,
                ctx=ctx,
                reason=f"price-action analysis unavailable: {exc}",
                horizon="intraday",
            )
        structure = payload["structure"]
        intermediate_timeframe = INTERMEDIATE_TIMEFRAMES.get(ctx.timeframe)
        higher_timeframe = HIGHER_TIMEFRAMES.get(ctx.timeframe)

        def timeframe_context(timeframe: str | None) -> dict[str, object]:
            unavailable: dict[str, object] = {
                "available": False,
                "timeframe": timeframe,
                "alignment": "unavailable",
                "directional_vote_input": False,
            }
            if timeframe is None:
                return unavailable
            timeframe_bars = load_bars_for(gateway, str(ctx.instrument_id), timeframe, ctx.as_of)
            if len(timeframe_bars) < MIN_BARS:
                unavailable["reason"] = f"insufficient closed bars: {len(timeframe_bars)} (need {MIN_BARS})"
                return unavailable
            timeframe_payload = analyze_price_action(timeframe_bars, as_of=ctx.as_of, timeframe=timeframe)
            timeframe_trend = str(timeframe_payload["structure"]["trend"])
            current_trend = str(structure["trend"])
            if current_trend in {"bullish", "bearish"} and timeframe_trend in {"bullish", "bearish"}:
                alignment = "aligned" if current_trend == timeframe_trend else "conflict"
            else:
                alignment = "undetermined"
            return {
                "available": True,
                "timeframe": timeframe,
                "last_bar_at": timeframe_payload["last_bar_at"],
                "trend": timeframe_trend,
                "structure": timeframe_payload["structure"],
                "latest_break": timeframe_payload["latest_break"],
                "liquidity_sweeps": timeframe_payload["liquidity_sweeps"],
                "liquidity_levels": timeframe_payload["liquidity_levels"],
                "equal_levels": timeframe_payload["equal_levels"],
                "fair_value_gaps": timeframe_payload["fair_value_gaps"],
                "order_block": timeframe_payload["order_block"],
                "order_blocks": timeframe_payload["order_blocks"],
                "supply_demand_zones": timeframe_payload["supply_demand_zones"],
                "candle_patterns": timeframe_payload["candle_patterns"],
                "candle_confirmations": timeframe_payload["candle_confirmations"],
                "alignment": alignment,
                "directional_vote_input": False,
            }

        intermediate_context = timeframe_context(intermediate_timeframe)
        higher_context = timeframe_context(higher_timeframe)
        available_alignments = [
            str(item["alignment"])
            for item in (intermediate_context, higher_context)
            if item["available"] is True
        ]
        if "conflict" in available_alignments:
            multi_timeframe_alignment = "conflict"
        elif available_alignments and all(item == "aligned" for item in available_alignments):
            multi_timeframe_alignment = "aligned"
        else:
            multi_timeframe_alignment = "undetermined"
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
                "intermediate_timeframe_context": intermediate_context,
                "higher_timeframe_context": higher_context,
                "higher_timeframe_alignment": multi_timeframe_alignment,
                "multi_timeframe_alignment": multi_timeframe_alignment,
                "directional_vote_input": False,
                "confidence_semantics": "feature_completeness_only",
            },
            evidence=evidence,
            rationale=f"structure={structure['trend']}; confirmed_swings={confirmed}",
            model_ref="price_action_engine:1.4.0",
        )
