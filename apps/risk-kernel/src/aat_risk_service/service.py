"""Internal API application factory for the Risk Kernel (docs/03 §3, docs/06)."""

from __future__ import annotations

import hmac
from collections.abc import Callable
from datetime import UTC, datetime
from decimal import Decimal
from typing import Annotated, Any
from uuid import UUID

from aat_core.config.constants import IntentType
from aat_core.contracts.risk import RiskCheckResult, RiskDecision, TradeIntent, trade_intent_hash
from aat_core.contracts.signing import verify_decision
from aat_risk.context_loader import ContextUnavailable, load_risk_context
from aat_risk.kernel import evaluate, evaluate_decision
from aat_risk.policy import RiskPolicy
from aat_risk.store import (
    KillSwitchError,
    emergency_halt,
    load_decision,
    load_policy,
    persist_decision,
    report_connectivity,
    reserve_risk,
)
from fastapi import Depends, FastAPI, Header, Request
from fastapi.responses import JSONResponse
from sqlalchemy import Engine

from aat_risk_service.schemas import (
    ConnectivityRequest,
    ConnectivityResponse,
    EmergencyHaltRequest,
    EmergencyHaltResponse,
    PortfolioCheckRequest,
    PortfolioCheckResponse,
    TradeIntentDraft,
    VerifySignatureResponse,
)
from aat_risk_service.settings import Settings, get_settings

INTERNAL_PREFIX = "/internal/risk"


class ProblemError(Exception):
    """RFC 7807 problem with a fixed status and type."""

    def __init__(self, *, status: int, kind: str, title: str, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.kind = kind
        self.title = title
        self.detail = detail


def _problem(status: int, kind: str, title: str, detail: str) -> JSONResponse:
    return JSONResponse(
        status_code=status,
        media_type="application/problem+json",
        content={
            "type": f"https://aat.local/errors/{kind}",
            "title": title,
            "status": status,
            "detail": detail,
        },
    )


def _reject(code: str, inputs: dict[str, Any], detail: str | None = None) -> RiskCheckResult:
    return RiskCheckResult(code=code, result="reject", inputs=inputs, detail=detail)


def check_portfolio(
    request: PortfolioCheckRequest, policy: RiskPolicy, *, now: datetime
) -> PortfolioCheckResponse:
    """Deterministic concentration/correlation/leverage check for a proposed allocation."""
    checks: list[RiskCheckResult] = []
    rejected = False
    weights = request.target_weights

    gross = sum(weights.values(), Decimal("0"))
    leverage_cap = Decimal("1") + policy.max_leverage
    if gross > leverage_cap:
        rejected = True
        checks.append(
            _reject(
                "R015",
                {
                    "gross_exposure": str(gross),
                    "cap": str(leverage_cap),
                    "max_leverage": str(policy.max_leverage),
                },
                "R015_LEVERAGE_CAP",
            )
        )
    else:
        checks.append(
            RiskCheckResult(
                code="R015",
                result="pass",
                inputs={"gross_exposure": str(gross), "cap": str(leverage_cap)},
            )
        )

    instrument_cap = policy.max_instrument_concentration_pct / Decimal("100")
    over_instrument = {s: str(w) for s, w in weights.items() if w > instrument_cap}
    if over_instrument:
        rejected = True
        checks.append(
            _reject(
                "R016",
                {"over_instrument": over_instrument, "cap": str(instrument_cap)},
                "R016_INSTRUMENT_CONCENTRATION",
            )
        )
    else:
        checks.append(
            RiskCheckResult(
                code="R016",
                result="pass",
                inputs={
                    "max_weight": str(max(weights.values(), default=Decimal("0"))),
                    "cap": str(instrument_cap),
                },
            )
        )

    family_cap = policy.max_family_concentration_pct / Decimal("100")
    families = request.instrument_families
    if families:
        family_exposure: dict[str, Decimal] = {}
        for symbol, weight in weights.items():
            family = families.get(symbol)
            if family is None:
                continue
            family_exposure[family] = family_exposure.get(family, Decimal("0")) + weight
        over_family = {f: str(w) for f, w in family_exposure.items() if w > family_cap}
        if over_family:
            rejected = True
            checks.append(
                _reject(
                    "R016",
                    {"over_family": over_family, "cap": str(family_cap)},
                    "R016_FAMILY_CONCENTRATION",
                )
            )
        else:
            checks.append(
                RiskCheckResult(
                    code="R016",
                    result="pass",
                    inputs={
                        "family_exposure": {f: str(w) for f, w in family_exposure.items()},
                        "cap": str(family_cap),
                    },
                )
            )

    correlation_cap = policy.max_correlated_exposure_pct / Decimal("100")
    for cluster in request.correlation_clusters:
        exposure = sum((weights.get(symbol, Decimal("0")) for symbol in cluster), Decimal("0"))
        if exposure > correlation_cap:
            rejected = True
            checks.append(
                _reject(
                    "R017",
                    {"cluster": sorted(cluster), "exposure": str(exposure), "cap": str(correlation_cap)},
                    "R017_CORRELATION_CAP",
                )
            )
        else:
            checks.append(
                RiskCheckResult(
                    code="R017",
                    result="pass",
                    inputs={
                        "cluster": sorted(cluster),
                        "exposure": str(exposure),
                        "cap": str(correlation_cap),
                    },
                )
            )

    reasons = [check.code for check in checks if check.result == "reject"]
    return PortfolioCheckResponse(
        portfolio_id=request.portfolio_id,
        policy_id=policy.policy_id,
        verdict="reject" if rejected else "approve",
        reason_codes=reasons,
        checks=checks,
        checked_at=now,
    )


def create_app(
    settings: Settings | None = None,
    *,
    engine: Engine | None = None,
    signing_key: bytes | None = None,
    now_fn: Callable[[], datetime] | None = None,
) -> FastAPI:
    cfg = settings or get_settings()
    if cfg.aat_env != "dev" and cfg.internal_service_token is None:
        raise RuntimeError("INTERNAL_SERVICE_TOKEN is required in paper/live environments")
    if engine is None:
        from aat_core.db.session import make_engine

        engine = make_engine(cfg.database_url)
    key = signing_key if signing_key is not None else cfg.risk_signing_key.get_secret_value().encode("utf-8")
    clock: Callable[[], datetime] = now_fn or (lambda: datetime.now(UTC))

    app = FastAPI(title="AAT Risk Kernel (internal)", version=cfg.service_version)
    app.state.settings = cfg
    app.state.engine = engine
    app.state.signing_key = key
    app.state.now_fn = clock

    @app.exception_handler(ProblemError)
    async def _problem_handler(request: Request, exc: ProblemError) -> JSONResponse:
        return _problem(exc.status, exc.kind, exc.title, exc.detail)

    def require_service_token(
        x_service_token: Annotated[str | None, Header(alias="X-Service-Token")] = None,
    ) -> None:
        expected = cfg.internal_service_token
        if expected is None:
            return
        if x_service_token is None or not hmac.compare_digest(x_service_token, expected.get_secret_value()):
            raise ProblemError(
                status=401,
                kind="unauthorized",
                title="Unauthorized",
                detail="missing or invalid service token",
            )

    Auth = Depends(require_service_token)

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok", "service": cfg.service_name}

    @app.post(
        f"{INTERNAL_PREFIX}/evaluate",
        response_model=RiskDecision,
        dependencies=[Auth],
    )
    def evaluate_endpoint(draft: TradeIntentDraft) -> RiskDecision:
        intent: TradeIntent = draft.intent
        order = draft.order
        if intent.intent_type is not IntentType.ENTRY and not order.reduce_only:
            raise ProblemError(
                status=422,
                kind="exit-requires-reduce-only",
                title="Exit must be reduce-only",
                detail="exit, reduce, and flatten decisions require reduce_only=true",
            )
        if intent.intent_type is IntentType.FLATTEN and order.order_type.value != "market":
            raise ProblemError(
                status=422,
                kind="flatten-market-only",
                title="Flatten must be a market order",
                detail="flatten decisions require order_type=market",
            )
        now = clock()
        from sqlalchemy import text

        # Serialize evaluations per portfolio so concurrent requests cannot both
        # pass a cap that only one of them should consume (docs/06 §4).
        with engine.connect() as lock_conn:
            lock_conn.execute(
                text("SELECT pg_advisory_lock(hashtext(:key))"),
                {"key": str(intent.portfolio_id)},
            )
            try:
                try:
                    policy = load_policy(engine, intent.portfolio_id)
                except LookupError as exc:
                    raise ProblemError(
                        status=503,
                        kind="risk-policy-unavailable",
                        title="Risk policy unavailable",
                        detail=str(exc),
                    ) from exc
                existing = load_decision(engine, intent.idempotency_key)
                if existing is not None:
                    if existing.portfolio_id != intent.portfolio_id:
                        raise ProblemError(
                            status=409,
                            kind="decision-ref-conflict",
                            title="Decision reference conflict",
                            detail="decision_ref is already used by another portfolio",
                        )
                    if existing.intent_hash is None or existing.intent_hash != trade_intent_hash(
                        intent, order
                    ):
                        raise ProblemError(
                            status=409,
                            kind="decision-intent-mismatch",
                            title="Decision intent mismatch",
                            detail="decision_ref is already used by a different trade intent",
                        )
                    return existing
                try:
                    ctx = load_risk_context(engine, intent, now=now, environment=cfg.aat_env)
                except ContextUnavailable as exc:
                    raise ProblemError(
                        status=422,
                        kind="risk-context-unavailable",
                        title="Risk context unavailable",
                        detail=str(exc),
                    ) from exc
                result = evaluate(intent, policy, ctx)
                decision = evaluate_decision(intent, policy, ctx, signing_key=key, order=order)
                persist_decision(
                    engine, decision, halted=result.halted, trading_day=now.astimezone(UTC).date()
                )
                if (
                    intent.intent_type is IntentType.ENTRY
                    and decision.verdict.value != "reject"
                    and decision.approved_quantity is not None
                    and intent.stop_price is not None
                ):
                    reserved_risk = (
                        decision.approved_quantity
                        * abs(intent.entry_ref_price - intent.stop_price)
                        * ctx.instrument.contract_size
                        * ctx.fx_rate_quote_to_base
                    )
                    reserve_risk(
                        engine,
                        portfolio_id=intent.portfolio_id,
                        account_id=intent.account_id,
                        decision_ref=intent.idempotency_key,
                        risk_decision_id=decision.risk_decision_id,
                        instrument_id=intent.instrument_id,
                        quantity=decision.approved_quantity,
                        reserved_risk=reserved_risk,
                        occurred_at=decision.decided_at,
                        reason="risk_approved",
                    )
                return decision
            finally:
                lock_conn.execute(
                    text("SELECT pg_advisory_unlock(hashtext(:key))"),
                    {"key": str(intent.portfolio_id)},
                )

    @app.post(
        f"{INTERNAL_PREFIX}/portfolio-check",
        response_model=PortfolioCheckResponse,
        dependencies=[Auth],
    )
    def portfolio_check_endpoint(request: PortfolioCheckRequest) -> PortfolioCheckResponse:
        now = clock()
        try:
            policy = load_policy(engine, request.portfolio_id)
        except LookupError as exc:
            raise ProblemError(
                status=503, kind="risk-policy-unavailable", title="Risk policy unavailable", detail=str(exc)
            ) from exc
        return check_portfolio(request, policy, now=now)

    @app.post(
        f"{INTERNAL_PREFIX}/emergency-halt",
        response_model=EmergencyHaltResponse,
        dependencies=[Auth],
    )
    def emergency_halt_endpoint(request: EmergencyHaltRequest) -> EmergencyHaltResponse:
        now = clock()
        try:
            outcome = emergency_halt(
                engine,
                scope=request.scope,
                scope_ref=request.scope_ref,
                reason=request.reason,
                actor=request.actor,
                occurred_at=now,
            )
        except KillSwitchError as exc:
            raise ProblemError(
                status=422, kind="kill-switch-invalid", title="Invalid emergency halt", detail=str(exc)
            ) from exc
        return EmergencyHaltResponse(
            kill_switch_id=outcome["kill_switch_id"],
            scope=outcome["scope"],
            scope_ref=outcome["scope_ref"],
            state=outcome["state"],
            reason=outcome["reason"],
            triggered_by=outcome["triggered_by"],
            triggered_at=outcome["triggered_at"],
            halted_portfolios=outcome["halted_portfolios"],
            event_subject="risk.kill_switch.triggered",
        )

    @app.post(
        f"{INTERNAL_PREFIX}/connectivity",
        response_model=ConnectivityResponse,
        dependencies=[Auth],
    )
    def connectivity_endpoint(request: ConnectivityRequest) -> ConnectivityResponse:
        now = clock()
        reported_at = request.reported_at or now
        if reported_at.astimezone(UTC) > now.astimezone(UTC):
            raise ProblemError(
                status=422,
                kind="connectivity-invalid",
                title="Invalid connectivity report",
                detail="reported_at must not be in the future",
            )
        record = report_connectivity(
            engine,
            venue=request.venue,
            connected=request.connected,
            reported_at=reported_at,
            detail=request.detail,
        )
        return ConnectivityResponse(
            venue=record["venue"],
            connected=record["connected"],
            reported_at=record["reported_at"],
            connectivity_ok=record["connected"],
        )

    @app.post(
        f"{INTERNAL_PREFIX}/verify-signature",
        response_model=VerifySignatureResponse,
        dependencies=[Auth],
    )
    def verify_signature_endpoint(decision: RiskDecision) -> VerifySignatureResponse:
        now = clock()
        portfolio_id: UUID = decision.portfolio_id
        try:
            policy = load_policy(engine, portfolio_id)
            max_age_s = policy.max_decision_age_s
        except LookupError:
            max_age_s = 30
        error = verify_decision(decision, key, now=now, max_age_s=max_age_s)
        age_s = (now - decision.decided_at).total_seconds()
        return VerifySignatureResponse(
            valid=error is None,
            error=error,
            risk_decision_id=decision.risk_decision_id,
            age_s=age_s,
            max_age_s=max_age_s,
        )

    return app
