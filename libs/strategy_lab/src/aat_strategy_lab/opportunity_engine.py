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
    valuation_currency: str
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


def _finite_number(value: Any, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise ValueError(f"{field} must be a finite number")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{field} must be a finite number")
    return result


def _unit_interval(value: Any, field: str) -> float:
    result = _finite_number(value, field)
    if not 0.0 <= result <= 1.0:
        raise ValueError(f"{field} must be between 0 and 1")
    return result


def compute_expected_value(
    probability: float,
    payoff: float,
    expected_loss: float | None = None,
    cost: float | None = None,
) -> float:
    """Net EV in one explicitly shared valuation unit; missing economics fail closed."""
    if any(value is None for value in (probability, payoff, expected_loss, cost)):
        raise ValueError("probability, payoff, expected_loss and cost must be finite and explicit")
    probability = _unit_interval(probability, "probability")
    payoff = _finite_number(payoff, "payoff")
    expected_loss = _finite_number(expected_loss, "expected_loss")
    cost = _finite_number(cost, "cost")
    if payoff <= 0.0 or expected_loss <= 0.0:
        raise ValueError("payoff and expected_loss must be positive")
    if cost < 0.0:
        raise ValueError("cost cannot be negative")
    ev = probability * payoff - (1.0 - probability) * expected_loss - cost
    if not math.isfinite(ev):
        raise ValueError("expected value must be finite")
    return round(ev, 6)


def compute_uncertainty(
    probabilities: list[float],
    model_agreement: float = 1.0,
) -> float:
    """Uncertainty from probability dispersion and model agreement."""
    if not probabilities:
        return 1.0
    agreement = _unit_interval(model_agreement, "model_agreement")
    p = [_unit_interval(value, "probability") for value in probabilities]
    # Entropy of probability distribution
    p = [max(1e-9, min(1.0 - 1e-9, x)) for x in p]
    entropy = -sum(pi * math.log(pi) for pi in p if pi > 0)
    max_entropy = math.log(len(p)) if len(p) > 1 else 1.0
    norm_entropy = entropy / max(max_entropy, 1e-9)
    # Lower model agreement -> higher uncertainty
    uncertainty = 0.5 * norm_entropy + 0.5 * (1.0 - agreement)
    return round(min(1.0, max(0.0, uncertainty)), 6)


def score_opportunity(opp: Opportunity) -> float:
    """Composite score for ranking: EV * confidence / (1 + uncertainty)."""
    expected_value = _finite_number(opp.expected_value, "expected_value")
    expected_risk = _finite_number(opp.expected_risk, "expected_risk")
    confidence = _unit_interval(opp.confidence, "confidence")
    uncertainty = _unit_interval(opp.uncertainty, "uncertainty")
    if expected_risk <= 0:
        return 0.0
    score = (expected_value / expected_risk) * confidence / (1.0 + uncertainty)
    if not math.isfinite(score):
        raise ValueError("opportunity score must be finite")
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
    """Filter opportunities by validated, finite thresholds and economics."""
    min_confidence = _unit_interval(min_confidence, "min_confidence")
    max_uncertainty = _unit_interval(max_uncertainty, "max_uncertainty")
    min_ev = _finite_number(min_ev, "min_ev")
    result: list[Opportunity] = []
    for o in opportunities:
        # Invalid values must never pass a filter through NaN comparison semantics.
        confidence = _unit_interval(o.confidence, "confidence")
        uncertainty = _unit_interval(o.uncertainty, "uncertainty")
        expected_value = _finite_number(o.expected_value, "expected_value")
        if o.expected_risk <= 0:
            continue
        _finite_number(o.expected_risk, "expected_risk")
        if confidence < min_confidence:
            continue
        if expected_value < min_ev:
            continue
        if uncertainty > max_uncertainty:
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
    exploration_rate = _unit_interval(exploration_rate, "exploration_rate")
    if not isinstance(context, dict):
        raise ValueError("context must be a JSON-serializable mapping")
    import random

    if seed is None:
        context_bytes = json.dumps(context, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode(
            "utf-8"
        )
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
    cost: float | None = None,
    expected_loss: float | None = None,
    valuation_currency: str = "",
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
    if not isinstance(instrument, str) or not instrument.strip() or direction not in {"long", "short"}:
        raise ValueError("instrument and a valid long/short direction are required")
    if not valuation_currency.strip():
        raise ValueError("valuation_currency is required for comparable monetary economics")
    if stop_loss is None or take_profit is None:
        raise ValueError("explicit stop_loss and take_profit are required")
    stop_loss = _finite_number(stop_loss, "stop_loss")
    take_profit = _finite_number(take_profit, "take_profit")
    if stop_loss <= 0 or take_profit <= 0:
        raise ValueError("stop_loss and take_profit must be positive")
    if direction == "long" and take_profit <= stop_loss:
        raise ValueError("long opportunities require take_profit above stop_loss")
    if direction == "short" and take_profit >= stop_loss:
        raise ValueError("short opportunities require take_profit below stop_loss")
    confidence = _unit_interval(confidence, "confidence")
    model_agreement = _unit_interval(model_agreement, "model_agreement")
    if invalidation_level is not None:
        invalidation_level = _finite_number(invalidation_level, "invalidation_level")
        if invalidation_level <= 0:
            raise ValueError("invalidation_level must be positive")
    probability = _unit_interval(probability, "probability")
    payoff = _finite_number(payoff, "payoff")
    expected_loss_value = _finite_number(expected_loss, "expected_loss")
    cost_value = _finite_number(cost, "cost")
    ev = compute_expected_value(probability, payoff, expected_loss_value, cost_value)
    expected_loss = expected_loss_value
    cost = cost_value
    risk = expected_loss
    uncertainty = compute_uncertainty([probability, 1.0 - probability], model_agreement)
    identity = {
        "instrument": instrument,
        "direction": direction,
        "probability": round(probability, 6),
        "payoff": round(payoff, 8),
        "expected_loss": round(expected_loss, 8),
        "cost": round(cost, 8),
        "valuation_currency": valuation_currency.strip().upper(),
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
    identity_bytes = json.dumps(identity, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode(
        "utf-8"
    )
    opp_id = hashlib.sha256(identity_bytes).hexdigest()[:24]
    opp = Opportunity(
        opportunity_id=opp_id,
        instrument=instrument,
        direction=direction,
        probability=round(probability, 6),
        expected_value=ev,
        expected_risk=round(risk, 6),
        valuation_currency=valuation_currency.strip().upper(),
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
