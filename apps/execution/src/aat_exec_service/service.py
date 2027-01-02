"""Internal API application factory for Execution (docs/03 §4, docs/05)."""

from __future__ import annotations

import asyncio
import contextlib
import hmac
import json
from collections.abc import Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Annotated, Any
from urllib.error import HTTPError, URLError
from urllib.request import Request as URLRequest
from urllib.request import urlopen
from uuid import UUID

from aat_core.config.constants import IntentType
from aat_core.contracts.risk import OrderSpec, RiskDecision, TradeIntent
from aat_core.contracts.signing import verify_decision
from aat_exec.adapter import BrokerAdapter
from aat_exec.engine import ExecutionEngine
from aat_exec.errors import ExecutionError
from aat_exec.paper import PaperBrokerAdapter
from fastapi import Depends, FastAPI, Header, Request
from fastapi.responses import JSONResponse
from sqlalchemy import Engine

from aat_exec_service.schemas import (
    CancelAccepted,
    ExecutionHealth,
    FlattenAccepted,
    OrderAccepted,
    OrderSubmission,
    ReconcileResponse,
)
from aat_exec_service.settings import Settings, get_settings

INTERNAL_PREFIX = "/internal/execution"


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


def _execution_problem(exc: ExecutionError) -> ProblemError:
    return ProblemError(
        status=exc.status,
        kind=exc.code.lower().replace("_", "-"),
        title="Execution rejected",
        detail=exc.detail,
    )


def create_app(
    settings: Settings | None = None,
    *,
    engine: Engine | None = None,
    adapter: BrokerAdapter | None = None,
    signing_key: bytes | None = None,
    now_fn: Callable[[], datetime] | None = None,
    enable_scheduler: bool = False,
    reconciliation_interval_s: int = 60,
    risk_decision_provider: Callable[[TradeIntent, OrderSpec, datetime], RiskDecision] | None = None,
) -> FastAPI:
    cfg = settings or get_settings()
    if cfg.aat_env != "dev" and cfg.internal_service_token is None:
        raise RuntimeError("INTERNAL_SERVICE_TOKEN is required in paper/live environments")
    if cfg.aat_env != "dev" and (cfg.risk_kernel_url is None or cfg.risk_kernel_token is None):
        raise RuntimeError(
            "RISK_KERNEL_URL and RISK_KERNEL_SERVICE_TOKEN are required in paper/live environments"
        )
    # Paper is a development-only default. Silently falling back to a simulator
    # in paper/live mode can make an operator believe a real venue is connected.
    if adapter is None and cfg.aat_env != "dev":
        raise RuntimeError(
            "an explicit broker adapter is required in paper/live environments; "
            "refusing to start with the implicit PaperBrokerAdapter"
        )
    broker: BrokerAdapter = adapter if adapter is not None else PaperBrokerAdapter()
    if engine is None:
        from aat_core.db.session import make_engine

        engine = make_engine(cfg.database_url)
    key = signing_key if signing_key is not None else cfg.risk_signing_key.get_secret_value().encode("utf-8")
    clock: Callable[[], datetime] = now_fn or (lambda: datetime.now(UTC))

    def remote_risk_decider(intent: TradeIntent, order: OrderSpec, decided_at: datetime) -> RiskDecision:
        del decided_at
        if not cfg.risk_kernel_url:
            raise ExecutionError(
                "RISK_KERNEL_UNAVAILABLE",
                "RISK_KERNEL_URL is not configured; flatten is fail-closed",
                status=503,
            )
        payload = json.dumps(
            {
                "intent": intent.model_dump(mode="json"),
                "order": order.model_dump(mode="json"),
            },
            separators=(",", ":"),
        ).encode("utf-8")
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if cfg.risk_kernel_token is not None:
            headers["X-Service-Token"] = cfg.risk_kernel_token.get_secret_value()
        request = URLRequest(
            f"{cfg.risk_kernel_url.rstrip('/')}/internal/risk/evaluate",
            data=payload,
            headers=headers,
            method="POST",
        )
        try:
            with urlopen(request, timeout=5) as response:
                body = response.read()
        except HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            raise ExecutionError(
                "RISK_KERNEL_REJECTED",
                f"Risk Kernel returned HTTP {exc.code}: {detail[:1000]}",
                status=422 if 400 <= exc.code < 500 else 503,
            ) from exc
        except (URLError, TimeoutError, OSError) as exc:
            raise ExecutionError(
                "RISK_KERNEL_UNAVAILABLE",
                f"Risk Kernel request failed: {type(exc).__name__}",
                status=503,
            ) from exc
        try:
            return RiskDecision.model_validate_json(body)
        except Exception as exc:
            raise ExecutionError(
                "RISK_KERNEL_INVALID_RESPONSE",
                "Risk Kernel returned an invalid decision payload",
                status=503,
            ) from exc

    decision_provider = risk_decision_provider or remote_risk_decider

    runner = ExecutionEngine(engine, broker, risk_decider=decision_provider)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> Any:
        task: asyncio.Task[None] | None = None
        app.state.ready = False
        # Startup recovery always runs (not gated on scheduler).
        try:
            runner.recover_on_startup(now=clock())
            app.state.ready = True
        except Exception:
            app.state.ready = False

        if enable_scheduler:

            async def _loop() -> None:
                # report initial connectivity
                try:
                    from sqlalchemy import text

                    with engine.begin() as conn:
                        conn.execute(
                            text(
                                "INSERT INTO risk.connectivity_status (venue, connected, reported_at, detail) "
                                "VALUES (:v, :c, :at, CAST(:d AS jsonb)) "
                                "ON CONFLICT (venue) DO UPDATE SET connected = EXCLUDED.connected, "
                                "reported_at = EXCLUDED.reported_at, detail = EXCLUDED.detail"
                            ),
                            {
                                "v": broker.venue,
                                "c": bool(broker.connected()),
                                "at": clock(),
                                "d": "{}",
                            },
                        )
                except Exception:
                    pass
                while True:
                    await asyncio.sleep(max(1, int(reconciliation_interval_s)))
                    try:
                        runner.run_reconciliation(now=clock())
                        app.state.ready = True
                    except Exception as exc:
                        app.state.ready = False
                        app.state.last_reconciliation_error = str(exc)
                    try:
                        from sqlalchemy import text

                        with engine.begin() as conn:
                            conn.execute(
                                text(
                                    "INSERT INTO risk.connectivity_status (venue, connected, reported_at, detail) "
                                    "VALUES (:v, :c, :at, CAST(:d AS jsonb)) "
                                    "ON CONFLICT (venue) DO UPDATE SET connected = EXCLUDED.connected, "
                                    "reported_at = EXCLUDED.reported_at, detail = EXCLUDED.detail"
                                ),
                                {
                                    "v": broker.venue,
                                    "c": bool(broker.connected()),
                                    "at": clock(),
                                    "d": "{}",
                                },
                            )
                    except Exception:
                        pass

            task = asyncio.create_task(_loop())
        yield
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task

    app = FastAPI(title="AAT Execution (internal)", version=cfg.service_version, lifespan=lifespan)
    app.state.settings = cfg
    app.state.engine = engine
    app.state.adapter = broker
    app.state.signing_key = key
    app.state.now_fn = clock
    app.state.engine_runner = runner
    app.state.scheduler_enabled = enable_scheduler

    @app.exception_handler(ProblemError)
    async def _problem_handler(request: Request, exc: ProblemError) -> JSONResponse:
        return _problem(exc.status, exc.kind, exc.title, exc.detail)

    @app.exception_handler(ExecutionError)
    async def _execution_error_handler(request: Request, exc: ExecutionError) -> JSONResponse:
        problem = _execution_problem(exc)
        return _problem(problem.status, problem.kind, problem.title, problem.detail)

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

    @app.post(f"{INTERNAL_PREFIX}/orders", response_model=OrderAccepted, status_code=202, dependencies=[Auth])
    def orders_endpoint(
        body: OrderSubmission,
        idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    ) -> JSONResponse:
        if idempotency_key is None or not idempotency_key.strip():
            raise ProblemError(
                status=422,
                kind="idempotency-key-required",
                title="Missing Idempotency-Key",
                detail="Idempotency-Key header is required and must equal RiskDecision.decision_ref",
            )
        now = clock()
        if not getattr(app.state, "ready", True):
            raise ProblemError(
                status=503,
                kind="service-not-ready",
                title="Service not ready",
                detail="startup recovery incomplete; no new orders accepted",
            )
        decision = body.risk_decision
        intent = body.intent
        max_age = cfg.decision_max_age_s
        if intent.intent_type is not IntentType.ENTRY:
            max_age = cfg.exit_decision_max_age_s
        error = verify_decision(decision, key, now=now, max_age_s=max_age)
        if error is not None:
            raise ProblemError(
                status=422,
                kind="decision-invalid",
                title="Invalid risk decision",
                detail=error,
            )
        result = runner.submit_order(
            intent=intent,
            decision=decision,
            order=body.order,
            idempotency_key=idempotency_key,
            now=now,
        )
        accepted = OrderAccepted(
            order_id=str(result["order_id"]),
            decision_id=str(result["decision_id"]),
            state=result["state"].value,
            idempotent_replay=bool(result["idempotent_replay"]),
        )
        return JSONResponse(status_code=202, content=accepted.model_dump(mode="json"))

    @app.post(
        f"{INTERNAL_PREFIX}/positions/{{position_id}}/flatten",
        response_model=FlattenAccepted,
        status_code=202,
        dependencies=[Auth],
    )
    def flatten_endpoint(
        position_id: UUID,
        body: OrderSubmission,
        idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
        x_actor: Annotated[str | None, Header(alias="X-Actor")] = None,
    ) -> JSONResponse:
        now = clock()
        if idempotency_key is None or not idempotency_key.strip():
            raise ProblemError(
                status=422,
                kind="idempotency-key-required",
                title="Missing Idempotency-Key",
                detail="Idempotency-Key header is required and must equal RiskDecision.decision_ref",
            )
        if not getattr(app.state, "ready", True):
            raise ProblemError(
                status=503,
                kind="service-not-ready",
                title="Service not ready",
                detail="startup recovery incomplete; no new orders accepted",
            )
        intent = body.intent
        if intent.intent_type is not IntentType.FLATTEN or intent.position_id != position_id:
            raise ProblemError(
                status=422,
                kind="flatten-intent-mismatch",
                title="Flatten intent mismatch",
                detail="flatten endpoint requires a FLATTEN intent bound to the URL position_id",
            )
        if not body.order.reduce_only or body.order.order_type.value != "market":
            raise ProblemError(
                status=422,
                kind="flatten-order-invalid",
                title="Invalid flatten order",
                detail="flatten requires a market reduce_only order",
            )
        error = verify_decision(body.risk_decision, key, now=now, max_age_s=cfg.exit_decision_max_age_s)
        if error is not None:
            raise ProblemError(
                status=422,
                kind="decision-invalid",
                title="Invalid risk decision",
                detail=error,
            )
        result = runner.submit_order(
            intent=intent,
            decision=body.risk_decision,
            order=body.order,
            idempotency_key=idempotency_key,
            now=now,
        )
        accepted = FlattenAccepted(
            order_id=str(result["order_id"]),
            decision_id=str(result["decision_id"]),
            state=result["state"].value,
            idempotent_replay=bool(result["idempotent_replay"]),
        )
        return JSONResponse(status_code=202, content=accepted.model_dump(mode="json"))

    @app.post(
        f"{INTERNAL_PREFIX}/orders/{{order_id}}/cancel",
        response_model=CancelAccepted,
        status_code=202,
        dependencies=[Auth],
    )
    def cancel_endpoint(order_id: UUID) -> JSONResponse:
        now = clock()
        result = runner.cancel_order(order_id, now=now)
        accepted = CancelAccepted(
            order_id=str(result["order_id"]),
            state=result["state"].value,
        )
        return JSONResponse(status_code=202, content=accepted.model_dump(mode="json"))

    @app.get(f"{INTERNAL_PREFIX}/health", response_model=ExecutionHealth, dependencies=[Auth])
    def health_endpoint() -> ExecutionHealth:
        snapshot = runner.health(now=clock())
        return ExecutionHealth(
            venue=str(snapshot["venue"]),
            connected=bool(snapshot["connected"]),
            pending_ack=int(snapshot["pending_ack"]),
            open_orders=int(snapshot["open_orders"]),
            open_positions=int(snapshot["open_positions"]),
            unresolved_issues=int(snapshot["unresolved_issues"]),
            checked_at=snapshot["checked_at"],
        )

    @app.post(f"{INTERNAL_PREFIX}/reconcile", response_model=ReconcileResponse, dependencies=[Auth])
    def reconcile_endpoint() -> ReconcileResponse:
        summary = runner.run_reconciliation(now=clock())
        return ReconcileResponse(
            accounts=int(summary["accounts"]),
            unknown_resolved=int(summary["unknown_resolved"]),
            issues=int(summary["issues"]),
            extra={},
        )

    @app.post(f"{INTERNAL_PREFIX}/recover", response_model=ReconcileResponse, dependencies=[Auth])
    def recover_endpoint() -> ReconcileResponse:
        summary = runner.recover_on_startup(now=clock())
        extra = {
            "submitting_to_unknown": int(summary.get("submitting_to_unknown", 0)),
            "unprotected_positions": int(summary.get("unprotected_positions", 0)),
            "flatten_attempts": int(summary.get("flatten_attempts", 0)),
            "flatten_failures": summary.get("flatten_failures", []),
            "flattened_positions": int(summary.get("flattened_positions", 0)),
        }
        return ReconcileResponse(
            accounts=int(summary["accounts"]),
            unknown_resolved=int(summary["unknown_resolved"]),
            issues=int(summary["issues"]),
            extra=extra,
        )

    return app
