"""Adaptive opportunity engine: collect signals, compute expected value,
rank opportunities, and decide with confidence/uncertainty.

All computations are causal (no look-ahead). Produces ranked opportunity
lists that can drive paper-trading or shadow evaluation.
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class Opportunity:
    opportunity_id: str
    instrument: str
    direction: str  # long/short
    probability: float
    expected_value: float
    expected_risk: float
    confidence: float
    uncertainty: float
    entry_hypothesis: str
    invalidation_level: float | None = None
    stop_loss: float | None = None
    take_profit: float | None = None
    supporting_evidence: list[str] = field(default_factory=list)
    conflicting_evidence: list[str] = field(default_factory=list)
    model_refs: list[str] = field(default_factory=list)
    expires_at: str = ""
    score: float = 0.0


@dataclass(frozen=True)
class RankedOpportunity:
    opportunity: Opportunity
    rank: int
    composite_score: float


def compute_expected_value(
    probability: float,
    payoff: float,
    cost: float = 0.0,
) -> float:
    """EV = p * payoff - (1-p) * risk - cost."""
    risk = abs(payoff) * 0.5  # simplified risk estimate
    ev = probability * payoff - (1.0 - probability) * risk - cost
    return round(ev, 6)


def compute_uncertainty(
    probabilities: list[float],
    model_agreement: float = 1.0,
) -> float:
    """Uncertainty from probability dispersion and model agreement."""
    if not probabilities:
        return 1.0
    # Entropy of probability distribution
    p = [max(1e-9, min(1.0 - 1e-9, x)) for x in probabilities]
    entropy = -sum(pi * math.log(pi) for pi in p if pi > 0)
    max_entropy = math.log(len(p)) if len(p) > 1 else 1.0
    norm_entropy = entropy / max(max_entropy, 1e-9)
    # Lower model agreement -> higher uncertainty
    uncertainty = 0.5 * norm_entropy + 0.5 * (1.0 - model_agreement)
    return round(min(1.0, max(0.0, uncertainty)), 6)


def score_opportunity(opp: Opportunity) -> float:
    """Composite score for ranking: EV * confidence / (1 + uncertainty)."""
    if opp.expected_risk <= 0:
        return 0.0
    risk_adjusted_ev = opp.expected_value / max(opp.expected_risk, 1e-9)
    score = risk_adjusted_ev * opp.confidence / (1.0 + opp.uncertainty)
    return round(score, 6)


def rank_opportunities(opportunities: list[Opportunity]) -> list[RankedOpportunity]:
    """Rank opportunities by composite score, highest first."""
    scored = [(score_opportunity(o), o) for o in opportunities]
    scored.sort(key=lambda x: x[0], reverse=True)
    result: list[RankedOpportunity] = []
    for rank, (score, opp) in enumerate(scored, start=1):
        result.append(
            RankedOpportunity(
                opportunity=opp,
                rank=rank,
                composite_score=score,
            )
        )
    return result


def filter_opportunities(
    opportunities: list[Opportunity],
    min_confidence: float = 0.3,
    min_ev: float = 0.0,
    max_uncertainty: float = 0.8,
) -> list[Opportunity]:
    """Filter opportunities by minimum thresholds."""
    result: list[Opportunity] = []
    for o in opportunities:
        if o.confidence < min_confidence:
            continue
        if o.expected_value < min_ev:
            continue
        if o.uncertainty > max_uncertainty:
            continue
        result.append(o)
    return result


def contextual_bandit_select(
    opportunities: list[Opportunity],
    context: dict[str, Any],
    exploration_rate: float = 0.1,
    seed: int | None = None,
) -> Opportunity | None:
    """Select an opportunity using epsilon-greedy contextual bandit.

    context: dict with regime, volatility, etc. Must be JSON-serializable.
    seed: optional explicit seed; otherwise a stable SHA-256 seed is derived
        from the canonical context so selection is reproducible across processes.
    """
    if not opportunities:
        return None
    if not 0.0 <= exploration_rate <= 1.0:
        raise ValueError("exploration_rate must be between 0 and 1")
    import random

    if seed is None:
        context_bytes = json.dumps(
            context, sort_keys=True, separators=(",", ":"), ensure_ascii=False
        ).encode("utf-8")
        seed = int.from_bytes(hashlib.sha256(context_bytes).digest()[:8], "big")
    rng = random.Random(seed)
    if rng.random() < exploration_rate:
        # Explore: random selection
        idx = rng.randrange(len(opportunities))
        return opportunities[idx]
    # Exploit: highest score
    best = max(opportunities, key=score_opportunity)
    return best


def build_opportunity(
    instrument: str,
    direction: str,
    probability: float,
    payoff: float,
    cost: float = 0.0,
    confidence: float = 0.5,
    model_agreement: float = 1.0,
    entry_hypothesis: str = "",
    invalidation_level: float | None = None,
    stop_loss: float | None = None,
    take_profit: float | None = None,
    supporting: list[str] | None = None,
    conflicting: list[str] | None = None,
    model_refs: list[str] | None = None,
    expires_at: str = "",
    as_of: str = "",
    decision_ref: str = "",
) -> Opportunity:
    """Build an opportunity with computed EV, risk, uncertainty, and score.

    Pass as_of and/or decision_ref to scope the deterministic ID to a decision
    timestamp or upstream decision. Identical inputs produce the same ID.
    """
    ev = compute_expected_value(probability, payoff, cost)
    risk = abs(payoff) * 0.5
    uncertainty = compute_uncertainty([probability, 1.0 - probability], model_agreement)
    identity = {
        "instrument": instrument,
        "direction": direction,
        "probability": round(probability, 6),
        "payoff": round(payoff, 8),
        "cost": round(cost, 8),
        "confidence": round(confidence, 6),
        "model_agreement": round(model_agreement, 6),
        "entry_hypothesis": entry_hypothesis,
        "invalidation_level": invalidation_level,
        "stop_loss": stop_loss,
        "take_profit": take_profit,
        "supporting": supporting or [],
        "conflicting": conflicting or [],
        "model_refs": model_refs or [],
        "expires_at": expires_at,
        "as_of": as_of,
        "decision_ref": decision_ref,
    }
    identity_bytes = json.dumps(
        identity, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")
    opp_id = hashlib.sha256(identity_bytes).hexdigest()[:24]
    opp = Opportunity(
        opportunity_id=opp_id,
        instrument=instrument,
        direction=direction,
        probability=round(probability, 6),
        expected_value=ev,
        expected_risk=round(risk, 6),
        confidence=round(confidence, 4),
        uncertainty=uncertainty,
        entry_hypothesis=entry_hypothesis,
        invalidation_level=invalidation_level,
        stop_loss=stop_loss,
        take_profit=take_profit,
        supporting_evidence=supporting or [],
        conflicting_evidence=conflicting or [],
        model_refs=model_refs or [],
        expires_at=expires_at,
    )
    # Set score
    return Opportunity(
        **{**opp.__dict__, "score": score_opportunity(opp)},
    )


def opportunity_summary(opportunities: list[Opportunity]) -> dict[str, Any]:
    """Summary of opportunities."""
    if not opportunities:
        return {"count": 0, "avg_ev": 0.0, "avg_confidence": 0.0, "avg_uncertainty": 0.0}
    return {
        "count": len(opportunities),
        "avg_ev": round(sum(o.expected_value for o in opportunities) / len(opportunities), 6),
        "avg_confidence": round(sum(o.confidence for o in opportunities) / len(opportunities), 4),
        "avg_uncertainty": round(sum(o.uncertainty for o in opportunities) / len(opportunities), 4),
        "long_count": sum(1 for o in opportunities if o.direction == "long"),
        "short_count": sum(1 for o in opportunities if o.direction == "short"),
    }
