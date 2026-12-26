"""FastAPI application factory for the Command Center public API (docs/03 §2)."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from decimal import InvalidOperation
from typing import Annotated, Any
from uuid import UUID, uuid4

from aat_portfolio.domain import AccessDenied, ensure_can_view_portfolio
from aat_portfolio.store import (
    activate_legal,
    list_portfolios,
    portfolio_detail,
)
from aat_risk.policy import RiskPolicy
from aat_risk.status import compute_usage
from aat_risk.store import (
    KillSwitchError,
    active_kill_switches,
    create_policy,
    list_policies,
    load_daily_state,
    load_policy,
    release_kill_switch,
    trigger_kill_switch,
)
from fastapi import Depends, FastAPI, Header, Request
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from sqlalchemy import Engine, text

from aat_api.auth import (
    HALT_ROLES,
    INVESTOR_ROLES,
    LEGAL_ROLES,
    POLICY_ROLES,
    RELEASE_ROLES,
    AuthError,
    Principal,
    decode_token,
)
from aat_api.repository import (
    CommandCenterRepository,
    RepositoryUnavailable,
    SqlCommandCenterRepository,
    make_engine,
)
from aat_api.schemas import (
    AuditStatusOut,
    DatabaseStatusOut,
    InvestorOut,
    InvestorsOut,
    KillSwitchOut,
    KillSwitchReleaseOut,
    KillSwitchReleaseRequest,
    KillSwitchRequest,
    LegalActivationOut,
    LegalActivationRequest,
    MarketOut,
    OverviewOut,
    PortfolioCountsOut,
    PortfolioDetailOut,
    PortfolioListOut,
    PortfolioOut,
    PositionsOut,
    RiskPoliciesOut,
    RiskPolicyCreateOut,
    RiskPolicyCreateRequest,
    RiskPolicyOut,
    RiskStatusOut,
    RiskUsageOut,
    ServiceStatusOut,
    StatusOut,
)
from aat_api.settings import Settings, get_settings

API_PREFIX = "/api/v1"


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


def get_repository(request: Request) -> CommandCenterRepository:
    repository: CommandCenterRepository = request.app.state.repository
    return repository


def get_principal(
    request: Request,
    authorization: Annotated[str | None, Header()] = None,
) -> Principal:
    configured: Settings = request.app.state.settings
    if configured.api_auth_secret is None:
        raise ProblemError(
            status=503,
            kind="auth-not-configured",
            title="Authentication not configured",
            detail="API_AUTH_SECRET is required for protected endpoints",
        )
    if authorization is None or not authorization.startswith("Bearer "):
        raise ProblemError(
            status=401, kind="unauthorized", title="Unauthorized", detail="missing bearer token"
        )
    try:
        return decode_token(
            authorization[len("Bearer ") :].strip(),
            configured.api_auth_secret.get_secret_value(),
            now=request.app.state.clock(),
        )
    except AuthError as exc:
        raise ProblemError(status=exc.status, kind=exc.kind, title="Unauthorized", detail=exc.detail) from exc


PrincipalDep = Annotated[Principal, Depends(get_principal)]


def _require(principal: Principal, allowed: frozenset[str]) -> None:
    if not principal.has_role(allowed):
        raise ProblemError(
            status=403,
            kind="forbidden",
            title="Forbidden",
            detail="the authenticated actor has no role allowed for this operation",
        )


def _portfolio_out(p: Any) -> PortfolioOut:
    return PortfolioOut(
        portfolio_id=p.portfolio_id,
        investor_id=p.investor_id,
        name=p.name,
        base_currency=p.base_currency,
        mode=p.mode,
        status=p.status,
    )


def _policy_out(item: dict[str, Any]) -> RiskPolicyOut:
    return RiskPolicyOut(
        policy_id=item["policy_id"],
        portfolio_id=item["portfolio_id"],
        version=item["version"],
        effective_from=item["effective_from"],
        params=item["params"],
        approved_by=item["approved_by"],
        created_at=item["created_at"],
    )


def create_app(
    settings: Settings | None = None,
    repository: CommandCenterRepository | None = None,
    *,
    engine: Engine | None = None,
    now_fn: Callable[[], datetime] | None = None,
) -> FastAPI:
    cfg = settings or get_settings()
    clock: Callable[[], datetime] = now_fn or (lambda: datetime.now(UTC))
    app = FastAPI(title="AAT Command Center API", version="0.1.0")
    app.state.settings = cfg
    if repository is None:
        engine = engine or make_engine(cfg.database_url)
        repository = SqlCommandCenterRepository(engine)
    elif engine is None and isinstance(repository, SqlCommandCenterRepository):
        engine = repository.engine
    app.state.repository = repository
    app.state.engine = engine or make_engine(cfg.database_url)
    app.state.clock = clock

    @app.exception_handler(RepositoryUnavailable)
    async def _repo_unavailable(request: Request, exc: RepositoryUnavailable) -> JSONResponse:
        return _problem(503, "repository-unavailable", "Database unavailable", str(exc))

    @app.exception_handler(ProblemError)
    async def _problem_handler(request: Request, exc: ProblemError) -> JSONResponse:
        return _problem(exc.status, exc.kind, exc.title, exc.detail)

    @app.exception_handler(AccessDenied)
    async def _access_denied(request: Request, exc: AccessDenied) -> JSONResponse:
        return _problem(403, "forbidden", "Forbidden", str(exc))

    @app.exception_handler(LookupError)
    async def _not_found(request: Request, exc: LookupError) -> JSONResponse:
        return _problem(404, "not-found", "Not found", str(exc))

    def db() -> Engine:
        eng: Engine = app.state.engine
        return eng

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get(f"{API_PREFIX}/status", response_model=StatusOut)
    def status(request: Request, r: Annotated[CommandCenterRepository, Depends(get_repository)]) -> StatusOut:
        cfg_now: Settings = request.app.state.settings
        reachable = r.ping()
        chain_verified: bool | None = None
        if reachable:
            revision = r.schema_revision()
            head_seq, head_hash = r.audit_head()
            verification = r.audit_verification()
            if verification is not None:
                chain_verified = (
                    verification.ok
                    and head_seq is not None
                    and verification.to_seq == head_seq
                    and verification.to_hash == head_hash
                )
            services = [
                ServiceStatusOut(
                    service=s.service,
                    state=s.state,
                    instance=s.instance,
                    version=s.version,
                    last_heartbeat_at=s.last_heartbeat_at,
                    detail=s.detail,
                )
                for s in r.service_heartbeats()
            ]
        else:
            revision = None
            head_seq, head_hash = None, None
            services = []
        return StatusOut(
            environment=cfg_now.aat_env,
            api_version=cfg_now.api_version,
            as_of=clock(),
            services=services,
            database=DatabaseStatusOut(reachable=reachable, schema_revision=revision),
            audit=AuditStatusOut(head_seq=head_seq, head_hash=head_hash, chain_verified=chain_verified),
            kill_switch=None,
        )

    @app.get(f"{API_PREFIX}/overview", response_model=OverviewOut)
    def overview(
        request: Request, r: Annotated[CommandCenterRepository, Depends(get_repository)]
    ) -> OverviewOut:
        cfg_now: Settings = request.app.state.settings
        markets = {
            asset_class: MarketOut(instruments=info["instruments"], latest_bar_at=info["latest_bar_at"])
            for asset_class, info in r.market_summary().items()
        }
        counts = r.portfolio_counts()
        return OverviewOut(
            environment=cfg_now.aat_env,
            as_of=clock(),
            markets=markets,
            investors=r.investor_count(),
            portfolios=PortfolioCountsOut(
                total=counts["total"],
                active=counts["active"],
                by_status=counts.get("by_status", {}),
            ),
            unavailable=["active_strategies", "open_positions", "risk_status"],
        )

    # ---------------- docs/03 §2.5 portfolios and investors ----------------

    @app.get(f"{API_PREFIX}/portfolios", response_model=PortfolioListOut)
    def portfolios(principal: PrincipalDep) -> PortfolioListOut:
        items = list_portfolios(db(), principal.bindings)
        return PortfolioListOut(items=[_portfolio_out(p) for p in items])

    @app.get(f"{API_PREFIX}/portfolios/{{portfolio_id}}", response_model=PortfolioDetailOut)
    def portfolio_get(portfolio_id: UUID, principal: PrincipalDep) -> PortfolioDetailOut:
        detail = portfolio_detail(db(), portfolio_id=portfolio_id, bindings=principal.bindings, now=clock())
        base = _portfolio_out(detail.portfolio)
        return PortfolioDetailOut(
            **base.model_dump(),
            as_of=detail.as_of,
            nav=detail.nav,
            gross_exposure=detail.gross_exposure,
            pnl_daily=detail.pnl_daily,
            pnl_weekly=detail.pnl_weekly,
            pnl_monthly=detail.pnl_monthly,
        )

    @app.get(f"{API_PREFIX}/portfolios/{{portfolio_id}}/positions", response_model=PositionsOut)
    def portfolio_positions(portfolio_id: UUID, principal: PrincipalDep) -> PositionsOut:
        ensure_can_view_portfolio(principal.bindings, portfolio_id)
        eng = db()
        with eng.connect() as conn:
            exists = conn.execute(text("SELECT to_regclass('trading.positions')")).scalar()
            if exists is None:
                return PositionsOut(items=[])
            rows = (
                conn.execute(
                    text(
                        "SELECT position_id, instrument_id, strategy_id, side, quantity, avg_entry_price, "
                        "stop_price, take_profit_price, state, opened_at FROM trading.positions "
                        "WHERE portfolio_id = :pid AND state <> 'CLOSED' ORDER BY opened_at"
                    ),
                    {"pid": str(portfolio_id)},
                )
                .mappings()
                .all()
            )
        items: list[dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            for key in ("position_id", "instrument_id", "strategy_id"):
                item[key] = str(item[key])
            for key in ("quantity", "avg_entry_price", "stop_price", "take_profit_price"):
                item[key] = str(item[key]) if item[key] is not None else None
            if item["opened_at"] is not None:
                item["opened_at"] = item["opened_at"].isoformat()
            items.append(item)
        return PositionsOut(items=items)

    @app.get(f"{API_PREFIX}/investors", response_model=InvestorsOut)
    def investors(principal: PrincipalDep) -> InvestorsOut:
        _require(principal, INVESTOR_ROLES)
        with db().connect() as conn:
            rows = (
                conn.execute(
                    text(
                        "SELECT investor_id, kind, display_name, country, kyc_status, is_active "
                        "FROM core.investors ORDER BY created_at, investor_id"
                    )
                )
                .mappings()
                .all()
            )
        return InvestorsOut(
            items=[
                InvestorOut(
                    investor_id=UUID(str(r["investor_id"])),
                    kind=str(r["kind"]),
                    display_name=str(r["display_name"]),
                    country=str(r["country"]),
                    kyc_status=str(r["kyc_status"]),
                    is_active=bool(r["is_active"]),
                )
                for r in rows
            ]
        )

    @app.post(
        f"{API_PREFIX}/investors/{{investor_id}}/legal-activation",
        response_model=LegalActivationOut,
    )
    def legal_activation(
        investor_id: UUID, body: LegalActivationRequest, principal: PrincipalDep
    ) -> LegalActivationOut:
        _require(principal, LEGAL_ROLES)
        result = activate_legal(
            db(),
            investor_id=investor_id,
            portfolio_id=body.portfolio_id,
            legal_ref=body.legal_ref,
            reason=body.reason,
            actor=principal.sub,
            occurred_at=clock(),
        )
        return LegalActivationOut(**result)

    # ---------------- docs/03 §2.6 risk ----------------

    @app.get(f"{API_PREFIX}/risk/status", response_model=RiskStatusOut)
    def risk_status(portfolio_id: UUID, principal: PrincipalDep) -> RiskStatusOut:
        ensure_can_view_portfolio(principal.bindings, portfolio_id)
        eng = db()
        now = clock()
        policy = load_policy(eng, portfolio_id)
        daily = load_daily_state(eng, portfolio_id, now.astimezone(UTC).date())
        usage = compute_usage(policy, daily)
        policies = list_policies(eng, portfolio_id)
        active_policy_row = next((p for p in policies if p["policy_id"] == policy.policy_id), None)
        if active_policy_row is None:
            raise ProblemError(
                status=503,
                kind="risk-policy-unavailable",
                title="Risk policy unavailable",
                detail="policy row missing",
            )
        with eng.connect() as conn:
            strategy_ids = {
                str(r[0])
                for r in conn.execute(
                    text("SELECT strategy_id FROM strategy.deployments WHERE portfolio_id = :pid"),
                    {"pid": str(portfolio_id)},
                ).all()
            }
        switches: list[dict[str, Any]] = []
        for row in active_kill_switches(eng):
            scope = str(row["scope"])
            scope_ref = str(row["scope_ref"]) if row["scope_ref"] is not None else None
            matches = (
                scope == "global"
                or (scope == "portfolio" and scope_ref == str(portfolio_id))
                or (scope == "strategy" and scope_ref in strategy_ids)
            )
            if not matches:
                continue
            switches.append(
                {
                    "id": int(row["id"]),
                    "scope": scope,
                    "scope_ref": scope_ref,
                    "state": str(row["state"]),
                    "reason": str(row["reason"]),
                    "triggered_by": str(row["triggered_by"]),
                    "triggered_at": _iso(row["triggered_at"]),
                }
            )
        halted = bool(usage.halted) or bool(switches)
        return RiskStatusOut(
            portfolio_id=portfolio_id,
            as_of=now,
            policy=_policy_out(active_policy_row),
            usage=RiskUsageOut(**usage.__dict__),
            halted=halted,
            kill_switches=switches,
        )

    @app.get(f"{API_PREFIX}/risk/policies", response_model=RiskPoliciesOut)
    def risk_policies(portfolio_id: UUID, principal: PrincipalDep) -> RiskPoliciesOut:
        ensure_can_view_portfolio(principal.bindings, portfolio_id)
        return RiskPoliciesOut(items=[_policy_out(p) for p in list_policies(db(), portfolio_id)])

    @app.post(f"{API_PREFIX}/risk/policies", response_model=RiskPolicyCreateOut)
    def risk_policy_create(body: RiskPolicyCreateRequest, principal: PrincipalDep) -> RiskPolicyCreateOut:
        _require(principal, POLICY_ROLES)
        if body.portfolio_id is not None:
            ensure_can_view_portfolio(principal.bindings, body.portfolio_id)
        try:
            # Validate parameters and hard floors before writing a version.
            RiskPolicy.from_params(policy_id=uuid4(), version=1, params=body.params)
        except (ValueError, TypeError, ArithmeticError, InvalidOperation, ValidationError) as exc:
            raise ProblemError(
                status=422, kind="risk-policy-invalid", title="Invalid risk policy", detail=str(exc)
            ) from exc
        try:
            policy_id, version = create_policy(
                db(),
                params=body.params,
                approved_by=principal.sub,
                portfolio_id=body.portfolio_id,
                effective_from=clock(),
                second_approver=body.second_approver,
                reason=body.reason,
            )
        except KillSwitchError as exc:
            raise ProblemError(
                status=422, kind="risk-policy-invalid", title="Invalid risk policy", detail=str(exc)
            ) from exc
        return RiskPolicyCreateOut(policy_id=policy_id, version=version)

    @app.post(f"{API_PREFIX}/risk/kill-switch", response_model=KillSwitchOut)
    def risk_kill_switch(body: KillSwitchRequest, principal: PrincipalDep) -> KillSwitchOut:
        _require(principal, HALT_ROLES)
        if body.scope == "portfolio" and body.scope_ref:
            try:
                scope_uuid = UUID(body.scope_ref)
            except ValueError as exc:
                raise ProblemError(
                    status=422,
                    kind="kill-switch-invalid",
                    title="Invalid kill switch",
                    detail="scope_ref is not a portfolio id",
                ) from exc
            ensure_can_view_portfolio(principal.bindings, scope_uuid)
        now = clock()
        try:
            ks_id = trigger_kill_switch(
                db(),
                scope=body.scope,
                scope_ref=body.scope_ref,
                reason=body.reason,
                triggered_by=principal.sub,
                occurred_at=now,
            )
        except KillSwitchError as exc:
            raise ProblemError(
                status=422, kind="kill-switch-invalid", title="Invalid kill switch", detail=str(exc)
            ) from exc
        return KillSwitchOut(
            kill_switch_id=ks_id,
            scope=body.scope,
            scope_ref=body.scope_ref,
            state="triggered",
            reason=body.reason,
            triggered_by=principal.sub,
            triggered_at=now,
        )

    @app.post(
        f"{API_PREFIX}/risk/kill-switch/{{kill_switch_id}}/release",
        response_model=KillSwitchReleaseOut,
    )
    def risk_kill_switch_release(
        kill_switch_id: int, body: KillSwitchReleaseRequest, principal: PrincipalDep
    ) -> KillSwitchReleaseOut:
        _require(principal, RELEASE_ROLES)
        try:
            release_kill_switch(
                db(),
                kill_switch_id=kill_switch_id,
                released_by=principal.sub,
                second_approver=body.second_approver,
                reason=body.reason,
                occurred_at=clock(),
            )
        except KillSwitchError as exc:
            raise ProblemError(
                status=422, kind="kill-switch-invalid", title="Invalid kill switch", detail=str(exc)
            ) from exc
        return KillSwitchReleaseOut(
            kill_switch_id=kill_switch_id,
            state="released",
            released_by=principal.sub,
            second_approver=body.second_approver,
            reason=body.reason,
        )

    return app


def _iso(value: Any) -> str:
    if isinstance(value, datetime):
        return value.astimezone(UTC).isoformat()
    return str(value)
