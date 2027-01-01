"""Session and ADR Agent: time-zone-aware session context, not a directional vote."""

from __future__ import annotations

from aat_core.config.constants import AgentName, AgentStatus
from aat_core.contracts.agent import AgentMessage, EvidenceRef
from aat_data.session_patterns import analyze_session_strategies
from aat_data.sessions import SessionConfig, analyze_sessions

from aat_intel.agents.base import AgentContext, agent_message, degraded_message, load_bars

AGENT_VERSION = "1.3.0"
MIN_BARS = 24
LOOKBACK_BARS = 520


class SessionAgent:
    name = AgentName.SESSION.value
    version = AGENT_VERSION

    def __call__(self, ctx: AgentContext) -> AgentMessage:
        if ctx.gateway is None:
            return degraded_message(
                agent=AgentName.SESSION,
                version=AGENT_VERSION,
                ctx=ctx,
                reason="no data source",
                horizon="intraday",
            )
        bars = load_bars(ctx, count=LOOKBACK_BARS)
        if len(bars) < MIN_BARS:
            return degraded_message(
                agent=AgentName.SESSION,
                version=AGENT_VERSION,
                ctx=ctx,
                reason=f"insufficient history: {len(bars)} bars (need {MIN_BARS})",
                horizon="intraday",
            )
        try:
            session_config = (
                SessionConfig(trading_day_timezone="UTC", trading_day_rollover_hour=0)
                if ctx.asset_class == "crypto"
                else SessionConfig()
            )
            payload = analyze_sessions(
                bars,
                as_of=ctx.as_of,
                config=session_config,
                include_intraday_sessions=ctx.timeframe != "1d",
            )
        except (TypeError, ValueError) as exc:
            return degraded_message(
                agent=AgentName.SESSION,
                version=AGENT_VERSION,
                ctx=ctx,
                reason=f"session analysis unavailable: {exc}",
                horizon="intraday",
            )
        strategy_candidates: dict[str, object] = {
            "available": False,
            "reason": (
                "session pattern evaluation is intraday-only"
                if ctx.timeframe == "1d"
                else f"session strategy patterns are not configured for {ctx.asset_class}"
            ),
            "signals": [],
        }
        if ctx.timeframe != "1d" and ctx.asset_class in {"forex", "gold", "crypto"}:
            try:
                candidate_payload = analyze_session_strategies(
                    bars,
                    as_of=ctx.as_of,
                    session_config=session_config,
                )
                strategy_candidates = {
                    "available": True,
                    **candidate_payload,
                    "reference_price": str(bars[-1].close),
                    "reference_price_semantics": "latest_closed_bar_close",
                }
            except (TypeError, ValueError) as exc:
                strategy_candidates = {
                    "available": False,
                    "reason": f"session pattern evaluation unavailable: {exc}",
                    "signals": [],
                }
        adr_samples = int(payload["adr_samples"])
        session_count = len(payload["active_sessions"])
        confidence = min(0.95, 0.4 + min(adr_samples, 14) * 0.025 + min(session_count, 3) * 0.05)
        last_ts = bars[-1].ts
        evidence = [
            EvidenceRef(
                kind="bar_window",
                ref=f"{ctx.instrument_id}:{ctx.timeframe}:{payload['window_start']}..{payload['last_bar_at']}",
                published_at=last_ts,
                note=f"{len(bars)} closed bars; timezone-aware session and ADR context",
            )
        ]
        return agent_message(
            agent=AgentName.SESSION,
            version=AGENT_VERSION,
            ctx=ctx,
            status=AgentStatus.OK,
            confidence=round(confidence, 4),
            horizon="intraday" if ctx.timeframe != "1d" else "days",
            payload={
                **payload,
                "strategy_candidates": strategy_candidates,
                "directional_vote_input": False,
                "confidence_semantics": "feature_completeness_only",
            },
            evidence=evidence,
            rationale=f"active_sessions={','.join(payload['active_sessions']) or 'none'}; adr_samples={adr_samples}",
            model_ref="session_engine:1.3.0",
        )
