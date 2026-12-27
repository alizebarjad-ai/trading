"""FastAPI application factory for the Command Center public API (docs/03 §2)."""

from __future__ import annotations

import logging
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
from aat_strategy_lab.research import ResearchConfig, run_research_cycle
from aat_strategy_lab.store import activate_paper
from aat_strategy_lab.store import list_strategies as list_strategy_rows
from aat_strategy_lab.store import transition as transition_strategy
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
from aat_api.execution_client import (
    ExecutionClient,
    HttpExecutionClient,
    UnconfiguredExecutionClient,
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


def get_execution_client(request: Request) -> ExecutionClient:
    client: ExecutionClient = request.app.state.execution_client
    return client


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
        principal = decode_token(
            authorization[len("Bearer ") :].strip(),
            configured.api_auth_secret.get_secret_value(),
            now=request.app.state.clock(),
        )
        logging.getLogger("aat.api.audit").info(
            "auth_ok sub=%s roles=%s path=%s", principal.sub, sorted(principal.roles), request.url.path
        )
        return principal
    except AuthError as exc:
        logging.getLogger("aat.api.audit").warning(
            "auth_failed kind=%s path=%s detail=%s", exc.kind, request.url.path, exc.detail
        )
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
    execution_client: ExecutionClient | None = None,
) -> FastAPI:
    cfg = settings or get_settings()
    clock: Callable[[], datetime] = now_fn or (lambda: datetime.now(UTC))
    app = FastAPI(title="AAT Command Center API", version="0.1.0")
    app.state.settings = cfg
    app.state.rate_limit = {"window": 60, "max_requests": 300, "buckets": {}}

    @app.middleware("http")
    async def _rate_limit(request: Request, call_next: Any) -> Any:
        import time

        state = request.app.state.rate_limit
        key = request.client.host if request.client else "unknown"
        now = time.time()
        bucket = state["buckets"].get(key)
        if bucket is None or now - bucket["start"] >= state["window"]:
            bucket = {"start": now, "count": 0}
            state["buckets"][key] = bucket
        bucket["count"] += 1
        if bucket["count"] > state["max_requests"]:
            return JSONResponse(
                status_code=429,
                media_type="application/problem+json",
                content={
                    "type": "https://aat.local/errors/rate-limited",
                    "title": "Too Many Requests",
                    "status": 429,
                    "detail": "rate limit exceeded",
                },
            )
        return await call_next(request)

    if repository is None:
        engine = engine or make_engine(cfg.database_url)
        repository = SqlCommandCenterRepository(engine)
    elif engine is None and isinstance(repository, SqlCommandCenterRepository):
        engine = repository.engine
    app.state.repository = repository
    app.state.engine = engine or make_engine(cfg.database_url)
    app.state.clock = clock
    if execution_client is None:
        if cfg.execution_service_url:
            execution_client = HttpExecutionClient(
                cfg.execution_service_url,
                cfg.execution_service_token.get_secret_value() if cfg.execution_service_token else None,
            )
        else:
            execution_client = UnconfiguredExecutionClient()
    app.state.execution_client = execution_client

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
        open_positions: int | None = 0
        try:
            with db().connect() as conn:
                value = conn.execute(
                    text("SELECT count(*) FROM trading.positions WHERE state <> 'CLOSED'")
                ).scalar()
                open_positions = int(value or 0)
        except Exception:
            open_positions = None
        unavailable = ["active_strategies", "risk_status"]
        if open_positions is None:
            unavailable.append("open_positions")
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
            open_positions=open_positions,
            unavailable=unavailable,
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

    # ---------------- docs/03 §2.7 trading ----------------

    @app.get(f"{API_PREFIX}/orders", response_model=None)
    def orders_list(
        request: Request,
        principal: PrincipalDep,
        state: str | None = None,
        portfolio_id: UUID | None = None,
    ) -> dict[str, Any]:
        _ = principal
        eng = db()
        params: dict[str, Any] = {}
        where = []
        if state:
            where.append("o.state = :state")
            params["state"] = state
        if portfolio_id is not None:
            ensure_can_view_portfolio(principal.bindings, portfolio_id)
            where.append("a.portfolio_id = :pid")
            params["pid"] = str(portfolio_id)
        else:
            # scope by role bindings: restrict to portfolios the principal can view
            allowed = [str(b.scope_portfolio) for b in principal.bindings if b.scope_portfolio]
            if "admin" not in principal.roles and "compliance" not in principal.roles and allowed:
                where.append("a.portfolio_id = ANY(:pids)")
                params["pids"] = allowed
        where_sql = (" WHERE " + " AND ".join(where)) if where else ""
        with eng.connect() as conn:
            order_rows = (
                conn.execute(
                    text(
                        "SELECT o.order_id, o.decision_id, o.account_id, o.venue_order_id, o.symbol, "
                        "o.side, o.order_type, o.quantity, o.filled_quantity, o.limit_price, o.stop_price, "
                        "o.time_in_force, o.reduce_only, o.state, o.state_version, o.sent_at, o.acked_at, "
                        "o.closed_at, a.portfolio_id, d.intent_type, d.idempotency_key "
                        "FROM trading.orders o JOIN core.accounts a ON a.account_id = o.account_id "
                        "JOIN trading.decisions d ON d.decision_id = o.decision_id"
                        + where_sql
                        + " ORDER BY o.sent_at NULLS LAST, o.order_id"
                    ),
                    params,
                )
                .mappings()
                .all()
            )
            items: list[dict[str, Any]] = []
            for row in order_rows:
                order_id = str(row["order_id"])
                events = (
                    conn.execute(
                        text(
                            "SELECT seq, event_type, payload, occurred_at FROM trading.order_events "
                            "WHERE order_id = :oid ORDER BY seq"
                        ),
                        {"oid": order_id},
                    )
                    .mappings()
                    .all()
                )
                item: dict[str, Any] = {
                    k: (
                        str(v)
                        if v is not None and not isinstance(v, (str, int, float, bool, dict, list))
                        else v
                    )
                    for k, v in dict(row).items()
                }
                # normalize UUIDs/dates
                for key in ("order_id", "decision_id", "account_id", "portfolio_id"):
                    if item.get(key) is not None:
                        item[key] = str(item[key])
                for key in ("quantity", "filled_quantity", "limit_price", "stop_price"):
                    if item.get(key) is not None:
                        item[key] = str(item[key])
                for key in ("sent_at", "acked_at", "closed_at"):
                    value = item.get(key)
                    if value is not None:
                        item[key] = value.isoformat() if hasattr(value, "isoformat") else str(value)
                item["events"] = [
                    {
                        "seq": int(e["seq"]),
                        "event_type": str(e["event_type"]),
                        "payload": dict(e["payload"] or {}),
                        "occurred_at": e["occurred_at"].isoformat()
                        if hasattr(e["occurred_at"], "isoformat")
                        else str(e["occurred_at"]),
                    }
                    for e in events
                ]
                items.append(item)
        return {"items": items, "next_cursor": None}

    @app.get(f"{API_PREFIX}/positions", response_model=None)
    def positions_list(principal: PrincipalDep) -> dict[str, Any]:
        eng = db()
        allowed = [str(b.scope_portfolio) for b in principal.bindings if b.scope_portfolio]
        where = ""
        params: dict[str, Any] = {}
        if "admin" not in principal.roles and "compliance" not in principal.roles and allowed:
            where = " WHERE p.portfolio_id = ANY(:pids)"
            params["pids"] = allowed
        with eng.connect() as conn:
            rows = (
                conn.execute(
                    text(
                        "SELECT p.position_id, p.portfolio_id, p.account_id, p.instrument_id, p.strategy_id, "
                        "p.strategy_version, p.side, p.quantity, p.avg_entry_price, p.stop_price, "
                        "p.take_profit_price, p.state, p.opened_at, p.closed_at, p.realized_pnl, "
                        "i.symbol FROM trading.positions p JOIN market_data.instruments i "
                        "ON i.instrument_id = p.instrument_id" + where + " ORDER BY p.opened_at"
                    ),
                    params,
                )
                .mappings()
                .all()
            )
        items: list[dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            for key in ("position_id", "portfolio_id", "account_id", "instrument_id", "strategy_id"):
                if item.get(key) is not None:
                    item[key] = str(item[key])
            for key in ("quantity", "avg_entry_price", "stop_price", "take_profit_price", "realized_pnl"):
                if item.get(key) is not None:
                    item[key] = str(item[key])
            if item.get("opened_at") is not None and hasattr(item["opened_at"], "isoformat"):
                item["opened_at"] = item["opened_at"].isoformat()
            if item.get("closed_at") is not None and hasattr(item["closed_at"], "isoformat"):
                item["closed_at"] = item["closed_at"].isoformat()
            items.append(item)
        return {"items": items}

    @app.get(f"{API_PREFIX}/trades", response_model=None)
    def trades_list(
        principal: PrincipalDep,
        from_: datetime | None = None,
        to: datetime | None = None,
    ) -> dict[str, Any]:
        del from_
        eng = db()
        where = ["p.state = 'CLOSED'"]
        params: dict[str, Any] = {}
        allowed = [str(b.scope_portfolio) for b in principal.bindings if b.scope_portfolio]
        if "admin" not in principal.roles and "compliance" not in principal.roles and allowed:
            where.append("p.portfolio_id = ANY(:pids)")
            params["pids"] = allowed
        if to is not None:
            where.append("p.closed_at <= :to")
            params["to"] = to
        where_sql = " WHERE " + " AND ".join(where)
        with eng.connect() as conn:
            rows = (
                conn.execute(
                    text(
                        "SELECT p.position_id, p.portfolio_id, p.account_id, p.instrument_id, "
                        "p.side, p.quantity, p.avg_entry_price, p.realized_pnl, p.opened_at, p.closed_at, "
                        "i.symbol FROM trading.positions p JOIN market_data.instruments i "
                        "ON i.instrument_id = p.instrument_id" + where_sql + " ORDER BY p.closed_at"
                    ),
                    params,
                )
                .mappings()
                .all()
            )
        items: list[dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            for key in ("position_id", "portfolio_id", "account_id", "instrument_id"):
                if item.get(key) is not None:
                    item[key] = str(item[key])
            for key in ("quantity", "avg_entry_price", "realized_pnl"):
                if item.get(key) is not None:
                    item[key] = str(item[key])
            for key in ("opened_at", "closed_at"):
                if item.get(key) is not None and hasattr(item[key], "isoformat"):
                    item[key] = item[key].isoformat()
            items.append(item)
        return {"items": items}

    @app.post(f"{API_PREFIX}/orders/{{order_id}}/cancel", response_model=None, status_code=202)
    def order_cancel(request: Request, order_id: UUID, principal: PrincipalDep) -> dict[str, Any]:
        _require(principal, frozenset({"trader", "risk_admin", "admin"}))
        client = request.app.state.execution_client
        actor = principal.sub
        try:
            result: dict[str, Any] = client.cancel_order(order_id, actor=actor)
        except RuntimeError as exc:
            raise ProblemError(
                status=503, kind="execution-unavailable", title="Execution unavailable", detail=str(exc)
            ) from exc
        except Exception as exc:  # httpx errors
            raise ProblemError(
                status=502, kind="execution-error", title="Execution error", detail=str(exc)
            ) from exc
        return result

    @app.post(f"{API_PREFIX}/positions/{{position_id}}/flatten", response_model=None, status_code=202)
    def position_flatten(request: Request, position_id: UUID, principal: PrincipalDep) -> dict[str, Any]:
        _require(principal, frozenset({"trader", "risk_admin", "admin"}))
        client = request.app.state.execution_client
        actor = principal.sub
        try:
            result: dict[str, Any] = client.flatten_position(position_id, actor=actor)
        except RuntimeError as exc:
            raise ProblemError(
                status=503, kind="execution-unavailable", title="Execution unavailable", detail=str(exc)
            ) from exc
        except Exception as exc:
            raise ProblemError(
                status=502, kind="execution-error", title="Execution error", detail=str(exc)
            ) from exc
        return result

    # ---------------- docs/03 §2.4 strategy lab ----------------

    @app.get(f"{API_PREFIX}/strategies", response_model=None)
    def strategies_list(principal: PrincipalDep) -> dict[str, Any]:
        _ = principal
        return {"items": list_strategy_rows(db())}

    @app.get(f"{API_PREFIX}/strategies/{{strategy_id}}/versions/{{version}}", response_model=None)
    def strategy_version_detail(strategy_id: UUID, version: int, principal: PrincipalDep) -> dict[str, Any]:
        _ = principal
        eng = db()
        with eng.connect() as conn:
            row = (
                conn.execute(
                    text(
                        "SELECT s.strategy_id, s.name, s.family, s.asset_class, s.origin, s.created_at, "
                        "v.version, v.code_hash, v.entrypoint, v.params_schema, v.manifest, v.status, "
                        "v.parent_version, v.created_by, v.created_at AS version_created_at "
                        "FROM strategy.strategies s JOIN strategy.strategy_versions v "
                        "ON v.strategy_id = s.strategy_id "
                        "WHERE s.strategy_id = :sid AND v.version = :v"
                    ),
                    {"sid": str(strategy_id), "v": version},
                )
                .mappings()
                .first()
            )
        if row is None:
            raise LookupError(f"strategy version not found: {strategy_id}:{version}")
        item = dict(row)
        for key in ("strategy_id",):
            if item.get(key) is not None:
                item[key] = str(item[key])
        for key in ("created_at", "version_created_at"):
            if item.get(key) is not None and hasattr(item[key], "isoformat"):
                item[key] = item[key].isoformat()
        return item

    @app.get(f"{API_PREFIX}/strategies/{{strategy_id}}/versions/{{version}}/backtests", response_model=None)
    def strategy_backtests(strategy_id: UUID, version: int, principal: PrincipalDep) -> dict[str, Any]:
        _ = principal
        eng = db()
        with eng.connect() as conn:
            rows = (
                conn.execute(
                    text(
                        "SELECT run_id, strategy_id, version, universe, timeframes, period_start, period_end, "
                        "data_version, cost_model, params, metrics, equity_curve_ref, is_oos, created_at "
                        "FROM strategy.backtest_runs WHERE strategy_id = :sid AND version = :v "
                        "ORDER BY created_at"
                    ),
                    {"sid": str(strategy_id), "v": version},
                )
                .mappings()
                .all()
            )
        items = []
        for r in rows:
            item = dict(r)
            for key in ("run_id", "strategy_id"):
                if item.get(key) is not None:
                    item[key] = str(item[key])
            for key in ("period_start", "period_end", "created_at"):
                if item.get(key) is not None and hasattr(item[key], "isoformat"):
                    item[key] = item[key].isoformat()
            items.append(item)
        return {"items": items}

    @app.get(f"{API_PREFIX}/strategies/{{strategy_id}}/versions/{{version}}/validations", response_model=None)
    def strategy_validations(strategy_id: UUID, version: int, principal: PrincipalDep) -> dict[str, Any]:
        _ = principal
        eng = db()
        with eng.connect() as conn:
            rows = (
                conn.execute(
                    text(
                        "SELECT report_id, strategy_id, version, kind, input_runs, result, passed, created_at "
                        "FROM strategy.validation_reports WHERE strategy_id = :sid AND version = :v "
                        "ORDER BY created_at"
                    ),
                    {"sid": str(strategy_id), "v": version},
                )
                .mappings()
                .all()
            )
        items = []
        for r in rows:
            item = dict(r)
            for key in ("report_id", "strategy_id"):
                if item.get(key) is not None:
                    item[key] = str(item[key])
            if item.get("created_at") is not None and hasattr(item["created_at"], "isoformat"):
                item["created_at"] = item["created_at"].isoformat()
            if isinstance(item.get("input_runs"), list):
                item["input_runs"] = [str(x) for x in item["input_runs"]]
            items.append(item)
        return {"items": items}

    @app.post(f"{API_PREFIX}/strategies/research-runs", response_model=None, status_code=202)
    def strategy_research_runs(
        request: Request, body: dict[str, Any], principal: PrincipalDep
    ) -> dict[str, Any]:
        _require(principal, frozenset({"trader", "risk_admin", "admin"}))
        symbols = body.get("symbols") or []
        timeframe = str(body.get("timeframe") or "1h")
        as_of_raw = body.get("as_of")
        as_of = datetime.fromisoformat(str(as_of_raw).replace("Z", "+00:00")) if as_of_raw else clock()
        cfg = ResearchConfig(
            symbols=tuple(str(s) for s in symbols),
            timeframe=timeframe,
            as_of=as_of,
            trials=int(body.get("trials") or 20),
            persist=True,
            use_llm=False,
        )
        try:
            result = run_research_cycle(db(), cfg)
        except Exception as exc:
            raise ProblemError(
                status=500, kind="research-run-failed", title="Research run failed", detail=str(exc)
            ) from exc
        return result

    @app.post(
        f"{API_PREFIX}/strategies/{{strategy_id}}/versions/{{version}}/activate",
        response_model=None,
        status_code=202,
    )
    def strategy_activate(
        strategy_id: UUID,
        version: int,
        body: dict[str, Any],
        principal: PrincipalDep,
    ) -> dict[str, Any]:
        _require(principal, frozenset({"trader", "risk_admin", "admin"}))
        second = str(body.get("second_approver") or "")
        if not second or second == principal.sub:
            raise ProblemError(
                status=422,
                kind="activation-invalid",
                title="Invalid activation",
                detail="second_approver must be a distinct actor",
            )
        portfolio_id = str(body.get("portfolio_id") or "")
        if not portfolio_id:
            raise ProblemError(
                status=422,
                kind="activation-invalid",
                title="Invalid activation",
                detail="portfolio_id is required",
            )
        try:
            deployment_id = activate_paper(
                db(),
                strategy_id=str(strategy_id),
                version=version,
                portfolio_id=portfolio_id,
                activated_by=principal.sub,
                second_approver=second,
                params=body.get("params"),
                capital_alloc=body.get("capital_alloc"),
            )
        except Exception as exc:
            raise ProblemError(
                status=422, kind="activation-failed", title="Activation failed", detail=str(exc)
            ) from exc
        return {"deployment_id": deployment_id, "status": "paper"}

    @app.post(
        f"{API_PREFIX}/strategies/{{strategy_id}}/versions/{{version}}/retire",
        response_model=None,
        status_code=202,
    )
    def strategy_retire(
        strategy_id: UUID, version: int, body: dict[str, Any], principal: PrincipalDep
    ) -> dict[str, Any]:
        _require(principal, frozenset({"trader", "risk_admin", "admin"}))
        reason = str(body.get("reason") or "")
        try:
            transition_strategy(
                db(),
                strategy_id=str(strategy_id),
                version=version,
                to_status="retired",
                actor=principal.sub,
            )
        except Exception as exc:
            raise ProblemError(
                status=422, kind="retire-failed", title="Retire failed", detail=str(exc)
            ) from exc
        return {"strategy_id": str(strategy_id), "version": version, "status": "retired", "reason": reason}

    return app


def _iso(value: Any) -> str:
    if isinstance(value, datetime):
        return value.astimezone(UTC).isoformat()
    return str(value)
