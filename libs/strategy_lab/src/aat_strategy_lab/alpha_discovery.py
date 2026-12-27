"""Alpha discovery: hypothesis generation, compositional candidate building,
and automated experiments.

All computations are causal (no look-ahead). Produces candidate strategies
as structured specs that can be fed into the research cycle.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any

from aat_strategy_lab.blocks import ALLOWED_FAMILIES, FAMILY_TO_TEMPLATE, PARAM_RANGES
from aat_strategy_lab.generator import StrategySpec, validate_params


@dataclass(frozen=True)
class AlphaHypothesis:
    hypothesis_id: str
    family: str
    rationale: str
    evidence: dict[str, Any] = field(default_factory=dict)
    score: float = 0.0


@dataclass(frozen=True)
class AlphaCandidate:
    candidate_id: str
    spec: StrategySpec
    hypothesis: AlphaHypothesis
    params: dict[str, Any]
    composite_blocks: list[str] = field(default_factory=list)


def generate_hypotheses(
    stats: dict[str, Any],
    price_behavior: dict[str, Any] | None = None,
    regime: str = "unknown",
) -> list[AlphaHypothesis]:
    """Generate alpha hypotheses from dataset statistics and market context."""
    hypotheses: list[AlphaHypothesis] = []
    avg_ret = stats.get("avg_total_return", 0.0)
    avg_vol = stats.get("avg_volatility", 0.0)
    avg_trend = stats.get("avg_trend_fraction", 0.5)

    # Trend hypothesis
    if avg_trend > 0.55 and avg_ret > 0.0:
        hypotheses.append(
            AlphaHypothesis(
                hypothesis_id=f"trend_{hashlib.sha256(str(stats).encode()).hexdigest()[:8]}",
                family="trend_following",
                rationale="Sustained uptrend with positive returns suggests trend-following alpha",
                evidence={"avg_trend": avg_trend, "avg_ret": avg_ret},
                score=min(1.0, avg_trend),
            )
        )
    # Mean reversion hypothesis
    if avg_vol > 0.02 and abs(avg_ret) < 0.03:
        hypotheses.append(
            AlphaHypothesis(
                hypothesis_id=f"meanrev_{hashlib.sha256(str(stats).encode()).hexdigest()[:8]}",
                family="mean_reversion",
                rationale="High volatility with flat returns suggests mean-reversion alpha",
                evidence={"avg_vol": avg_vol, "avg_ret": avg_ret},
                score=min(1.0, avg_vol * 10),
            )
        )
    # Breakout hypothesis
    if price_behavior and price_behavior.get("breakout", {}).get("breakout") != "none":
        hypotheses.append(
            AlphaHypothesis(
                hypothesis_id=f"breakout_{hashlib.sha256(str(stats).encode()).hexdigest()[:8]}",
                family="breakout",
                rationale="Recent breakout detected suggests breakout alpha",
                evidence={"breakout": price_behavior.get("breakout")},
                score=0.7,
            )
        )
    # Session/liquidity hypothesis
    if regime in ("high_volatility", "bull", "bear"):
        hypotheses.append(
            AlphaHypothesis(
                hypothesis_id=f"session_{hashlib.sha256(str(stats).encode()).hexdigest()[:8]}",
                family="session_adr",
                rationale=f"Regime {regime} favors session-based alpha",
                evidence={"regime": regime},
                score=0.6,
            )
        )
    # Price action hypothesis
    hypotheses.append(
        AlphaHypothesis(
            hypothesis_id=f"priceaction_{hashlib.sha256(str(stats).encode()).hexdigest()[:8]}",
            family="price_action",
            rationale="Price action patterns as fallback alpha source",
            evidence={"stats": stats},
            score=0.5,
        )
    )
    # Sort by score descending
    hypotheses.sort(key=lambda h: h.score, reverse=True)
    return hypotheses


def compose_candidate(
    hypothesis: AlphaHypothesis,
    asset_class: str,
    params_override: dict[str, Any] | None = None,
) -> AlphaCandidate:
    """Build an alpha candidate from a hypothesis by composing strategy blocks."""
    family = hypothesis.family
    if family not in ALLOWED_FAMILIES:
        family = "ema_cross"
    template = FAMILY_TO_TEMPLATE.get(family, "ema_cross")
    defaults = {k: v["default"] for k, v in PARAM_RANGES[template].items()}
    merged = dict(defaults)
    if params_override:
        for k, v in params_override.items():
            if k in merged:
                merged[k] = v
    try:
        merged = validate_params(template, merged)
    except ValueError:
        merged = defaults
    spec = StrategySpec(
        name=f"alpha_{hypothesis.family}_{asset_class}",
        family=family,
        asset_class=asset_class,
        template=template,
        params=merged,
        rationale=hypothesis.rationale,
    )
    candidate_id = hashlib.sha256(
        json.dumps({"hyp": hypothesis.hypothesis_id, "spec": spec.name}, sort_keys=True).encode()
    ).hexdigest()[:12]
    return AlphaCandidate(
        candidate_id=candidate_id,
        spec=spec,
        hypothesis=hypothesis,
        params=merged,
        composite_blocks=[family],
    )


def compose_composite_candidate(
    hypotheses: list[AlphaHypothesis],
    asset_class: str,
    primary_family: str | None = None,
) -> AlphaCandidate:
    """Compose a composite candidate from multiple hypotheses."""
    if not hypotheses:
        hyp = AlphaHypothesis(
            hypothesis_id="default",
            family="trend_following",
            rationale="Default trend-following",
        )
        hypotheses = [hyp]
    if primary_family is None:
        primary_family = hypotheses[0].family
    if primary_family not in ALLOWED_FAMILIES:
        primary_family = "trend_following"
    template = FAMILY_TO_TEMPLATE[primary_family]
    defaults = {k: v["default"] for k, v in PARAM_RANGES[template].items()}
    spec = StrategySpec(
        name=f"composite_{primary_family}_{asset_class}",
        family=primary_family,
        asset_class=asset_class,
        template=template,
        params=defaults,
        rationale=f"Composite from {len(hypotheses)} hypotheses",
    )
    candidate_id = hashlib.sha256(
        json.dumps({"hyps": [h.hypothesis_id for h in hypotheses]}, sort_keys=True).encode()
    ).hexdigest()[:12]
    return AlphaCandidate(
        candidate_id=candidate_id,
        spec=spec,
        hypothesis=hypotheses[0],
        params=defaults,
        composite_blocks=[h.family for h in hypotheses],
    )


def automated_experiment(
    candidate: AlphaCandidate,
    bars_by_symbol: dict[str, list[Any]],
    cost_model: Any,
    *,
    initial_equity: float = 10000.0,
) -> dict[str, Any]:
    """Run an automated backtest experiment on a candidate."""
    from aat_strategy_lab.engine import run_backtest

    source = None
    try:
        from aat_strategy_lab.generator import generate_strategy_code

        source = generate_strategy_code(candidate.spec)
    except Exception as exc:
        return {"candidate_id": candidate.candidate_id, "error": str(exc), "passed": False}
    result = run_backtest(
        bars_by_symbol,
        source,
        candidate.params,
        cost_model,
        initial_equity=initial_equity,
    )
    metrics = result.metrics
    expectancy = float(metrics.get("expectancy", 0.0))
    win_rate = float(metrics.get("win_rate", 0.0))
    sharpe = float(metrics.get("sharpe", 0.0))
    max_dd = float(metrics.get("max_drawdown", 1.0))
    profit_factor = float(metrics.get("profit_factor", 0.0))
    trade_count = len(result.trades)
    # Multi-gate acceptance (not just expectancy + win rate)
    passed = (
        expectancy > 0
        and win_rate > 0.35
        and sharpe > 0
        and max_dd < 0.5
        and trade_count >= 10
        and profit_factor > 1.0
    )
    return {
        "candidate_id": candidate.candidate_id,
        "family": candidate.spec.family,
        "metrics": metrics,
        "passed": passed,
        "trade_count": trade_count,
    }


def rank_candidates(
    experiments: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Rank candidates by a composite score."""
    scored: list[tuple[float, dict[str, Any]]] = []
    for exp in experiments:
        if not exp.get("passed", False):
            scored.append((0.0, exp))
            continue
        metrics = exp.get("metrics", {})
        expectancy = float(metrics.get("expectancy", 0.0))
        sharpe = float(metrics.get("sharpe", 0.0))
        win_rate = float(metrics.get("win_rate", 0.0))
        score = expectancy * 0.4 + sharpe * 0.3 + win_rate * 0.3
        scored.append((score, exp))
    scored.sort(key=lambda x: x[0], reverse=True)
    return [s[1] for s in scored]
