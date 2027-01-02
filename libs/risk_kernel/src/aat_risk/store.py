"""Persistence for risk kernel: policies, decisions, daily state, kill switch (docs/02 §8, docs/06)."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from aat_core.audit.chain import GENESIS_HASH, AuditRecord, compute_hash
from aat_core.contracts.common import utc_now
from aat_core.contracts.risk import RiskDecision
from aat_core.contracts.signing import canonical_json
from sqlalchemy import Engine, text
from sqlalchemy.engine import Connection

from aat_risk.policy import DEFAULT_ALLOWED_FAMILIES_BY_REGIME, RiskPolicy

ALLOWED_KILL_SCOPE = frozenset({"global", "portfolio", "strategy"})


class KillSwitchError(ValueError):
    """Kill switch operation was not allowed."""


def _append_audit(
    conn: Connection,
    *,
    actor: str,
    action: str,
    subject_type: str,
    subject_id: str,
    payload: dict[str, Any],
    occurred_at: datetime | None = None,
) -> None:
    prev_hash = conn.execute(text("SELECT hash FROM audit.events ORDER BY seq DESC LIMIT 1")).scalar()
    prev = str(prev_hash) if prev_hash else GENESIS_HASH
    record = AuditRecord(
        actor=actor,
        action=action,
        subject_type=subject_type,
        subject_id=subject_id,
        payload=payload,
        occurred_at=occurred_at or utc_now(),
    )
    entry_hash = compute_hash(prev, record)
    conn.execute(
        text(
            "INSERT INTO audit.events (occurred_at, actor, action, subject_type, subject_id, payload, prev_hash, hash) "
            "VALUES (:occurred_at, :actor, :action, :subject_type, :subject_id, CAST(:payload AS jsonb), :prev_hash, :hash)"
        ),
        {
            "occurred_at": record.occurred_at,
            "actor": actor,
            "action": action,
            "subject_type": subject_type,
            "subject_id": subject_id,
            "payload": canonical_json(payload),
            "prev_hash": prev,
            "hash": entry_hash,
        },
    )


def load_policy(engine: Engine, portfolio_id: UUID | None = None) -> RiskPolicy:
    """Effective policy: portfolio-specific latest version, else global latest version."""
    with engine.connect() as conn:
        if portfolio_id is not None:
            row = (
                conn.execute(
                    text(
                        "SELECT policy_id, portfolio_id, version, params FROM core.risk_policies "
                        "WHERE portfolio_id = :pid ORDER BY version DESC LIMIT 1"
                    ),
                    {"pid": str(portfolio_id)},
                )
                .mappings()
                .first()
            )
            if row is not None:
                return _row_to_policy(row)
        row = (
            conn.execute(
                text(
                    "SELECT policy_id, portfolio_id, version, params FROM core.risk_policies "
                    "WHERE portfolio_id IS NULL ORDER BY version DESC LIMIT 1"
                )
            )
            .mappings()
            .first()
        )
    if row is None:
        raise LookupError("no risk policy found (global or portfolio)")
    return _row_to_policy(row)


def _row_to_policy(row: Any) -> RiskPolicy:
    params = row["params"]
    if isinstance(params, str):
        params = json.loads(params)
    return RiskPolicy.from_params(
        policy_id=UUID(str(row["policy_id"])),
        version=int(row["version"]),
        params=dict(params),
        portfolio_id=UUID(str(row["portfolio_id"])) if row["portfolio_id"] else None,
    )


def create_policy(
    engine: Engine,
    *,
    params: dict[str, Any],
    approved_by: str,
    portfolio_id: UUID | None = None,
    effective_from: datetime | None = None,
    second_approver: str | None = None,
    reason: str | None = None,
) -> tuple[UUID, int]:
    """Append a new policy version (never edit in place, docs/06 §1).

    When `second_approver` is supplied it must differ from `approved_by`
    (four-eyes, docs/03 §6) and a reason is required.
    """
    if second_approver is not None:
        if not second_approver.strip() or second_approver == approved_by:
            raise KillSwitchError("policy change needs two distinct approvers")
        if reason is None or not reason.strip():
            raise KillSwitchError("reason is required")
    policy_id = uuid4()
    with engine.begin() as conn:
        current = conn.execute(
            text(
                "SELECT COALESCE(max(version), 0) FROM core.risk_policies "
                "WHERE portfolio_id IS NOT DISTINCT FROM :pid"
            ),
            {"pid": str(portfolio_id) if portfolio_id else None},
        ).scalar()
        version = int(current or 0) + 1
        conn.execute(
            text(
                "INSERT INTO core.risk_policies (policy_id, portfolio_id, version, effective_from, params, approved_by) "
                "VALUES (:id, :pid, :v, :eff, CAST(:params AS jsonb), :by)"
            ),
            {
                "id": str(policy_id),
                "pid": str(portfolio_id) if portfolio_id else None,
                "v": version,
                "eff": effective_from or utc_now(),
                "params": json.dumps(params, sort_keys=True),
                "by": approved_by,
            },
        )
        audit_payload: dict[str, Any] = {
            "portfolio_id": str(portfolio_id) if portfolio_id else None,
            "version": version,
        }
        if second_approver is not None:
            audit_payload["approval_chain"] = [approved_by, second_approver]
            audit_payload["reason"] = reason
        _append_audit(
            conn,
            actor=f"user:{approved_by}" if not approved_by.startswith("system:") else approved_by,
            action="risk.policy.changed",
            subject_type="risk_policy",
            subject_id=str(policy_id),
            payload=audit_payload,
        )
    return policy_id, version



def create_family_regime_policy_version(
    engine: Engine,
    *,
    approved_by: str,
    portfolio_id: UUID | None = None,
    effective_from: datetime | None = None,
    second_approver: str | None = None,
) -> tuple[UUID, int]:
    """Append a user-approved policy version with the canonical family/regime matrix.

    This function is deliberately explicit and is never called automatically.
    It clones the latest applicable policy, replaces only the family/regime
    eligibility map, and records the supplied approver through create_policy's
    append-only audit path.
    """
    if not approved_by.strip():
        raise KillSwitchError("approved_by is required for a family/regime policy update")
    with engine.connect() as conn:
        row = (
            conn.execute(
                text(
                    "SELECT params FROM core.risk_policies "
                    "WHERE portfolio_id IS NOT DISTINCT FROM :pid ORDER BY version DESC LIMIT 1"
                ),
                {"pid": str(portfolio_id) if portfolio_id else None},
            )
            .mappings()
            .first()
        )
        if row is None and portfolio_id is not None:
            row = (
                conn.execute(
                    text(
                        "SELECT params FROM core.risk_policies "
                        "WHERE portfolio_id IS NULL ORDER BY version DESC LIMIT 1"
                    )
                )
                .mappings()
                .first()
            )
    if row is None:
        raise LookupError("no existing risk policy is available to version")
    raw_params = row["params"]
    if isinstance(raw_params, str):
        raw_params = json.loads(raw_params)
    params = dict(raw_params)
    params["allowed_families_by_regime"] = {
        regime: list(families) for regime, families in DEFAULT_ALLOWED_FAMILIES_BY_REGIME.items()
    }
    return create_policy(
        engine,
        params=params,
        approved_by=approved_by,
        portfolio_id=portfolio_id,
        effective_from=effective_from,
        second_approver=second_approver,
        reason=(
            "User-approved canonical Family-to-Regime eligibility matrix."
            if second_approver is not None
            else None
        ),
    )


def list_policies(engine: Engine, portfolio_id: UUID | None = None) -> list[dict[str, Any]]:
    """Policy versions visible for a portfolio: its own versions plus the global ones."""
    with engine.connect() as conn:
        if portfolio_id is None:
            rows = conn.execute(
                text(
                    "SELECT policy_id, portfolio_id, version, effective_from, params, approved_by, created_at "
                    "FROM core.risk_policies WHERE portfolio_id IS NULL ORDER BY version DESC"
                )
            ).mappings()
        else:
            rows = conn.execute(
                text(
                    "SELECT policy_id, portfolio_id, version, effective_from, params, approved_by, created_at "
                    "FROM core.risk_policies WHERE portfolio_id IS NULL OR portfolio_id = :pid "
                    "ORDER BY (portfolio_id IS NULL), version DESC"
                ),
                {"pid": str(portfolio_id)},
            ).mappings()
        out: list[dict[str, Any]] = []
        for row in rows.all():
            params = row["params"]
            if isinstance(params, str):
                params = json.loads(params)
            out.append(
                {
                    "policy_id": UUID(str(row["policy_id"])),
                    "portfolio_id": UUID(str(row["portfolio_id"])) if row["portfolio_id"] else None,
                    "version": int(row["version"]),
                    "effective_from": row["effective_from"],
                    "params": dict(params),
                    "approved_by": str(row["approved_by"]),
                    "created_at": row["created_at"],
                }
            )
    return out


def load_daily_state(engine: Engine, portfolio_id: UUID, trading_day: date) -> dict[str, Any] | None:
    with engine.connect() as conn:
        row = (
            conn.execute(
                text(
                    "SELECT start_equity, realized_pnl, unrealized_pnl, peak_equity, open_risk, halted "
                    "FROM risk.daily_state WHERE portfolio_id = :pid AND trading_day = :day"
                ),
                {"pid": str(portfolio_id), "day": trading_day},
            )
            .mappings()
            .first()
        )
    return dict(row) if row is not None else None


def auto_halt_reason(decision: RiskDecision) -> str | None:
    """Automatic halt source for an evaluated decision: R007 daily loss or R008 drawdown."""
    for check in decision.checks:
        if check.code == "R007" and (
            check.detail == "R007_DAILY_LOSS_LIMIT" or check.inputs.get("breach") is True
        ):
            return "R007_DAILY_LOSS_LIMIT"
        if check.code == "R008" and (
            check.detail == "R008_DRAWDOWN_STOP" or check.inputs.get("breach") is True
        ):
            return "R008_DRAWDOWN_STOP"
    return None


def persist_decision(
    engine: Engine,
    decision: RiskDecision,
    *,
    halted: bool = False,
    trading_day: date | None = None,
) -> UUID:
    """Store a risk decision once per decision_ref (idempotent), with audit.

    Returns the stored risk_decision_id (the existing one on a duplicate ref).
    """
    payload = decision.model_dump(mode="json")
    with engine.begin() as conn:
        existing = conn.execute(
            text("SELECT risk_decision_id FROM risk.risk_decisions WHERE decision_ref = :ref"),
            {"ref": decision.decision_ref},
        ).scalar()
        if existing is not None:
            return UUID(str(existing))
        conn.execute(
            text(
                "INSERT INTO risk.risk_decisions (risk_decision_id, decision_ref, portfolio_id, account_id, mode, "
                "policy_id, verdict, reason_codes, approved_qty, checks, signature, decided_at, intent_hash) "
                "VALUES (:id, :ref, :pid, :aid, :mode, :policy_id, :verdict, CAST(:reasons AS text[]), "
                ":qty, CAST(:checks AS jsonb), :sig, :decided_at, :intent_hash)"
            ),
            {
                "id": str(decision.risk_decision_id),
                "ref": decision.decision_ref,
                "pid": str(decision.portfolio_id),
                "aid": str(decision.account_id),
                "mode": decision.mode.value,
                "policy_id": str(decision.policy_id),
                "verdict": decision.verdict.value,
                "reasons": decision.reason_codes,
                "qty": str(decision.approved_quantity) if decision.approved_quantity is not None else None,
                "checks": json.dumps(payload["checks"]),
                "sig": decision.signature,
                "decided_at": decision.decided_at,
                "intent_hash": decision.intent_hash,
            },
        )
        _append_audit(
            conn,
            actor="service:risk_kernel",
            action="risk.decision.made",
            subject_type="risk_decision",
            subject_id=str(decision.risk_decision_id),
            payload={
                "decision_ref": decision.decision_ref,
                "portfolio_id": str(decision.portfolio_id),
                "verdict": decision.verdict.value,
                "reason_codes": decision.reason_codes,
            },
            occurred_at=decision.decided_at,
        )
        if halted:
            day = trading_day or decision.decided_at.astimezone(UTC).date()
            conn.execute(
                text(
                    "UPDATE risk.daily_state SET halted = TRUE "
                    "WHERE portfolio_id = :pid AND trading_day = :day"
                ),
                {"pid": str(decision.portfolio_id), "day": day},
            )
            # Automatic kill switch source (docs/06 §7): drawdown stop / daily loss.
            # Triggered in the same transaction; idempotent while already triggered.
            _trigger_kill_switch_in_tx(
                conn,
                scope="portfolio",
                scope_ref=str(decision.portfolio_id),
                reason=auto_halt_reason(decision) or "HALT",
                triggered_by="system",
                occurred_at=decision.decided_at,
            )
    return decision.risk_decision_id


def upsert_daily_state(
    engine: Engine,
    *,
    portfolio_id: UUID,
    trading_day: date,
    start_equity: Decimal,
    peak_equity: Decimal,
    realized_pnl: Decimal = Decimal("0"),
    unrealized_pnl: Decimal = Decimal("0"),
    open_risk: Decimal = Decimal("0"),
    halted: bool = False,
) -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO risk.daily_state (portfolio_id, trading_day, start_equity, realized_pnl, "
                "unrealized_pnl, peak_equity, open_risk, halted) "
                "VALUES (:pid, :day, :se, :rp, :up, :pe, :orisk, :halted) "
                "ON CONFLICT (portfolio_id, trading_day) DO UPDATE SET "
                "start_equity = EXCLUDED.start_equity, realized_pnl = EXCLUDED.realized_pnl, "
                "unrealized_pnl = EXCLUDED.unrealized_pnl, peak_equity = EXCLUDED.peak_equity, "
                "open_risk = EXCLUDED.open_risk, halted = EXCLUDED.halted"
            ),
            {
                "pid": str(portfolio_id),
                "day": trading_day,
                "se": str(start_equity),
                "rp": str(realized_pnl),
                "up": str(unrealized_pnl),
                "pe": str(peak_equity),
                "orisk": str(open_risk),
                "halted": halted,
            },
        )


def _validate_kill_switch(scope: str, scope_ref: str | None, reason: str) -> None:
    if scope not in ALLOWED_KILL_SCOPE:
        raise KillSwitchError(f"invalid kill switch scope: {scope}")
    if scope != "global" and not scope_ref:
        raise KillSwitchError(f"scope {scope} requires scope_ref")
    if scope == "global" and scope_ref:
        raise KillSwitchError("global scope must not carry scope_ref")
    if not reason.strip():
        raise KillSwitchError("reason is required")


def _enqueue_outbox(conn: Connection, *, subject: str, payload: dict[str, Any], created_at: datetime) -> None:
    conn.execute(
        text(
            "INSERT INTO ops.outbox (subject, payload, created_at) "
            "VALUES (:subject, CAST(:payload AS jsonb), :created_at)"
        ),
        {"subject": subject, "payload": json.dumps(payload, sort_keys=True), "created_at": created_at},
    )


def _trigger_kill_switch_in_tx(
    conn: Connection,
    *,
    scope: str,
    scope_ref: str | None,
    reason: str,
    triggered_by: str,
    occurred_at: datetime,
) -> int:
    existing = conn.execute(
        text(
            "SELECT id FROM risk.kill_switch WHERE scope = :scope "
            "AND COALESCE(scope_ref, '*') = COALESCE(:ref, '*') AND state = 'triggered'"
        ),
        {"scope": scope, "ref": scope_ref},
    ).scalar()
    if existing is not None:
        return int(existing)
    ks_id = conn.execute(
        text(
            "INSERT INTO risk.kill_switch (scope, scope_ref, state, reason, triggered_by, triggered_at) "
            "VALUES (:scope, :ref, 'triggered', :reason, :by, :at) RETURNING id"
        ),
        {"scope": scope, "ref": scope_ref, "reason": reason, "by": triggered_by, "at": occurred_at},
    ).scalar()
    assert ks_id is not None
    _append_audit(
        conn,
        actor=f"user:{triggered_by}" if triggered_by != "system" else "service:risk_kernel",
        action="risk.kill_switch.triggered",
        subject_type="kill_switch",
        subject_id=f"{scope}:{scope_ref or '*'}",
        payload={"reason": reason, "triggered_by": triggered_by},
        occurred_at=occurred_at,
    )
    _enqueue_outbox(
        conn,
        subject="risk.kill_switch.triggered",
        payload={
            "kill_switch_id": int(ks_id),
            "scope": scope,
            "scope_ref": scope_ref,
            "reason": reason,
            "triggered_by": triggered_by,
            "triggered_at": occurred_at.isoformat(),
        },
        created_at=occurred_at,
    )
    return int(ks_id)


def trigger_kill_switch(
    engine: Engine,
    *,
    scope: str,
    scope_ref: str | None,
    reason: str,
    triggered_by: str,
    occurred_at: datetime | None = None,
) -> int:
    _validate_kill_switch(scope, scope_ref, reason)
    now = occurred_at or utc_now()
    with engine.begin() as conn:
        return _trigger_kill_switch_in_tx(
            conn,
            scope=scope,
            scope_ref=scope_ref,
            reason=reason,
            triggered_by=triggered_by,
            occurred_at=now,
        )


def emergency_halt(
    engine: Engine,
    *,
    scope: str,
    scope_ref: str | None,
    reason: str,
    actor: str,
    occurred_at: datetime | None = None,
) -> dict[str, Any]:
    """Trigger a kill switch and halt daily state in one transaction (docs/03 §3).

    Commits kill switch state, `risk.daily_state.halted = true` for the trading day
    and the `risk.kill_switch.triggered` outbox event together.
    """
    _validate_kill_switch(scope, scope_ref, reason)
    if not actor.strip():
        raise KillSwitchError("actor is required")
    now = occurred_at or utc_now()
    day = now.astimezone(UTC).date()
    with engine.begin() as conn:
        ks_id = _trigger_kill_switch_in_tx(
            conn,
            scope=scope,
            scope_ref=scope_ref,
            reason=reason,
            triggered_by=actor,
            occurred_at=now,
        )
        if scope == "global":
            halted = conn.execute(
                text(
                    "UPDATE risk.daily_state SET halted = TRUE WHERE trading_day = :day "
                    "RETURNING portfolio_id"
                ),
                {"day": day},
            ).all()
        elif scope == "portfolio":
            halted = conn.execute(
                text(
                    "UPDATE risk.daily_state SET halted = TRUE "
                    "WHERE portfolio_id = CAST(:pid AS uuid) AND trading_day = :day "
                    "RETURNING portfolio_id"
                ),
                {"pid": scope_ref, "day": day},
            ).all()
        else:
            halted = conn.execute(
                text(
                    "UPDATE risk.daily_state SET halted = TRUE WHERE trading_day = :day "
                    "AND portfolio_id IN (SELECT portfolio_id FROM strategy.deployments "
                    "WHERE CAST(strategy_id AS text) = :sid) RETURNING portfolio_id"
                ),
                {"day": day, "sid": scope_ref},
            ).all()
    return {
        "kill_switch_id": ks_id,
        "scope": scope,
        "scope_ref": scope_ref,
        "state": "triggered",
        "reason": reason,
        "triggered_by": actor,
        "triggered_at": now,
        "halted_portfolios": [UUID(str(row[0])) for row in halted],
    }


def load_decision(engine: Engine, decision_ref: str) -> RiskDecision | None:
    """Return the stored decision for an idempotency key, if it was recorded before."""
    with engine.connect() as conn:
        row = (
            conn.execute(
                text(
                    "SELECT risk_decision_id, decision_ref, portfolio_id, account_id, mode, policy_id, "
                    "verdict, reason_codes, approved_qty, checks, signature, decided_at, intent_hash "
                    "FROM risk.risk_decisions WHERE decision_ref = :ref"
                ),
                {"ref": decision_ref},
            )
            .mappings()
            .first()
        )
    if row is None:
        return None
    checks = row["checks"]
    if isinstance(checks, str):
        checks = json.loads(checks)
    return RiskDecision.model_validate(
        {
            "risk_decision_id": str(row["risk_decision_id"]),
            "decision_ref": str(row["decision_ref"]),
            "portfolio_id": str(row["portfolio_id"]),
            "account_id": str(row["account_id"]),
            "mode": str(row["mode"]),
            "policy_id": str(row["policy_id"]),
            "verdict": str(row["verdict"]),
            "reason_codes": list(row["reason_codes"] or []),
            "approved_quantity": str(row["approved_qty"]) if row["approved_qty"] is not None else None,
            "checks": checks,
            "decided_at": row["decided_at"],
            "signature": str(row["signature"]),
            "intent_hash": str(row["intent_hash"]) if row.get("intent_hash") is not None else None,
        }
    )


def release_kill_switch(
    engine: Engine,
    *,
    kill_switch_id: int,
    released_by: str,
    second_approver: str,
    reason: str,
    occurred_at: datetime | None = None,
) -> None:
    if not released_by or not second_approver or released_by == second_approver:
        raise KillSwitchError("release needs two distinct approvers (risk_admin + second approver)")
    if not reason.strip():
        raise KillSwitchError("reason is required")
    now = occurred_at or utc_now()
    with engine.begin() as conn:
        row = (
            conn.execute(
                text("SELECT id, state, scope, scope_ref FROM risk.kill_switch WHERE id = :id FOR UPDATE"),
                {"id": kill_switch_id},
            )
            .mappings()
            .first()
        )
        if row is None:
            raise KillSwitchError("kill switch not found")
        if row["state"] != "triggered":
            raise KillSwitchError("kill switch is not triggered")
        conn.execute(
            text(
                "UPDATE risk.kill_switch SET state = 'released', released_by = :by, released_at = :at, "
                "release_ref = :ref WHERE id = :id"
            ),
            {
                "by": released_by,
                "at": now,
                "ref": f"second:{second_approver}",
                "id": kill_switch_id,
            },
        )
        _append_audit(
            conn,
            actor=f"user:{released_by}",
            action="risk.kill_switch.released",
            subject_type="kill_switch",
            subject_id=f"{row['scope']}:{row['scope_ref'] or '*'}",
            payload={"reason": reason, "second_approver": second_approver},
            occurred_at=now,
        )


def report_connectivity(
    engine: Engine,
    *,
    venue: str,
    connected: bool,
    reported_at: datetime,
    detail: dict[str, Any] | None = None,
    actor: str = "service:execution",
) -> dict[str, Any]:
    """Record a venue connectivity report (docs/06 §6). Audit only on state change."""
    if not venue.strip():
        raise ValueError("venue is required")
    when = reported_at
    payload = json.dumps(detail or {}, sort_keys=True)
    with engine.begin() as conn:
        previous = conn.execute(
            text("SELECT connected FROM risk.connectivity_status WHERE venue = :venue"),
            {"venue": venue},
        ).scalar()
        conn.execute(
            text(
                "INSERT INTO risk.connectivity_status (venue, connected, reported_at, detail) "
                "VALUES (:venue, :connected, :at, CAST(:detail AS jsonb)) "
                "ON CONFLICT (venue) DO UPDATE SET connected = EXCLUDED.connected, "
                "reported_at = EXCLUDED.reported_at, detail = EXCLUDED.detail"
            ),
            {"venue": venue, "connected": connected, "at": when, "detail": payload},
        )
        if previous is None or bool(previous) != connected:
            _append_audit(
                conn,
                actor=actor,
                action="risk.connectivity.changed",
                subject_type="venue",
                subject_id=venue,
                payload={"venue": venue, "connected": connected, "detail": detail or {}},
                occurred_at=when,
            )
    return {"venue": venue, "connected": connected, "reported_at": when}


def reserve_risk(
    engine: Engine,
    *,
    portfolio_id: UUID,
    account_id: UUID,
    decision_ref: str,
    risk_decision_id: UUID,
    instrument_id: UUID,
    quantity: Decimal,
    reserved_risk: Decimal,
    occurred_at: datetime | None = None,
    reason: str | None = None,
) -> UUID:
    """Reserve risk capacity for an approved decision (idempotent by decision_ref)."""
    reservation_id = uuid4()
    when = occurred_at or utc_now()
    with engine.begin() as conn:
        existing = conn.execute(
            text("SELECT reservation_id FROM risk.risk_reservations WHERE decision_ref = :ref"),
            {"ref": decision_ref},
        ).scalar()
        if existing is not None:
            return UUID(str(existing))
        conn.execute(
            text(
                "INSERT INTO risk.risk_reservations "
                "(reservation_id, portfolio_id, account_id, decision_ref, risk_decision_id, "
                "instrument_id, quantity, reserved_risk, status, reason, created_at) "
                "VALUES (:id, :pid, :aid, :ref, :rid, :iid, :qty, :risk, 'active', :reason, :at)"
            ),
            {
                "id": str(reservation_id),
                "pid": str(portfolio_id),
                "aid": str(account_id),
                "ref": decision_ref,
                "rid": str(risk_decision_id),
                "iid": str(instrument_id),
                "qty": str(quantity),
                "risk": str(reserved_risk),
                "reason": reason,
                "at": when,
            },
        )
    return reservation_id


def release_risk_reservation(
    engine: Engine,
    *,
    decision_ref: str,
    reason: str,
    occurred_at: datetime | None = None,
    status: str = "released",
) -> bool:
    """Mark an active reservation released/consumed. Returns True if a row changed."""
    if status not in {"released", "consumed"}:
        raise ValueError("invalid reservation status")
    when = occurred_at or utc_now()
    with engine.begin() as conn:
        result = conn.execute(
            text(
                "UPDATE risk.risk_reservations SET status = :status, released_at = :at, "
                "reason = :reason WHERE decision_ref = :ref AND status = 'active'"
            ),
            {"status": status, "at": when, "reason": reason, "ref": decision_ref},
        )
    return bool(result.rowcount)


def active_risk_reservations(engine: Engine, portfolio_id: UUID) -> list[dict[str, Any]]:
    with engine.connect() as conn:
        rows = (
            conn.execute(
                text(
                    "SELECT reservation_id, decision_ref, risk_decision_id, instrument_id, quantity, "
                    "reserved_risk, created_at FROM risk.risk_reservations "
                    "WHERE portfolio_id = :pid AND status = 'active' ORDER BY created_at"
                ),
                {"pid": str(portfolio_id)},
            )
            .mappings()
            .all()
        )
    return [dict(r) for r in rows]


def venue_connectivity(engine: Engine, venue: str) -> dict[str, Any] | None:
    with engine.connect() as conn:
        row = (
            conn.execute(
                text(
                    "SELECT venue, connected, reported_at, detail FROM risk.connectivity_status "
                    "WHERE venue = :venue"
                ),
                {"venue": venue},
            )
            .mappings()
            .first()
        )
    return dict(row) if row is not None else None


def active_kill_switches(engine: Engine) -> list[dict[str, Any]]:
    with engine.connect() as conn:
        rows = (
            conn.execute(
                text(
                    "SELECT id, scope, scope_ref, state, reason, triggered_by, triggered_at "
                    "FROM risk.kill_switch WHERE state = 'triggered' ORDER BY id"
                )
            )
            .mappings()
            .all()
        )
    return [dict(r) for r in rows]
