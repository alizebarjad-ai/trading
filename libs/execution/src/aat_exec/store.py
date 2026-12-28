"""Persistence primitives for the trading schema (docs/02 §7, docs/05).

Every state change goes through an optimistic-locking UPDATE (`WHERE state =
:expected AND state_version = :v`), appends an immutable `trading.order_events`
row, writes an audit row and enqueues the outbox event in the same transaction.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from aat_core.audit.chain import GENESIS_HASH, AuditRecord, compute_hash
from aat_core.config.constants import OrderState, PositionState
from aat_core.contracts.signing import canonical_json
from sqlalchemy import text
from sqlalchemy.engine import Connection

from aat_exec.errors import StaleTransition
from aat_exec.state_machine import OrderEvent, transition_order, transition_position

EXECUTION_ACTOR = "service:execution"

EVENT_ROW_TYPE: dict[str, str] = {
    OrderEvent.SEND: "SENT",
    OrderEvent.ACK: "ACKED",
    OrderEvent.TIMEOUT: "SUBMIT_TIMEOUT",
    OrderEvent.VENUE_REJECT: "REJECTED",
    OrderEvent.PARTIAL_FILL: "PARTIAL_FILL",
    OrderEvent.FULL_FILL: "FILLED",
    OrderEvent.CANCEL_ACK: "CANCELED",
    OrderEvent.RECONCILE_FOUND: "RECONCILE_FOUND",
    OrderEvent.RECONCILE_NOT_FOUND: "RECONCILE_NOT_FOUND",
    OrderEvent.RECONCILE_CANCELED: "RECONCILE_CANCELED",
    OrderEvent.RECONCILE_REJECTED: "RECONCILE_REJECTED",
    OrderEvent.INTERNAL_ERROR: "FAILED",
}

TERMINAL_ORDER_STATES = frozenset(
    {OrderState.FILLED, OrderState.CANCELED, OrderState.REJECTED, OrderState.FAILED}
)


def as_utc(value: datetime) -> datetime:
    return value.astimezone(UTC) if value.tzinfo is not None else value.replace(tzinfo=UTC)


def append_audit(
    conn: Connection,
    *,
    actor: str,
    action: str,
    subject_type: str,
    subject_id: str,
    payload: dict[str, Any],
    occurred_at: datetime,
) -> None:
    # Serialize the global hash-chain append across processes and transactions.
    # The lock is transaction-scoped, so it is released automatically on commit/rollback.
    conn.execute(text("SELECT pg_advisory_xact_lock(742019861234567890::bigint)"))
    prev_hash = conn.execute(text("SELECT hash FROM audit.events ORDER BY seq DESC LIMIT 1")).scalar()
    prev = str(prev_hash) if prev_hash else GENESIS_HASH
    record = AuditRecord(
        actor=actor,
        action=action,
        subject_type=subject_type,
        subject_id=subject_id,
        payload=payload,
        occurred_at=occurred_at,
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


def enqueue_outbox(conn: Connection, *, subject: str, payload: dict[str, Any], created_at: datetime) -> None:
    conn.execute(
        text(
            "INSERT INTO ops.outbox (subject, payload, created_at) "
            "VALUES (:subject, CAST(:payload AS jsonb), :created_at)"
        ),
        {"subject": subject, "payload": json.dumps(payload, sort_keys=True), "created_at": created_at},
    )


def append_order_event(
    conn: Connection,
    *,
    order_id: UUID,
    event_type: str,
    payload: dict[str, Any],
    occurred_at: datetime,
) -> int:
    # Serialize concurrent appends for the same order via a row lock.
    order_row = conn.execute(
        text("SELECT 1 FROM trading.orders WHERE order_id = :id FOR UPDATE"),
        {"id": str(order_id)},
    ).first()
    if order_row is None:
        raise LookupError(f"order not found: {order_id}")
    seq = conn.execute(
        text("SELECT COALESCE(max(seq), 0) + 1 FROM trading.order_events WHERE order_id = :id"),
        {"id": str(order_id)},
    ).scalar()
    next_seq = int(seq or 1)
    conn.execute(
        text(
            "INSERT INTO trading.order_events (order_id, seq, event_type, payload, occurred_at) "
            "VALUES (:order_id, :seq, :event_type, CAST(:payload AS jsonb), :occurred_at)"
        ),
        {
            "order_id": str(order_id),
            "seq": next_seq,
            "event_type": event_type,
            "payload": json.dumps(payload, sort_keys=True),
            "occurred_at": occurred_at,
        },
    )
    return next_seq


def insert_order_row(
    conn: Connection,
    *,
    order_id: UUID,
    decision_id: UUID,
    account_id: UUID,
    symbol: str,
    side: str,
    order_type: str,
    quantity: Decimal,
    limit_price: Decimal | None,
    stop_price: Decimal | None,
    time_in_force: str,
    reduce_only: bool,
    occurred_at: datetime,
    actor: str = EXECUTION_ACTOR,
    audit_action: str = "order.created",
) -> None:
    """Insert an order in RISK_APPROVED with its first order event and audit row."""
    conn.execute(
        text(
            "INSERT INTO trading.orders (order_id, decision_id, account_id, symbol, side, order_type, "
            "quantity, filled_quantity, limit_price, stop_price, time_in_force, reduce_only, state, state_version) "
            "VALUES (:order_id, :decision_id, :account_id, :symbol, :side, :order_type, :quantity, 0, "
            ":limit_price, :stop_price, :time_in_force, :reduce_only, :state, 1)"
        ),
        {
            "order_id": str(order_id),
            "decision_id": str(decision_id),
            "account_id": str(account_id),
            "symbol": symbol,
            "side": side,
            "order_type": order_type,
            "quantity": str(quantity),
            "limit_price": str(limit_price) if limit_price is not None else None,
            "stop_price": str(stop_price) if stop_price is not None else None,
            "time_in_force": time_in_force,
            "reduce_only": reduce_only,
            "state": OrderState.RISK_APPROVED.value,
        },
    )
    payload = {
        "order_id": str(order_id),
        "decision_id": str(decision_id),
        "symbol": symbol,
        "side": side,
        "quantity": str(quantity),
        "reduce_only": reduce_only,
    }
    append_order_event(
        conn, order_id=order_id, event_type="CREATED", payload=payload, occurred_at=occurred_at
    )
    append_audit(
        conn,
        actor=actor,
        action=audit_action,
        subject_type="order",
        subject_id=str(order_id),
        payload=payload,
        occurred_at=occurred_at,
    )
    enqueue_outbox(
        conn,
        subject="trading.order.state_changed",
        payload={
            "order_id": str(order_id),
            "from": None,
            "to": OrderState.RISK_APPROVED.value,
            "event_type": "CREATED",
            "occurred_at": occurred_at.isoformat(),
        },
        created_at=occurred_at,
    )


def transition_order_state(
    conn: Connection,
    *,
    order_id: UUID,
    expected: OrderState,
    event: str,
    occurred_at: datetime,
    audit_action: str,
    payload: dict[str, Any] | None = None,
    venue_order_id: str | None = None,
    filled_quantity: Decimal | None = None,
    reconcile_filled: Decimal | None = None,
    actor: str = EXECUTION_ACTOR,
) -> tuple[OrderState, str]:
    """Apply one order transition with optimistic locking; returns (new_state, event_type)."""
    row = (
        conn.execute(
            text(
                "SELECT state, state_version, quantity, filled_quantity FROM trading.orders "
                "WHERE order_id = :id FOR UPDATE"
            ),
            {"id": str(order_id)},
        )
        .mappings()
        .first()
    )
    if row is None:
        raise LookupError(f"order not found: {order_id}")
    current = OrderState(str(row["state"]))
    if current is not expected:
        raise StaleTransition(f"order {order_id} is {current}, expected {expected}")
    quantity = Decimal(str(row["quantity"]))
    filled_now = Decimal(str(row["filled_quantity"]))
    calc_filled = reconcile_filled if reconcile_filled is not None else filled_now
    new_state = transition_order(current, event, filled_quantity=calc_filled, quantity=quantity)
    event_type = EVENT_ROW_TYPE.get(event, event.upper())

    sets = ["state = :new_state", "state_version = state_version + 1"]
    params: dict[str, Any] = {
        "id": str(order_id),
        "expected": current.value,
        "version": int(row["state_version"]),
        "new_state": new_state.value,
    }
    if venue_order_id is not None:
        sets.append("venue_order_id = :venue_order_id")
        params["venue_order_id"] = venue_order_id
    if filled_quantity is not None:
        sets.append("filled_quantity = :filled_quantity")
        params["filled_quantity"] = str(filled_quantity)
    if new_state is OrderState.SUBMITTING:
        sets.append("sent_at = :sent_at")
        params["sent_at"] = occurred_at
    if new_state is OrderState.ACKNOWLEDGED:
        sets.append("acked_at = COALESCE(acked_at, :acked_at)")
        params["acked_at"] = occurred_at
    if new_state in TERMINAL_ORDER_STATES:
        sets.append("closed_at = :closed_at")
        params["closed_at"] = occurred_at
    result = conn.execute(
        text(
            f"UPDATE trading.orders SET {', '.join(sets)} "
            "WHERE order_id = :id AND state = :expected AND state_version = :version"
        ),
        params,
    )
    if result.rowcount != 1:
        raise StaleTransition(f"stale transition for order {order_id}")

    event_payload = dict(payload or {})
    event_payload.update({"order_id": str(order_id), "from": current.value, "to": new_state.value})
    append_order_event(
        conn, order_id=order_id, event_type=event_type, payload=event_payload, occurred_at=occurred_at
    )
    append_audit(
        conn,
        actor=actor,
        action=audit_action,
        subject_type="order",
        subject_id=str(order_id),
        payload=event_payload,
        occurred_at=occurred_at,
    )
    enqueue_outbox(
        conn,
        subject="trading.order.state_changed",
        payload={
            "order_id": str(order_id),
            "from": current.value,
            "to": new_state.value,
            "event_type": event_type,
            "occurred_at": occurred_at.isoformat(),
        },
        created_at=occurred_at,
    )
    return new_state, event_type


def set_position_state(
    conn: Connection,
    *,
    position_id: UUID,
    event: str,
    occurred_at: datetime,
    audit_action: str,
    payload: dict[str, Any] | None = None,
    actor: str = EXECUTION_ACTOR,
) -> PositionState:
    """Validate and persist one position state transition, with audit and outbox."""
    row = (
        conn.execute(
            text(
                "SELECT state, quantity, stop_price FROM trading.positions WHERE position_id = :id FOR UPDATE"
            ),
            {"id": str(position_id)},
        )
        .mappings()
        .first()
    )
    if row is None:
        raise LookupError(f"position not found: {position_id}")
    current = PositionState(str(row["state"]))
    new_state = transition_position(current, event)
    sets = ["state = :new_state"]
    params: dict[str, Any] = {"id": str(position_id), "new_state": new_state.value}
    if new_state is PositionState.CLOSED:
        sets.append("closed_at = :closed_at")
        params["closed_at"] = occurred_at
    conn.execute(text(f"UPDATE trading.positions SET {', '.join(sets)} WHERE position_id = :id"), params)
    event_payload = dict(payload or {})
    event_payload.update(
        {
            "position_id": str(position_id),
            "from": current.value,
            "to": new_state.value,
            "quantity": str(row["quantity"]),
            "stop_price": str(row["stop_price"]),
        }
    )
    append_audit(
        conn,
        actor=actor,
        action=audit_action,
        subject_type="position",
        subject_id=str(position_id),
        payload=event_payload,
        occurred_at=occurred_at,
    )
    enqueue_outbox(
        conn,
        subject="trading.position.changed",
        payload={
            "position_id": str(position_id),
            "state": new_state.value,
            "quantity": str(row["quantity"]),
            "stop_price": str(row["stop_price"]),
            "occurred_at": occurred_at.isoformat(),
        },
        created_at=occurred_at,
    )
    return new_state


def emergency_exit_position(
    conn: Connection,
    *,
    position_id: UUID,
    occurred_at: datetime,
    reason: str,
    actor: str = EXECUTION_ACTOR,
) -> PositionState:
    """Exit path separated from entry controls: close a position regardless of
    entry-side risk gates, with its own audit trail (docs/06 H5)."""
    return set_position_state(
        conn,
        position_id=position_id,
        event="full_close",
        occurred_at=occurred_at,
        audit_action="position.emergency_exit",
        payload={"reason": reason, "path": "exit"},
        actor=actor,
    )


def retry_order(
    conn: Connection,
    *,
    decision_id: UUID,
    account_id: UUID,
    symbol: str,
    side: str,
    order_type: str,
    quantity: Decimal,
    limit_price: Decimal | None = None,
    stop_price: Decimal | None = None,
    time_in_force: str = "GTC",
    reduce_only: bool = False,
    occurred_at: datetime,
    actor: str = EXECUTION_ACTOR,
) -> UUID:
    """Controlled retry after a rejected/failed order: new order id, fresh
    RISK_APPROVED row, idempotent via new client order id (H1)."""
    new_order_id = uuid.uuid4()
    insert_order_row(
        conn,
        order_id=new_order_id,
        decision_id=decision_id,
        account_id=account_id,
        symbol=symbol,
        side=side,
        order_type=order_type,
        quantity=quantity,
        limit_price=limit_price,
        stop_price=stop_price,
        time_in_force=time_in_force,
        reduce_only=reduce_only,
        occurred_at=occurred_at,
        actor=actor,
        audit_action="order.retry",
    )
    return new_order_id
