"""Persistence for strategy lab: strategy schema tables + audit events + lifecycle."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from aat_core.audit.chain import GENESIS_HASH, AuditRecord, compute_hash
from aat_core.contracts.common import utc_now
from aat_core.contracts.signing import canonical_json
from sqlalchemy import Engine, text
from sqlalchemy.engine import Connection

from aat_strategy_lab.models import BacktestResult

ALLOWED_TRANSITIONS: dict[str, set[str]] = {
    "draft": {"hypothesis", "suspended", "retired"},
    "hypothesis": {"coded", "suspended", "retired"},
    "coded": {"backtested", "suspended", "retired"},
    "backtested": {"optimized", "suspended", "retired"},
    "optimized": {"validated", "suspended", "retired"},
    "validated": {"paper", "suspended", "retired"},
    "paper": {"live_candidate", "suspended", "retired"},
    "live_candidate": {"live", "suspended", "retired"},
    "live": {"suspended", "retired"},
    "suspended": {"retired", "validated"},
    "retired": set(),
}


class LifecycleError(ValueError):
    """Invalid strategy lifecycle transition."""


class PaperActivationError(PermissionError):
    """Paper activation was requested without passing gates or without two approvals."""


def _append_audit(
    conn: Connection,
    *,
    actor: str,
    action: str,
    subject_id: str,
    payload: dict[str, Any],
    occurred_at: datetime | None = None,
) -> None:
    prev_hash = conn.execute(text("SELECT hash FROM audit.events ORDER BY seq DESC LIMIT 1")).scalar()
    record = AuditRecord(
        actor=actor,
        action=action,
        subject_type="strategy",
        subject_id=subject_id,
        payload=payload,
        occurred_at=occurred_at or utc_now(),
    )
    entry_hash = compute_hash(str(prev_hash) if prev_hash else GENESIS_HASH, record)
    conn.execute(
        text(
            "INSERT INTO audit.events (occurred_at, actor, action, subject_type, subject_id, payload, prev_hash, hash) "
            "VALUES (:occurred_at, :actor, :action, :subject_type, :subject_id, CAST(:payload AS jsonb), :prev_hash, :hash)"
        ),
        {
            "occurred_at": record.occurred_at,
            "actor": actor,
            "action": action,
            "subject_type": "strategy",
            "subject_id": subject_id,
            "payload": canonical_json(payload),
            "prev_hash": str(prev_hash) if prev_hash else GENESIS_HASH,
            "hash": entry_hash,
        },
    )


def create_strategy(
    engine: Engine,
    *,
    name: str,
    family: str,
    asset_class: str,
    origin: str,
    code_hash: str,
    entrypoint: str,
    params_schema: dict[str, Any],
    manifest: dict[str, Any],
    created_by: str,
    parent_version: int | None = None,
    strategy_id: str | None = None,
) -> tuple[str, int]:
    strategy_id = strategy_id or str(uuid4())
    now = datetime.now(UTC)
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO strategy.strategies (strategy_id, name, family, asset_class, origin, created_at) "
                "VALUES (:id, :name, :family, :asset_class, :origin, :created_at)"
            ),
            {
                "id": strategy_id,
                "name": name,
                "family": family,
                "asset_class": asset_class,
                "origin": origin,
                "created_at": now,
            },
        )
        conn.execute(
            text(
                "INSERT INTO strategy.strategy_versions (strategy_id, version, code_hash, entrypoint, params_schema, "
                "manifest, status, parent_version, created_by, created_at) "
                "VALUES (:id, 1, :code_hash, :entrypoint, CAST(:params_schema AS jsonb), CAST(:manifest AS jsonb), "
                "'draft', :parent, :created_by, :created_at)"
            ),
            {
                "id": strategy_id,
                "code_hash": code_hash,
                "entrypoint": entrypoint,
                "params_schema": json.dumps(params_schema, sort_keys=True),
                "manifest": json.dumps(manifest, sort_keys=True),
                "parent": parent_version,
                "created_by": created_by,
                "created_at": now,
            },
        )
        _append_audit(
            conn,
            actor=f"service:{created_by}",
            action="strategy.created",
            subject_id=f"{strategy_id}:1",
            payload={"family": family, "asset_class": asset_class, "origin": origin, "code_hash": code_hash},
            occurred_at=now,
        )
    return strategy_id, 1


def transition(
    engine: Engine,
    *,
    strategy_id: str,
    version: int,
    to_status: str,
    actor: str,
) -> None:
    with engine.begin() as conn:
        _transition_in_tx(conn, strategy_id=strategy_id, version=version, to_status=to_status, actor=actor)


def _transition_in_tx(
    conn: Connection, *, strategy_id: str, version: int, to_status: str, actor: str
) -> None:
    row = (
        conn.execute(
            text(
                "SELECT status FROM strategy.strategy_versions WHERE strategy_id = :id AND version = :v FOR UPDATE"
            ),
            {"id": strategy_id, "v": version},
        )
        .mappings()
        .first()
    )
    if row is None:
        raise LifecycleError(f"strategy version not found: {strategy_id}:{version}")
    current = str(row["status"])
    if to_status == current:
        return
    if to_status not in ALLOWED_TRANSITIONS.get(current, set()):
        raise LifecycleError(f"transition {current} -> {to_status} is not allowed")
    conn.execute(
        text("UPDATE strategy.strategy_versions SET status = :s WHERE strategy_id = :id AND version = :v"),
        {"s": to_status, "id": strategy_id, "v": version},
    )
    _append_audit(
        conn,
        actor=actor,
        action="strategy.lifecycle.changed",
        subject_id=f"{strategy_id}:{version}",
        payload={"from": current, "to": to_status, "actor": actor},
    )


def record_backtest(
    engine: Engine,
    *,
    strategy_id: str,
    version: int,
    result: BacktestResult,
    universe: list[str],
    timeframes: list[str],
    is_oos: bool,
    equity_curve_ref: str,
    run_id: str | None = None,
) -> str:
    run_id = run_id or str(uuid4())
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO strategy.backtest_runs (run_id, strategy_id, version, universe, timeframes, "
                "period_start, period_end, data_version, cost_model, params, metrics, equity_curve_ref, is_oos) "
                "VALUES (:run_id, :sid, :v, CAST(:universe AS text[]), CAST(:tfs AS text[]), :ps, :pe, :dv, "
                "CAST(:cost AS jsonb), CAST(:params AS jsonb), CAST(:metrics AS jsonb), :ref, :oos)"
            ),
            {
                "run_id": run_id,
                "sid": strategy_id,
                "v": version,
                "universe": universe,
                "tfs": timeframes,
                "ps": result.start,
                "pe": result.end,
                "dv": result.data_version,
                "cost": json.dumps(result.cost_model, sort_keys=True),
                "params": json.dumps(result.params, sort_keys=True),
                "metrics": json.dumps(result.metrics, sort_keys=True),
                "ref": equity_curve_ref,
                "oos": is_oos,
            },
        )
    return run_id


def record_validation(
    engine: Engine,
    *,
    strategy_id: str,
    version: int,
    kind: str,
    input_runs: list[str],
    result: dict[str, Any],
    passed: bool,
) -> str:
    report_id = str(uuid4())
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO strategy.validation_reports (report_id, strategy_id, version, kind, input_runs, "
                "result, passed) VALUES (:rid, :sid, :v, :kind, CAST(:runs AS uuid[]), CAST(:result AS jsonb), :passed)"
            ),
            {
                "rid": report_id,
                "sid": strategy_id,
                "v": version,
                "kind": kind,
                "runs": input_runs,
                "result": json.dumps(result, sort_keys=True, default=str),
                "passed": passed,
            },
        )
    return report_id


def latest_combined_report(engine: Engine, *, strategy_id: str, version: int) -> dict[str, Any] | None:
    with engine.connect() as conn:
        row = (
            conn.execute(
                text(
                    "SELECT report_id, result, passed FROM strategy.validation_reports "
                    "WHERE strategy_id = :sid AND version = :v AND kind = 'combined' "
                    "ORDER BY created_at DESC LIMIT 1"
                ),
                {"sid": strategy_id, "v": version},
            )
            .mappings()
            .first()
        )
    if row is None:
        return None
    result = row["result"]
    return {
        "report_id": str(row["report_id"]),
        "passed": bool(row["passed"]),
        "result": result if isinstance(result, dict) else json.loads(str(result)),
    }


def activate_paper(
    engine: Engine,
    *,
    strategy_id: str,
    version: int,
    portfolio_id: str,
    activated_by: str,
    second_approver: str,
    params: dict[str, Any] | None = None,
    capital_alloc: float | None = None,
) -> str:
    if not activated_by or not second_approver or activated_by == second_approver:
        raise PaperActivationError("paper activation needs two distinct approvers (trader + second approver)")
    report = latest_combined_report(engine, strategy_id=strategy_id, version=version)
    if report is None or not report["passed"]:
        raise PaperActivationError("paper activation blocked: combined G1-G12 report is missing or failed")
    deployment_id = str(uuid4())
    now = datetime.now(UTC)
    with engine.begin() as conn:
        _transition_in_tx(
            conn, strategy_id=strategy_id, version=version, to_status="paper", actor=activated_by
        )
        conn.execute(
            text(
                "INSERT INTO strategy.deployments (deployment_id, strategy_id, version, portfolio_id, mode, params, "
                "capital_alloc, status, activated_by, activated_at) VALUES (:did, :sid, :v, :pid, 'paper', "
                "CAST(:params AS jsonb), :cap, 'active', :by, :at)"
            ),
            {
                "did": deployment_id,
                "sid": strategy_id,
                "v": version,
                "pid": portfolio_id,
                "params": json.dumps(params or {}, sort_keys=True),
                "cap": capital_alloc,
                "by": activated_by,
                "at": now,
            },
        )
        _append_audit(
            conn,
            actor=f"user:{activated_by}",
            action="strategy.paper.activated",
            subject_id=f"{strategy_id}:{version}",
            payload={
                "deployment_id": deployment_id,
                "portfolio_id": portfolio_id,
                "second_approver": second_approver,
                "report_id": report["report_id"],
            },
            occurred_at=now,
        )
    return deployment_id


def list_strategies(engine: Engine) -> list[dict[str, Any]]:
    with engine.connect() as conn:
        rows = (
            conn.execute(
                text(
                    "SELECT s.strategy_id, s.name, s.family, s.asset_class, v.version, v.status, v.code_hash "
                    "FROM strategy.strategies s JOIN strategy.strategy_versions v ON v.strategy_id = s.strategy_id "
                    "ORDER BY s.created_at DESC, v.version DESC"
                )
            )
            .mappings()
            .all()
        )
    return [{k: str(v) if v is not None else None for k, v in dict(r).items()} for r in rows]
