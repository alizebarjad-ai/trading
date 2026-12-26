"""FastAPI application factory for the Command Center API (docs/03 §2.1)."""

from datetime import UTC, datetime
from typing import Annotated

from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse

from aat_api.repository import (
    CommandCenterRepository,
    RepositoryUnavailable,
    SqlCommandCenterRepository,
    make_engine,
)
from aat_api.schemas import (
    AuditStatusOut,
    DatabaseStatusOut,
    MarketOut,
    OverviewOut,
    PortfolioCountsOut,
    ServiceStatusOut,
    StatusOut,
)
from aat_api.settings import Settings, get_settings

API_PREFIX = "/api/v1"


def get_repository(request: Request) -> CommandCenterRepository:
    repository: CommandCenterRepository = request.app.state.repository
    return repository


def create_app(
    settings: Settings | None = None,
    repository: CommandCenterRepository | None = None,
) -> FastAPI:
    app = FastAPI(title="AAT Command Center API", version="0.1.0")
    app.state.settings = settings or get_settings()
    app.state.repository = repository or SqlCommandCenterRepository(
        make_engine(app.state.settings.database_url)
    )

    @app.exception_handler(RepositoryUnavailable)
    async def _repo_unavailable(request: Request, exc: RepositoryUnavailable) -> JSONResponse:
        return JSONResponse(
            status_code=503,
            media_type="application/problem+json",
            content={
                "type": "https://aat.local/errors/repository-unavailable",
                "title": "Database unavailable",
                "status": 503,
                "detail": str(exc),
            },
        )

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get(f"{API_PREFIX}/status", response_model=StatusOut)
    def status(request: Request, r: Annotated[CommandCenterRepository, Depends(get_repository)]) -> StatusOut:
        cfg: Settings = request.app.state.settings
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
            environment=cfg.aat_env,
            api_version=cfg.api_version,
            as_of=datetime.now(UTC),
            services=services,
            database=DatabaseStatusOut(reachable=reachable, schema_revision=revision),
            audit=AuditStatusOut(head_seq=head_seq, head_hash=head_hash, chain_verified=chain_verified),
            kill_switch=None,
        )

    @app.get(f"{API_PREFIX}/overview", response_model=OverviewOut)
    def overview(
        request: Request, r: Annotated[CommandCenterRepository, Depends(get_repository)]
    ) -> OverviewOut:
        cfg: Settings = request.app.state.settings
        markets = {
            asset_class: MarketOut(instruments=info["instruments"], latest_bar_at=info["latest_bar_at"])
            for asset_class, info in r.market_summary().items()
        }
        counts = r.portfolio_counts()
        return OverviewOut(
            environment=cfg.aat_env,
            as_of=datetime.now(UTC),
            markets=markets,
            investors=r.investor_count(),
            portfolios=PortfolioCountsOut(
                total=counts["total"],
                active=counts["active"],
                by_status=counts.get("by_status", {}),
            ),
            unavailable=["active_strategies", "open_positions", "risk_status"],
        )

    return app
