"""Signed, deterministic RiskDecision production (docs/06 §1, §9)."""

from __future__ import annotations

from uuid import NAMESPACE_URL, UUID, uuid5

from aat_core.contracts.risk import OrderSpec, RiskDecision, TradeIntent, trade_intent_hash
from aat_core.contracts.signing import sign_decision

from aat_risk.context import RiskContext
from aat_risk.policy import RiskPolicy
from aat_risk.rules import Evaluation, evaluate_rules

_NS = uuid5(NAMESPACE_URL, "https://aat.local/risk-decision")


def decision_id_for(portfolio_id: UUID, decision_ref: str) -> UUID:
    """Deterministic decision id: same portfolio + idempotency key => same id."""
    return uuid5(_NS, f"{portfolio_id}:{decision_ref}")


def evaluate(intent: TradeIntent, policy: RiskPolicy, ctx: RiskContext) -> Evaluation:
    return evaluate_rules(intent, policy, ctx)


def evaluate_decision(
    intent: TradeIntent,
    policy: RiskPolicy,
    ctx: RiskContext,
    *,
    signing_key: bytes,
    order: OrderSpec | None = None,
) -> RiskDecision:
    """Evaluate the rule pipeline and return a signed RiskDecision.

    Same (intent, policy, context) always gives the same decision id, verdict,
    quantity, checks and signature. `decided_at` comes from the injected clock.
    """
    result = evaluate_rules(intent, policy, ctx)
    effective_order = order if order is not None else OrderSpec()
    decision = RiskDecision(
        risk_decision_id=decision_id_for(intent.portfolio_id, intent.idempotency_key),
        decision_ref=intent.idempotency_key,
        intent_hash=trade_intent_hash(intent, effective_order),
        portfolio_id=intent.portfolio_id,
        account_id=intent.account_id,
        mode=intent.mode,
        policy_id=policy.policy_id,
        verdict=result.verdict,
        reason_codes=result.reason_codes,
        approved_quantity=result.approved_quantity,
        checks=result.checks,
        decided_at=ctx.now,
        signature="placeholder",
    )
    return sign_decision(decision, signing_key)
