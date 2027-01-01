"""Sentiment agent: importance-weighted news sentiment in [-1, 1] for one instrument.

Reads analyzed news visible at `ctx.as_of` in the last 7 days. `score` is the
trust x importance weighted mean sentiment, `dispersion` the weighted standard
deviation, `sources` the distinct news sources and `anomaly` is true when
|score| >= 0.5 or dispersion >= 0.6. No LLM, no side effects; degrades when no
analyzed news is visible.
"""

from __future__ import annotations

import math
from datetime import timedelta

from aat_core.config.constants import AgentName, AgentStatus
from aat_core.contracts.agent import AgentMessage, EvidenceRef, SentimentPayload

from aat_intel.agents.base import AgentContext, agent_message, degraded_message

AGENT_VERSION = "1.1.0"
MODEL_REF = "sentiment_lexicon:v1.1"
WINDOW_DAYS = 7
ANOMALY_SCORE = 0.5
ANOMALY_DISPERSION = 0.6


class SentimentAgent:
    name = AgentName.SENTIMENT.value
    version = AGENT_VERSION

    def __call__(self, ctx: AgentContext) -> AgentMessage:
        if ctx.gateway is None:
            return degraded_message(
                agent=AgentName.SENTIMENT, version=AGENT_VERSION, ctx=ctx, reason="no data source"
            )
        if not ctx.symbol:
            return degraded_message(
                agent=AgentName.SENTIMENT,
                version=AGENT_VERSION,
                ctx=ctx,
                reason="instrument symbol is not set",
            )
        since = ctx.as_of - timedelta(days=WINDOW_DAYS)
        records = ctx.gateway.get_news(as_of=ctx.as_of, symbol=ctx.symbol, since=since)
        scored = [r for r in records if r.sentiment is not None and r.importance is not None]
        if not scored:
            return degraded_message(
                agent=AgentName.SENTIMENT,
                version=AGENT_VERSION,
                ctx=ctx,
                reason="no analyzed news visible at as_of",
            )
        weighted = [(r.importance or 0.0) * r.trust_score for r in scored]
        total_w = sum(weighted)
        if total_w <= 0:
            total_w = float(len(scored))
            weighted = [1.0 for _ in scored]
        score = sum(w * float(r.sentiment or 0.0) for w, r in zip(weighted, scored, strict=True)) / total_w
        variance = (
            sum(w * (float(r.sentiment or 0.0) - score) ** 2 for w, r in zip(weighted, scored, strict=True))
            / total_w
        )
        dispersion = math.sqrt(max(0.0, variance))
        score = round(max(-1.0, min(1.0, score)), 4)
        dispersion = round(dispersion, 4)
        sources = sorted(
            {
                source
                for record in scored
                for source in [
                    record.source,
                    *[
                        str(observation["source"])
                        for observation in record.provider_metadata.get("provider_observations", [])
                        if isinstance(observation, dict) and observation.get("source")
                    ],
                ]
            }
        )
        anomaly = abs(score) >= ANOMALY_SCORE or dispersion >= ANOMALY_DISPERSION
        coverage = min(1.0, len(scored) / 10.0)
        confidence = round(0.2 + 0.6 * coverage, 4)
        model_scores = [r.sentiment_confidence for r in scored if r.sentiment_confidence is not None]
        model_confidence = round(sum(model_scores) / len(model_scores), 4) if model_scores else None
        model_coverage = round(len(model_scores) / len(scored), 4)
        payload = SentimentPayload(
            score=score,
            dispersion=dispersion,
            sources=sources,
            anomaly=anomaly,
            model_confidence=model_confidence,
            model_coverage=model_coverage,
        )
        evidence = [
            EvidenceRef(
                kind="news",
                ref=r.news_id,
                published_at=r.published_at,
                note=(
                    r.source
                    + "; "
                    + ", ".join(
                        str(observation.get("provider_item_id"))
                        for observation in r.provider_metadata.get("provider_observations", [])
                        if isinstance(observation, dict) and observation.get("provider_item_id")
                    )
                )[:200],
            )
            for r in scored[:10]
        ]
        return agent_message(
            agent=AgentName.SENTIMENT,
            version=AGENT_VERSION,
            ctx=ctx,
            status=AgentStatus.OK,
            confidence=confidence,
            horizon="days",
            payload=payload.model_dump(mode="json"),
            evidence=evidence,
            rationale=f"score={score:.2f} dispersion={dispersion:.2f} from {len(scored)} news items",
            model_ref=MODEL_REF,
        )
