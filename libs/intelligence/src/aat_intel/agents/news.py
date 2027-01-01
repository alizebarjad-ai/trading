"""News agent: structured events from stored, analyzed news visible at `ctx.as_of`.

Reads `intel.news_items` joined with `intel.news_analysis` through the data
gateway (published_at <= as_of and received_at <= as_of). Each event carries
importance, sentiment, instruments, impact horizon, event class and a
historical analog from Event Impact Learning when `sample_size >= 30`
(otherwise null). A contradiction pair lowers confidence. No LLM, no side effects.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from aat_core.config.constants import AgentName, AgentStatus
from aat_core.contracts.agent import (
    AgentMessage,
    EvidenceRef,
    HistoricalAnalog,
    NewsEvent,
    NewsPayload,
)

from aat_intel.agents.base import AgentContext, agent_message, degraded_message

AGENT_VERSION = "1.1.0"
MODEL_REF = "news_agent:v1.1"
WINDOW_DAYS = 7
MAX_EVENTS = 10
HORIZON_TO_IMPACT = {"intraday": "1h", "days": "1d", "weeks": "5d"}
MIN_SAMPLE = 30


class NewsAgent:
    name = AgentName.NEWS.value
    version = AGENT_VERSION

    def __call__(self, ctx: AgentContext) -> AgentMessage:
        if ctx.gateway is None:
            return degraded_message(
                agent=AgentName.NEWS, version=AGENT_VERSION, ctx=ctx, reason="no data source"
            )
        if not ctx.symbol:
            return degraded_message(
                agent=AgentName.NEWS, version=AGENT_VERSION, ctx=ctx, reason="instrument symbol is not set"
            )
        since = ctx.as_of - timedelta(days=WINDOW_DAYS)
        records = ctx.gateway.get_news(as_of=ctx.as_of, symbol=ctx.symbol, since=since)
        analyzed = [
            r
            for r in records
            if r.importance is not None and r.sentiment is not None and r.event_class is not None
        ]
        if not analyzed:
            return degraded_message(
                agent=AgentName.NEWS,
                version=AGENT_VERSION,
                ctx=ctx,
                reason="no analyzed news visible at as_of",
            )

        events: list[NewsEvent] = []
        contradictions: set[str] = set()
        evidence: list[EvidenceRef] = []
        release_ids: list[str] = []
        for rec in analyzed[:MAX_EVENTS]:
            horizon = rec.impact_horizon if rec.impact_horizon in HORIZON_TO_IMPACT else "days"
            impact = ctx.gateway.get_event_impact(
                event_class=rec.event_class or "general",
                instrument_id=str(ctx.instrument_id),
                horizon=HORIZON_TO_IMPACT[horizon],
                as_of=ctx.as_of,
            )
            analog = None
            if impact is not None and impact.sample_size >= MIN_SAMPLE:
                analog = HistoricalAnalog(
                    mean_return=round(impact.mean_return, 6),
                    hit_rate=round(impact.hit_rate, 4),
                    sample_size=impact.sample_size,
                )
            importance = float(rec.importance or 0.0)
            sentiment_value = float(rec.sentiment or 0.0)
            provider_observations = rec.provider_metadata.get("provider_observations", [])
            provider_sources = [
                str(observation["source"])
                for observation in provider_observations
                if isinstance(observation, dict) and observation.get("source")
            ]
            source_names = sorted({rec.source, *provider_sources})
            source_label = " + ".join(source_names)[:120]
            provider_refs = [
                f"{observation.get('source')}:{observation.get('provider_item_id')}"
                + (
                    f"@{observation.get('provider_version')}"
                    if observation.get("provider_version")
                    else ""
                )
                for observation in provider_observations
                if isinstance(observation, dict) and observation.get("provider_item_id")
            ]
            events.append(
                NewsEvent(
                    news_id=rec.news_id,
                    title=rec.title[:300],
                    source=source_label,
                    importance=round(importance, 3),
                    sentiment=round(sentiment_value, 4),
                    instruments=rec.instruments,
                    impact_horizon=horizon,
                    event_class=rec.event_class or "general",
                    historical_analog=analog,
                    sentiment_confidence=rec.sentiment_confidence,
                )
            )
            contradictions.update(rec.contradictions)
            evidence.append(
                EvidenceRef(
                    kind="news",
                    ref=rec.news_id,
                    published_at=rec.published_at,
                    note=(f"{source_label}; " + ", ".join(provider_refs))[:200],
                )
            )
            release_ids.append(rec.news_id)

        payload = NewsPayload(
            events=events,
            contradictions=sorted(contradictions),
            window_days=WINDOW_DAYS,
        )
        avg_importance = sum(e.importance for e in events) / len(events)
        confidence = min(0.9, max(0.05, 0.2 + 0.6 * avg_importance))
        if contradictions:
            confidence *= 0.8
        horizons = {e.impact_horizon for e in events}
        message_horizon = "weeks" if horizons == {"weeks"} else "days"
        payload_dict: dict[str, Any] = payload.model_dump(mode="json")
        return agent_message(
            agent=AgentName.NEWS,
            version=AGENT_VERSION,
            ctx=ctx,
            status=AgentStatus.OK,
            confidence=round(confidence, 4),
            horizon=message_horizon,
            payload=payload_dict,
            evidence=evidence,
            rationale=(
                f"{len(events)} events from {len({event.source for event in events})} source sets, "
                f"{len(contradictions)} contradictory items, "
                f"avg importance {avg_importance:.2f}"
            )[:500],
            model_ref=MODEL_REF,
        )
