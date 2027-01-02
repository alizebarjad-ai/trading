"""Deterministic execution engine: send orders, fills, protective stops, flatten, reconciliation.

Reads docs/05. All venue calls happen outside DB transactions; every state change
is persisted with optimistic locking, immutable order events, audit and outbox.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import os
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any
from uuid import NAMESPACE_URL, UUID, uuid5

from aat_core.config.constants import (
    IntentType,
    OrderState,
    OrderType,
    PositionState,
    RiskVerdict,
)
from aat_core.contracts.idempotency import protective_order_key
from aat_core.contracts.risk import OrderSpec, RiskDecision, TradeIntent, trade_intent_hash
from sqlalchemy import Engine, text
from sqlalchemy.engine import Connection

from aat_exec.adapter import (
    BrokerAdapter,
    OrderRequest,
    VenueAck,
    VenueAPIError,
    VenueFill,
    VenueTimeout,
)
from aat_exec.errors import ExecutionError, StaleTransition
from aat_exec.ids import uuid7
from aat_exec.reconcile import (
    OrderMirror,
    PositionMirror,
    ReconIssue,
    diff_open_orders,
    diff_positions,
    is_unfilled_acknowledged_match,
)
from aat_exec.state_machine import (
    TERMINAL_ORDER_STATES,
    OrderEvent,
    PositionEvent,
    closing_side_for_position,
    position_side_for_order,
)
from aat_exec.store import (
    EXECUTION_ACTOR,
    append_audit,
    as_utc,
    enqueue_outbox,
    insert_order_row,
    set_position_state,
    transition_order_state,
)

_NS = uuid5(NAMESPACE_URL, "https://aat.local/execution")
_EIGHT = Decimal("0.00000001")

_OPEN_STATES_SQL = "('ACKNOWLEDGED','PARTIALLY_FILLED')"

_logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class _Outcome:
    state: OrderState
    ack: VenueAck | None = None
    reject_code: str | None = None


def flatten_key(position_id: UUID, quantity: Decimal, *, attempt: int = 0) -> str:
    """Stable key for a flatten attempt; retries get a distinct key only after a terminal no-fill outcome."""
    if attempt < 0:
        raise ValueError("flatten attempt must be non-negative")
    raw = f"flatten:{position_id}:{quantity}"
    if attempt:
        raw = f"{raw}:attempt:{attempt}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def client_order_key(*, reduce_only: bool, order_type: str, decision_ref: str, order_id: UUID | str) -> str:
    """Venue client_order_id: the order id, or the derived key for protective stops."""
    if reduce_only and order_type in {"stop", "stop_limit"}:
        return protective_order_key(decision_ref, "sl")
    return str(order_id)


class ExecutionEngine:
    def __init__(
        self,
        engine: Engine,
        adapter: BrokerAdapter,
        *,
        kill_switch_file: str | None = None,
        risk_decider: Callable[[TradeIntent, OrderSpec, datetime], RiskDecision] | None = None,
    ) -> None:
        self._engine = engine
        self._adapter = adapter
        self._kill_switch_file = kill_switch_file or os.environ.get("KILL_SWITCH_FILE")
        self._risk_decider = risk_decider

    # ------------------------------------------------------------------ submit

    def submit_order(
        self,
        *,
        intent: TradeIntent,
        decision: RiskDecision,
        order: OrderSpec,
        idempotency_key: str,
        now: datetime,
    ) -> dict[str, Any]:
        now = as_utc(now)
        # Fail-closed kill switch check: missing config => no orders allowed.
        ks_file = self._kill_switch_file
        if not ks_file:
            raise ExecutionError(
                "KILL_SWITCH_UNCONFIGURED",
                "KILL_SWITCH_FILE is not configured; failing closed",
                status=503,
            )
        if os.path.exists(ks_file):
            # Parse the file; any unreadable/invalid file fails closed.
            try:
                with open(ks_file, encoding="utf-8") as fh:
                    payload = json.load(fh)
            except (OSError, ValueError) as exc:
                raise ExecutionError(
                    "KILL_SWITCH_ACTIVE", f"kill switch file unreadable: {exc}", status=409
                ) from exc
            state = (
                str(payload.get("state", "no_new_orders")) if isinstance(payload, dict) else "no_new_orders"
            )
            is_entry_intent = intent.intent_type is IntentType.ENTRY
            if state != "up" and (is_entry_intent or state not in {"no_new_orders", "up"}):
                raise ExecutionError("KILL_SWITCH_ACTIVE", "kill switch is active", status=409)
        if not self._adapter.connected():
            raise ExecutionError("VENUE_DISCONNECTED", "venue is not connected", status=503)
        if idempotency_key != decision.decision_ref or idempotency_key != intent.idempotency_key:
            raise ExecutionError(
                "IDEMPOTENCY_KEY_MISMATCH",
                "Idempotency-Key header must equal RiskDecision.decision_ref and intent idempotency key",
            )
        if decision.portfolio_id != intent.portfolio_id or decision.account_id != intent.account_id:
            raise ExecutionError(
                "DECISION_INTENT_MISMATCH", "decision does not match intent portfolio/account"
            )
        if decision.intent_hash is None or decision.intent_hash != trade_intent_hash(intent, order):
            raise ExecutionError(
                "DECISION_INTENT_MISMATCH", "risk decision does not match the trade intent", status=422
            )
        if decision.verdict is RiskVerdict.REJECT:
            raise ExecutionError(
                "RISK_REJECTED", f"risk rejected: {','.join(decision.reason_codes)}", status=422
            )
        if decision.approved_quantity is None or decision.approved_quantity <= 0:
            raise ExecutionError("INVALID_QUANTITY", "approved_quantity must be positive")
        is_entry = intent.intent_type is IntentType.ENTRY
        if is_entry and order.reduce_only:
            raise ExecutionError("ENTRY_REDUCE_ONLY", "entry orders must not be reduce_only")
        if not is_entry and not order.reduce_only:
            raise ExecutionError(
                "EXIT_REQUIRES_REDUCE_ONLY", "exit/reduce/flatten orders must be reduce_only"
            )
        if intent.intent_type is IntentType.FLATTEN:
            if intent.position_id is None:
                raise ExecutionError(
                    "FLATTEN_POSITION_REQUIRED", "flatten intent must bind an exact position"
                )
            if order.order_type is not OrderType.MARKET:
                raise ExecutionError("FLATTEN_MARKET_ONLY", "flatten orders must use market execution")

        with self._engine.connect() as conn:
            existing = (
                conn.execute(
                    text(
                        "SELECT decision_id, intent_type, position_id, portfolio_id, strategy_id, "
                        "strategy_version, instrument_id, side FROM trading.decisions "
                        "WHERE idempotency_key = :k"
                    ),
                    {"k": idempotency_key},
                )
                .mappings()
                .first()
            )
            if existing is not None:
                same_intent = (
                    str(existing["intent_type"]) == intent.intent_type.value
                    and str(existing["portfolio_id"]) == str(intent.portfolio_id)
                    and str(existing["strategy_id"]) == str(intent.strategy_id)
                    and int(existing["strategy_version"]) == intent.strategy_version
                    and str(existing["instrument_id"]) == str(intent.instrument_id)
                    and str(existing["side"]) == intent.side.value
                    and (
                        str(existing["position_id"]) == str(intent.position_id)
                        if intent.intent_type == IntentType.FLATTEN
                        else existing["position_id"] is None
                    )
                )
                if not same_intent:
                    raise ExecutionError(
                        "IDEMPOTENCY_CONFLICT",
                        "idempotency key is already bound to a different trade intent",
                        status=409,
                    )
                row = (
                    conn.execute(
                        text("SELECT order_id, state FROM trading.orders WHERE decision_id = :d"),
                        {"d": str(existing["decision_id"])},
                    )
                    .mappings()
                    .first()
                )
                if row is not None:
                    return {
                        "order_id": UUID(str(row["order_id"])),
                        "state": OrderState(str(row["state"])),
                        "decision_id": UUID(str(existing["decision_id"])),
                        "idempotent_replay": True,
                    }
            if intent.intent_type is IntentType.FLATTEN:
                position = (
                    conn.execute(
                        text(
                            "SELECT portfolio_id, account_id, instrument_id, strategy_id, strategy_version, "
                            "side, quantity, state FROM trading.positions WHERE position_id = :pid"
                        ),
                        {"pid": str(intent.position_id), "pfid": str(intent.portfolio_id)},
                    )
                    .mappings()
                    .first()
                )
                if position is None or str(position["state"]) == PositionState.CLOSED.value:
                    raise ExecutionError(
                        "FLATTEN_POSITION_NOT_OPEN", "flatten position is not open", status=409
                    )
                expected_side = closing_side_for_position(str(position["side"]))
                if (
                    str(position["portfolio_id"]) != str(intent.portfolio_id)
                    or str(position["account_id"]) != str(intent.account_id)
                    or str(position["instrument_id"]) != str(intent.instrument_id)
                    or str(position["strategy_id"]) != str(intent.strategy_id)
                    or int(position["strategy_version"]) != intent.strategy_version
                    or intent.side.value != expected_side
                ):
                    raise ExecutionError(
                        "FLATTEN_POSITION_MISMATCH",
                        "signed flatten intent does not match the selected position",
                        status=422,
                    )
                if decision.approved_quantity is None or decision.approved_quantity > Decimal(
                    str(position["quantity"])
                ):
                    raise ExecutionError(
                        "FLATTEN_QUANTITY_EXCEEDS_POSITION",
                        "risk-approved quantity exceeds the currently open position",
                        status=422,
                    )
                attempts = (
                    conn.execute(
                        text(
                            "SELECT d.idempotency_key, COALESCE((d.signal ->> 'flatten_attempt')::integer, 0) AS attempt, "
                            "o.state FROM trading.decisions d JOIN trading.orders o ON o.decision_id = d.decision_id "
                            "WHERE d.intent_type = 'flatten' AND d.portfolio_id = :pfid "
                            "AND COALESCE(d.position_id::text, d.signal ->> 'position_id') = :pid "
                            "ORDER BY attempt DESC, d.created_at DESC"
                        ),
                        {"pid": str(intent.position_id), "pfid": str(intent.portfolio_id)},
                    )
                    .mappings()
                    .all()
                )
                active = [
                    row
                    for row in attempts
                    if str(row["state"])
                    in {"RISK_APPROVED", "SUBMITTING", "UNKNOWN_SUBMIT", "ACKNOWLEDGED", "PARTIALLY_FILLED"}
                ]
                if active:
                    raise ExecutionError(
                        "FLATTEN_ATTEMPT_ACTIVE",
                        "an unresolved flatten attempt already exists for this position",
                        status=409,
                    )
                expected_attempt = int(attempts[0]["attempt"]) + 1 if attempts else 0
                if intent.flatten_attempt != expected_attempt:
                    raise ExecutionError(
                        "FLATTEN_ATTEMPT_SEQUENCE",
                        f"expected flatten attempt {expected_attempt}, received {intent.flatten_attempt}",
                        status=409,
                    )
                if attempts and str(attempts[0]["state"]) not in {"REJECTED", "CANCELED"}:
                    raise ExecutionError(
                        "FLATTEN_RECONCILIATION_REQUIRED",
                        "previous flatten attempt requires venue reconciliation before retry",
                        status=409,
                    )
            locked = self._lock_reason(
                conn,
                intent.account_id,
                allow_unprotected_exit=intent.intent_type is IntentType.FLATTEN,
            )
            if locked is not None:
                raise ExecutionError("ACCOUNT_LOCKED", locked, status=409)
            instrument = (
                conn.execute(
                    text(
                        "SELECT symbol, contract_size, quote_ccy FROM market_data.instruments WHERE instrument_id = :iid"
                    ),
                    {"iid": str(intent.instrument_id)},
                )
                .mappings()
                .first()
            )
            if instrument is None:
                raise ExecutionError(
                    "INSTRUMENT_NOT_FOUND", f"instrument not found: {intent.instrument_id}", status=404
                )
            account = (
                conn.execute(
                    text("SELECT venue_account_ref, status FROM core.accounts WHERE account_id = :aid"),
                    {"aid": str(intent.account_id)},
                )
                .mappings()
                .first()
            )
            if account is None:
                raise ExecutionError(
                    "ACCOUNT_NOT_FOUND", f"account not found: {intent.account_id}", status=404
                )
            if str(account["status"]) != "enabled":
                raise ExecutionError("ACCOUNT_NOT_ENABLED", "account is not enabled")

        symbol = str(instrument["symbol"])
        account_ref = str(account["venue_account_ref"])
        quantity = decision.approved_quantity
        order_id = uuid7(now)
        decision_id = uuid7(now)
        meta_training_row_id = intent.signal.get("meta_training_row_id")
        meta_inference_id = intent.signal.get("meta_inference_id")
        if intent.intent_type is not IntentType.ENTRY and (
            meta_training_row_id is not None or meta_inference_id is not None
        ):
            raise ExecutionError(
                "META_EVIDENCE_ENTRY_ONLY",
                "MetaTrainingRow and inference lineage must be attached to the originating entry decision",
            )
        try:
            meta_training_row_id = str(UUID(str(meta_training_row_id))) if meta_training_row_id else None
            meta_inference_id = str(UUID(str(meta_inference_id))) if meta_inference_id else None
        except ValueError as exc:
            raise ExecutionError(
                "META_EVIDENCE_ID_INVALID", "MetaLearner evidence IDs must be UUIDs"
            ) from exc
        if meta_inference_id is not None and meta_training_row_id is None:
            raise ExecutionError(
                "META_EVIDENCE_LINK_MISSING", "meta inference requires its exact training row"
            )
        if intent.intent_type is not IntentType.ENTRY and intent.position_id is None:
            raise ExecutionError(
                "POSITION_ID_REQUIRED", "exit/reduce/flatten decisions must bind an exact position"
            )
        with self._engine.begin() as conn:
            if meta_training_row_id is not None:
                meta_row = (
                    conn.execute(
                        text("SELECT instrument_id, as_of FROM ml.meta_training_rows WHERE row_id = :row_id"),
                        {"row_id": meta_training_row_id},
                    )
                    .mappings()
                    .first()
                )
                if (
                    meta_row is None
                    or str(meta_row["instrument_id"]) != str(intent.instrument_id)
                    or meta_row["as_of"] != intent.as_of
                ):
                    raise ExecutionError(
                        "META_TRAINING_ROW_SCOPE_MISMATCH",
                        "MetaTrainingRow must match the exact decision instrument and as_of",
                    )
                if meta_inference_id is not None:
                    inference = (
                        conn.execute(
                            text(
                                "SELECT row_id, status FROM ml.meta_inference_logs WHERE inference_id = :id"
                            ),
                            {"id": meta_inference_id},
                        )
                        .mappings()
                        .first()
                    )
                    if (
                        inference is None
                        or str(inference["row_id"]) != meta_training_row_id
                        or inference["status"] != "available"
                    ):
                        raise ExecutionError(
                            "META_INFERENCE_SCOPE_MISMATCH",
                            "MetaInferenceLog must be available and bound to the exact MetaTrainingRow",
                        )
            if intent.position_id is not None:
                bound_position = (
                    conn.execute(
                        text(
                            "SELECT instrument_id, account_id, strategy_id, side, quantity, state "
                            "FROM trading.positions WHERE position_id = :position_id FOR UPDATE"
                        ),
                        {"position_id": str(intent.position_id)},
                    )
                    .mappings()
                    .first()
                )
                expected_close_side = "sell" if bound_position and bound_position["side"] == "long" else "buy"
                if (
                    bound_position is None
                    or str(bound_position["instrument_id"]) != str(intent.instrument_id)
                    or str(bound_position["account_id"]) != str(intent.account_id)
                    or str(bound_position["strategy_id"]) != str(intent.strategy_id)
                    or str(bound_position["state"]) == PositionState.CLOSED.value
                    or intent.side.value != expected_close_side
                ):
                    raise ExecutionError(
                        "POSITION_SCOPE_MISMATCH",
                        "exit intent must bind the exact open position, instrument, account, strategy and closing side",
                    )
            conn.execute(
                text(
                    "INSERT INTO trading.decisions (decision_id, strategy_id, strategy_version, portfolio_id, "
                    "instrument_id, position_id, meta_training_row_id, meta_inference_id, side, intent_type, "
                    "signal_bar_ts, idempotency_key, signal, risk_decision_id, quantity, entry_ref_price, "
                    "stop_price, take_profit, as_of, created_at) "
                    "VALUES (:did, :sid, :sv, :pid, :iid, :position_id, :meta_training_row_id, :meta_inference_id, "
                    ":side, :itype, :bar, :key, CAST(:signal AS jsonb), :rid, :qty, :ref, :stop, :tp, :as_of, :created_at)"
                ),
                {
                    "did": str(decision_id),
                    "sid": str(intent.strategy_id),
                    "sv": intent.strategy_version,
                    "pid": str(intent.portfolio_id),
                    "iid": str(intent.instrument_id),
                    "position_id": str(intent.position_id) if intent.position_id is not None else None,
                    "meta_training_row_id": meta_training_row_id,
                    "meta_inference_id": meta_inference_id,
                    "side": intent.side.value,
                    "itype": intent.intent_type.value,
                    "bar": intent.signal_bar_ts,
                    "key": idempotency_key,
                    "signal": json.dumps(
                        {
                            **intent.signal,
                            "position_id": str(intent.position_id),
                            "flatten_attempt": intent.flatten_attempt,
                        }
                        if intent.intent_type is IntentType.FLATTEN and intent.position_id is not None
                        else intent.signal,
                        sort_keys=True,
                        default=str,
                    ),
                    "rid": str(decision.risk_decision_id),
                    "qty": str(quantity),
                    "ref": str(intent.entry_ref_price),
                    "stop": str(intent.stop_price) if intent.stop_price is not None else None,
                    "tp": str(intent.take_profit_price) if intent.take_profit_price is not None else None,
                    "as_of": intent.as_of,
                    "created_at": now,
                },
            )
            insert_order_row(
                conn,
                order_id=order_id,
                decision_id=decision_id,
                account_id=intent.account_id,
                symbol=symbol,
                side=intent.side.value,
                order_type=order.order_type.value,
                quantity=quantity,
                limit_price=order.limit_price,
                stop_price=intent.stop_price
                if order.order_type in {OrderType.STOP, OrderType.STOP_LIMIT}
                else None,
                time_in_force=order.time_in_force.value,
                reduce_only=order.reduce_only,
                occurred_at=now,
                actor=EXECUTION_ACTOR,
                audit_action="order.created",
            )
            if intent.intent_type is IntentType.FLATTEN and intent.position_id is not None:
                set_position_state(
                    conn,
                    position_id=intent.position_id,
                    event=PositionEvent.EXIT_SENT,
                    occurred_at=now,
                    audit_action="position.exiting",
                    payload={
                        "reason": intent.signal.get("reason", "SIGNED_FLATTEN"),
                        "position_id": str(intent.position_id),
                        "order_id": str(order_id),
                    },
                )
            transition_order_state(
                conn,
                order_id=order_id,
                expected=OrderState.RISK_APPROVED,
                event=OrderEvent.SEND,
                occurred_at=now,
                audit_action="order.sent",
                payload={"decision_id": str(decision_id), "risk_decision_id": str(decision.risk_decision_id)},
            )

        request = OrderRequest(
            client_order_id=str(order_id),
            account_ref=account_ref,
            symbol=symbol,
            side=intent.side.value,
            order_type=order.order_type.value,
            quantity=quantity,
            limit_price=order.limit_price,
            stop_price=intent.stop_price
            if order.order_type in {OrderType.STOP, OrderType.STOP_LIMIT}
            else None,
            time_in_force=order.time_in_force.value,
            reduce_only=order.reduce_only,
            reference_price=intent.entry_ref_price,
            contract_size=Decimal(str(instrument["contract_size"])),
            fee_currency=str(instrument["quote_ccy"]),
        )
        outcome = self._dispatch(order_id, request, now=now)
        if (
            outcome.state is OrderState.ACKNOWLEDGED
            and outcome.ack is not None
            and outcome.ack.fill is not None
        ):
            self._apply_fill(order_id, outcome.ack.fill, now=now)
        return {
            "order_id": order_id,
            "state": self._order_state(order_id),
            "decision_id": decision_id,
            "idempotent_replay": False,
        }

    # ------------------------------------------------------------- venue call

    def _dispatch(self, order_id: UUID, request: OrderRequest, *, now: datetime) -> _Outcome:
        """Call the venue once and persist ack/timeout/reject. Never resends."""
        try:
            ack = self._adapter.submit(request, now=now)
        except VenueTimeout:
            with self._engine.begin() as conn:
                transition_order_state(
                    conn,
                    order_id=order_id,
                    expected=OrderState.SUBMITTING,
                    event=OrderEvent.TIMEOUT,
                    occurred_at=now,
                    audit_action="order.unknown_submit",
                    payload={"reason": "venue_timeout", "client_order_id": request.client_order_id},
                )
            return _Outcome(OrderState.UNKNOWN_SUBMIT)
        except Exception as exc:  # unknown outcome must never trigger a resend
            with self._engine.begin() as conn, contextlib.suppress(StaleTransition):
                transition_order_state(
                    conn,
                    order_id=order_id,
                    expected=OrderState.SUBMITTING,
                    event=OrderEvent.TIMEOUT,
                    occurred_at=now,
                    audit_action="order.unknown_submit",
                    payload={"reason": f"internal_error:{type(exc).__name__}"},
                )
            return _Outcome(OrderState.UNKNOWN_SUBMIT)

        if ack.state == "REJECTED":
            with self._engine.begin() as conn:
                transition_order_state(
                    conn,
                    order_id=order_id,
                    expected=OrderState.SUBMITTING,
                    event=OrderEvent.VENUE_REJECT,
                    occurred_at=now,
                    audit_action="order.rejected",
                    payload={"reject_code": ack.reject_code or "VENUE_REJECT"},
                )
            self._release_risk_reservation_for_order(
                order_id, status="released", reason="venue_rejected", now=now
            )
            return _Outcome(OrderState.REJECTED, reject_code=ack.reject_code or "VENUE_REJECT")
        with self._engine.begin() as conn:
            transition_order_state(
                conn,
                order_id=order_id,
                expected=OrderState.SUBMITTING,
                event=OrderEvent.ACK,
                occurred_at=now,
                audit_action="order.acked",
                payload={"venue_order_id": ack.venue_order_id, "venue_state": ack.state},
                venue_order_id=ack.venue_order_id,
            )
        return _Outcome(OrderState.ACKNOWLEDGED, ack=ack)

    # ------------------------------------------------------------------- fills

    def _apply_fill(self, order_id: UUID, fill: VenueFill, *, now: datetime) -> OrderState:
        now = as_utc(now)
        fill_at = as_utc(fill.filled_at) if fill.filled_at is not None else now
        needs_protection = False
        closed_account: tuple[UUID, str, UUID] | None = None
        with self._engine.begin() as conn:
            row = (
                conn.execute(
                    text(
                        "SELECT o.order_id, o.decision_id, o.account_id, o.symbol, o.side, o.quantity, "
                        "o.filled_quantity, o.reduce_only, o.state, d.strategy_id, d.strategy_version, "
                        "d.portfolio_id, d.instrument_id, d.position_id, d.entry_ref_price, d.stop_price, d.take_profit, "
                        "d.intent_type, d.signal "
                        "FROM trading.orders o JOIN trading.decisions d ON d.decision_id = o.decision_id "
                        "WHERE o.order_id = :id FOR UPDATE OF o"
                    ),
                    {"id": str(order_id)},
                )
                .mappings()
                .first()
            )
            if row is None:
                raise LookupError(f"order not found: {order_id}")
            duplicate = conn.execute(
                text("SELECT 1 FROM trading.fills WHERE order_id = :o AND venue_fill_id = :f"),
                {"o": str(order_id), "f": fill.venue_fill_id},
            ).first()
            if duplicate is not None:
                return OrderState(str(row["state"]))
            current = OrderState(str(row["state"]))
            if current not in {OrderState.ACKNOWLEDGED, OrderState.PARTIALLY_FILLED}:
                raise StaleTransition(f"cannot apply fill to order in state {current}")
            if fill.quantity <= 0:
                raise ExecutionError("INVALID_FILL", "fill quantity must be positive")
            quantity = Decimal(str(row["quantity"]))
            filled_before = Decimal(str(row["filled_quantity"]))
            new_filled = filled_before + fill.quantity
            if new_filled > quantity:
                raise ExecutionError("OVERFILL", "fill exceeds order quantity")
            ref = Decimal(str(row["entry_ref_price"])) if row["entry_ref_price"] is not None else fill.price
            slippage: Decimal | None = None
            if ref > 0:
                diff = (fill.price - ref) if str(row["side"]) == "buy" else (ref - fill.price)
                slippage = (diff / ref * Decimal("10000")).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
            fill_id = uuid7(fill_at)
            conn.execute(
                text(
                    "INSERT INTO trading.fills (fill_id, order_id, venue_fill_id, quantity, price, fee, "
                    "fee_currency, fee_reported, slippage_bps, filled_at, received_at) "
                    "VALUES (:fid, :oid, :vfid, :qty, :price, :fee, :ccy, :fee_reported, :slip, :at, :received_at)"
                ),
                {
                    "fid": str(fill_id),
                    "oid": str(order_id),
                    "vfid": fill.venue_fill_id,
                    "qty": str(fill.quantity),
                    "price": str(fill.price),
                    "fee": str(fill.fee),
                    "ccy": fill.fee_currency,
                    "fee_reported": fill.fee_reported,
                    "slip": str(slippage) if slippage is not None else None,
                    "at": fill_at,
                    "received_at": now,
                },
            )
            event = OrderEvent.FULL_FILL if new_filled == quantity else OrderEvent.PARTIAL_FILL
            transition_order_state(
                conn,
                order_id=order_id,
                expected=current,
                event=event,
                occurred_at=fill_at,
                audit_action="order.fill.recorded",
                payload={
                    "fill_id": str(fill_id),
                    "venue_fill_id": fill.venue_fill_id,
                    "quantity": str(fill.quantity),
                    "price": str(fill.price),
                    "fee": str(fill.fee),
                    "fee_currency": fill.fee_currency,
                    "fee_reported": fill.fee_reported,
                    "received_at": now.isoformat(),
                    "slippage_bps": str(slippage) if slippage is not None else None,
                },
                filled_quantity=new_filled,
            )
            enqueue_outbox(
                conn,
                subject="trading.fill.recorded",
                payload={
                    "fill_id": str(fill_id),
                    "order_id": str(order_id),
                    "qty": str(fill.quantity),
                    "price": str(fill.price),
                    "fee": str(fill.fee),
                    "slippage_bps": str(slippage) if slippage is not None else None,
                    "filled_at": fill_at.isoformat(),
                },
                created_at=fill_at,
            )
            account_id = UUID(str(row["account_id"]))
            instrument_id = UUID(str(row["instrument_id"]))
            strategy_id = UUID(str(row["strategy_id"]))
            strategy_version = int(row["strategy_version"])
            reduce_only = bool(row["reduce_only"])
            pos_row = (
                conn.execute(
                    text(
                        "SELECT position_id, side, quantity, avg_entry_price, stop_price, realized_pnl, state "
                        "FROM trading.positions WHERE account_id = :aid AND instrument_id = :iid "
                        "AND strategy_id = :sid AND strategy_version = :sv AND state <> 'CLOSED' "
                        "AND (CAST(:bound_position_id AS uuid) IS NULL OR position_id = CAST(:bound_position_id AS uuid)) "
                        "FOR UPDATE"
                    ),
                    {
                        "aid": str(account_id),
                        "iid": str(instrument_id),
                        "sid": str(strategy_id),
                        "sv": strategy_version,
                        "bound_position_id": str(row["position_id"])
                        if row["position_id"] is not None
                        else None,
                    },
                )
                .mappings()
                .first()
            )
            if not reduce_only:
                if pos_row is None:
                    stop = row["stop_price"]
                    if stop is None:
                        raise ExecutionError(
                            "NO_STOP_PRICE",
                            "entry fill without stop_price would open an unprotected position",
                        )
                    position_id = uuid7(fill_at)
                    position_state = PositionState.PENDING_PROTECTION
                    conn.execute(
                        text(
                            "INSERT INTO trading.positions (position_id, portfolio_id, account_id, "
                            "instrument_id, strategy_id, strategy_version, entry_decision_id, side, quantity, "
                            "avg_entry_price, stop_price, take_profit_price, trailing_config, state, opened_at, realized_pnl) "
                            "VALUES (:pid, :pfid, :aid, :iid, :sid, :sv, :entry_decision_id, :side, :qty, :avg, "
                            ":stop, :tp, NULL, :state, :opened, 0)"
                        ),
                        {
                            "pid": str(position_id),
                            "pfid": str(row["portfolio_id"]),
                            "aid": str(account_id),
                            "iid": str(instrument_id),
                            "sid": str(strategy_id),
                            "sv": strategy_version,
                            "entry_decision_id": str(row["decision_id"]),
                            "side": position_side_for_order(str(row["side"])),
                            "qty": str(new_filled),
                            "avg": str(fill.price.quantize(_EIGHT, rounding=ROUND_HALF_UP)),
                            "stop": str(stop),
                            "tp": str(row["take_profit"]) if row["take_profit"] is not None else None,
                            "state": position_state.value,
                            "opened": fill_at,
                        },
                    )
                    conn.execute(
                        text(
                            "INSERT INTO trading.position_fill_links (fill_id, position_id, decision_id, role) "
                            "VALUES (:fill_id, :position_id, :decision_id, :role)"
                        ),
                        {
                            "fill_id": str(fill_id),
                            "position_id": str(position_id),
                            "decision_id": str(row["decision_id"]),
                            "role": "entry",
                        },
                    )
                    append_audit(
                        conn,
                        actor=EXECUTION_ACTOR,
                        action="position.opened",
                        subject_type="position",
                        subject_id=str(position_id),
                        payload={
                            "position_id": str(position_id),
                            "quantity": str(new_filled),
                            "stop_price": str(stop),
                            "state": position_state.value,
                        },
                        occurred_at=fill_at,
                    )
                    enqueue_outbox(
                        conn,
                        subject="trading.position.changed",
                        payload={
                            "position_id": str(position_id),
                            "state": position_state.value,
                            "quantity": str(new_filled),
                            "stop_price": str(stop),
                            "occurred_at": fill_at.isoformat(),
                        },
                        created_at=fill_at,
                    )
                    needs_protection = True
                else:
                    pos_qty = Decimal(str(pos_row["quantity"]))
                    pos_avg = Decimal(str(pos_row["avg_entry_price"]))
                    total_qty = pos_qty + fill.quantity
                    new_avg = ((pos_avg * pos_qty + fill.price * fill.quantity) / total_qty).quantize(
                        _EIGHT, rounding=ROUND_HALF_UP
                    )
                    conn.execute(
                        text(
                            "UPDATE trading.positions SET quantity = :q, avg_entry_price = :avg "
                            "WHERE position_id = :id"
                        ),
                        {"q": str(total_qty), "avg": str(new_avg), "id": str(pos_row["position_id"])},
                    )
                    conn.execute(
                        text(
                            "INSERT INTO trading.position_fill_links (fill_id, position_id, decision_id, role) "
                            "VALUES (:fill_id, :position_id, :decision_id, :role)"
                        ),
                        {
                            "fill_id": str(fill_id),
                            "position_id": str(pos_row["position_id"]),
                            "decision_id": str(row["decision_id"]),
                            "role": "entry",
                        },
                    )
                    append_audit(
                        conn,
                        actor=EXECUTION_ACTOR,
                        action="position.increased",
                        subject_type="position",
                        subject_id=str(pos_row["position_id"]),
                        payload={
                            "position_id": str(pos_row["position_id"]),
                            "quantity": str(total_qty),
                            "avg_entry_price": str(new_avg),
                        },
                        occurred_at=fill_at,
                    )
                    enqueue_outbox(
                        conn,
                        subject="trading.position.changed",
                        payload={
                            "position_id": str(pos_row["position_id"]),
                            "state": str(pos_row["state"]),
                            "quantity": str(total_qty),
                            "stop_price": str(pos_row["stop_price"]),
                            "occurred_at": fill_at.isoformat(),
                        },
                        created_at=fill_at,
                    )
                    if PositionState(str(pos_row["state"])) in {
                        PositionState.PENDING_PROTECTION,
                        PositionState.ERROR_UNPROTECTED,
                        PositionState.OPEN_PROTECTED,
                    }:
                        needs_protection = True
            elif pos_row is not None:
                pos_qty = Decimal(str(pos_row["quantity"]))
                pos_avg = Decimal(str(pos_row["avg_entry_price"]))
                if fill.quantity > pos_qty:
                    raise ExecutionError("EXIT_OVERFILL", "exit fill exceeds position quantity")
                close_qty = fill.quantity
                pos_side = str(pos_row["side"])
                fill_side = str(row["side"])
                if pos_side == "long" and fill_side == "sell":
                    movement = fill.price - pos_avg
                elif pos_side == "short" and fill_side == "buy":
                    movement = pos_avg - fill.price
                else:
                    raise ExecutionError("EXIT_SIDE_MISMATCH", "exit fill side does not match position")
                realized = movement * close_qty - fill.fee
                remaining = pos_qty - close_qty
                prior_realized = Decimal(str(pos_row["realized_pnl"]))
                position_uuid = UUID(str(pos_row["position_id"]))
                conn.execute(
                    text(
                        "INSERT INTO trading.position_fill_links (fill_id, position_id, decision_id, role) "
                        "VALUES (:fill_id, :position_id, :decision_id, :role)"
                    ),
                    {
                        "fill_id": str(fill_id),
                        "position_id": str(position_uuid),
                        "decision_id": str(row["decision_id"]),
                        "role": "exit",
                    },
                )
                if remaining <= 0:
                    conn.execute(
                        text(
                            "UPDATE trading.positions SET quantity = 0, realized_pnl = :r, closed_at = :at "
                            "WHERE position_id = :id"
                        ),
                        {
                            "r": str(prior_realized + realized),
                            "at": fill_at,
                            "id": str(position_uuid),
                        },
                    )
                    set_position_state(
                        conn,
                        position_id=position_uuid,
                        event=PositionEvent.FULL_CLOSE,
                        occurred_at=fill_at,
                        audit_action="position.closed",
                        payload={
                            "realized_pnl": str(realized),
                            "exit_price": str(fill.price),
                            "quantity_closed": str(close_qty),
                        },
                    )
                    closed_account = (account_id, str(row["symbol"]), UUID(str(row["strategy_id"])))
                else:
                    conn.execute(
                        text(
                            "UPDATE trading.positions SET quantity = :q, realized_pnl = :r "
                            "WHERE position_id = :id"
                        ),
                        {"q": str(remaining), "r": str(prior_realized + realized), "id": str(position_uuid)},
                    )
                    set_position_state(
                        conn,
                        position_id=position_uuid,
                        event=PositionEvent.PARTIAL_CLOSE,
                        occurred_at=fill_at,
                        audit_action="position.reduced",
                        payload={
                            "realized_pnl": str(realized),
                            "exit_price": str(fill.price),
                            "quantity_closed": str(close_qty),
                        },
                    )
            elif reduce_only:
                raise ExecutionError(
                    "EXIT_POSITION_NOT_FOUND",
                    "reduce-only fill is not bound to an open position",
                )
        if not reduce_only:
            self._release_risk_reservation_for_order(
                order_id, status="consumed", reason="filled", now=fill_at
            )
        if needs_protection:
            with self._engine.connect() as conn:
                decision_id = conn.execute(
                    text("SELECT decision_id FROM trading.orders WHERE order_id = :id"),
                    {"id": str(order_id)},
                ).scalar()
            if decision_id is not None:
                self._ensure_protective_stop(UUID(str(decision_id)), now=now)
        if closed_account is not None:
            self._cancel_resting_stops(
                closed_account[0], closed_account[1], strategy_id=closed_account[2], now=now
            )
        return self._order_state(order_id)

    # ----------------------------------------------------------- protection

    def _ensure_protective_stop(self, decision_id: UUID, *, now: datetime) -> None:
        """Place the reduce_only protective stop after an entry fill (docs/05 §1, §2)."""
        now = as_utc(now)
        entry: Any = None
        key = ""
        prot_order_id: UUID | None = None
        account_ref = ""
        symbol = ""
        prot_side = ""
        quantity = Decimal("0")
        stop_price = Decimal("0")
        ref_price = Decimal("0")
        with self._engine.begin() as conn:
            entry = (
                conn.execute(
                    text(
                        "SELECT o.account_id, o.symbol, o.side, o.quantity, d.idempotency_key, d.stop_price, "
                        "d.entry_ref_price FROM trading.orders o "
                        "JOIN trading.decisions d ON d.decision_id = o.decision_id "
                        "WHERE o.decision_id = :did AND o.reduce_only = FALSE"
                    ),
                    {"did": str(decision_id)},
                )
                .mappings()
                .first()
            )
            if entry is None:
                return
            key = protective_order_key(str(entry["idempotency_key"]), "sl")
            prot_order_id = uuid5(_NS, key)
            existing = (
                conn.execute(
                    text(
                        "SELECT order_id, state FROM trading.orders WHERE decision_id = :did "
                        "AND reduce_only = TRUE AND order_type IN ('stop','stop_limit')"
                    ),
                    {"did": str(decision_id)},
                )
                .mappings()
                .first()
            )
            if existing is not None:
                existing_state = str(existing["state"])
                if existing_state == OrderState.ACKNOWLEDGED.value:
                    existing_qty = conn.execute(
                        text("SELECT quantity FROM trading.orders WHERE order_id = :id"),
                        {"id": str(existing["order_id"])},
                    ).scalar()
                    position_qty = conn.execute(
                        text(
                            "SELECT quantity FROM trading.positions WHERE account_id = :aid "
                            "AND instrument_id = (SELECT instrument_id FROM trading.decisions WHERE decision_id = :did) "
                            "AND strategy_id = (SELECT strategy_id FROM trading.decisions WHERE decision_id = :did) "
                            "AND strategy_version = (SELECT strategy_version FROM trading.decisions WHERE decision_id = :did) "
                            "AND state <> 'CLOSED' ORDER BY opened_at DESC LIMIT 1"
                        ),
                        {"aid": str(entry["account_id"]), "did": str(decision_id)},
                    ).scalar()
                    position = (
                        conn.execute(
                            text(
                                "SELECT position_id, state FROM trading.positions WHERE account_id = :aid "
                                "AND instrument_id = (SELECT instrument_id FROM trading.decisions "
                                "WHERE decision_id = :did) "
                                "AND strategy_id = (SELECT strategy_id FROM trading.decisions WHERE decision_id = :did) "
                                "AND strategy_version = (SELECT strategy_version FROM trading.decisions WHERE decision_id = :did) "
                                "AND state <> 'CLOSED' FOR UPDATE"
                            ),
                            {"aid": str(entry["account_id"]), "did": str(decision_id)},
                        )
                        .mappings()
                        .first()
                    )
                    if (
                        position is not None
                        and PositionState(str(position["state"])) is PositionState.PENDING_PROTECTION
                    ):
                        set_position_state(
                            conn,
                            position_id=UUID(str(position["position_id"])),
                            event=PositionEvent.STOP_CONFIRMED,
                            occurred_at=now,
                            audit_action="position.protected",
                            payload={"protective_order_id": str(existing["order_id"])},
                        )
                    # Resize the protective stop when the position quantity changed.
                    if (
                        existing_qty is not None
                        and position_qty is not None
                        and Decimal(str(existing_qty)) == Decimal(str(position_qty))
                    ):
                        return
                    # Cancel the stale protective order before replacing it.
                    self._adapter.cancel(key, now=now)
                    transition_order_state(
                        conn,
                        order_id=UUID(str(existing["order_id"])),
                        expected=OrderState.ACKNOWLEDGED,
                        event=OrderEvent.CANCEL_ACK,
                        occurred_at=now,
                        audit_action="order.canceled",
                        payload={"reason": "protective_resize"},
                    )
                    prot_order_id = uuid7(now)
                else:
                    return
            if entry["stop_price"] is None or entry["entry_ref_price"] is None:
                return
            stop_price = Decimal(str(entry["stop_price"]))
            ref_price = Decimal(str(entry["entry_ref_price"]))
            position_qty_row = conn.execute(
                text(
                    "SELECT quantity FROM trading.positions WHERE account_id = :aid "
                    "AND instrument_id = (SELECT instrument_id FROM trading.decisions WHERE decision_id = :did) "
                    "AND strategy_id = (SELECT strategy_id FROM trading.decisions WHERE decision_id = :did) "
                    "AND strategy_version = (SELECT strategy_version FROM trading.decisions WHERE decision_id = :did) "
                    "AND state <> 'CLOSED' ORDER BY opened_at DESC LIMIT 1"
                ),
                {"aid": str(entry["account_id"]), "did": str(decision_id)},
            ).scalar()
            quantity = (
                Decimal(str(position_qty_row))
                if position_qty_row is not None
                else Decimal(str(entry["quantity"]))
            )
            symbol = str(entry["symbol"])
            prot_side = closing_side_for_position(position_side_for_order(str(entry["side"])))
            account = (
                conn.execute(
                    text("SELECT venue_account_ref FROM core.accounts WHERE account_id = :aid"),
                    {"aid": str(entry["account_id"])},
                )
                .mappings()
                .first()
            )
            if account is None:
                return
            account_ref = str(account["venue_account_ref"])
            insert_order_row(
                conn,
                order_id=prot_order_id,
                decision_id=decision_id,
                account_id=UUID(str(entry["account_id"])),
                symbol=symbol,
                side=prot_side,
                order_type="stop",
                quantity=quantity,
                limit_price=None,
                stop_price=stop_price,
                time_in_force="GTC",
                reduce_only=True,
                occurred_at=now,
                audit_action="order.protective.created",
            )
            transition_order_state(
                conn,
                order_id=prot_order_id,
                expected=OrderState.RISK_APPROVED,
                event=OrderEvent.SEND,
                occurred_at=now,
                audit_action="order.sent",
                payload={"protective": True, "decision_id": str(decision_id)},
            )

        request = OrderRequest(
            client_order_id=key,
            account_ref=account_ref,
            symbol=symbol,
            side=prot_side,
            order_type="stop",
            quantity=quantity,
            stop_price=stop_price,
            reduce_only=True,
            reference_price=ref_price,
        )
        outcome = self._dispatch(prot_order_id, request, now=now)
        if outcome.state is OrderState.ACKNOWLEDGED:
            with self._engine.begin() as conn:
                position = (
                    conn.execute(
                        text(
                            "SELECT p.position_id, p.state FROM trading.positions p "
                            "JOIN trading.decisions d ON d.decision_id = :did "
                            "WHERE p.account_id = :aid AND p.instrument_id = d.instrument_id "
                            "AND p.strategy_id = d.strategy_id AND p.strategy_version = d.strategy_version "
                            "AND p.state <> 'CLOSED' FOR UPDATE OF p"
                        ),
                        {"did": str(decision_id), "aid": str(entry["account_id"])},
                    )
                    .mappings()
                    .first()
                )
                if (
                    position is not None
                    and PositionState(str(position["state"])) is PositionState.PENDING_PROTECTION
                ):
                    set_position_state(
                        conn,
                        position_id=UUID(str(position["position_id"])),
                        event=PositionEvent.STOP_CONFIRMED,
                        occurred_at=now,
                        audit_action="position.protected",
                        payload={"protective_order_id": str(prot_order_id)},
                    )
            if outcome.ack is not None and outcome.ack.fill is not None:
                self._apply_fill(prot_order_id, outcome.ack.fill, now=now)
            return
        # Fail-safe: protective stop could not be confirmed -> flatten immediately (P1 audit).
        failure_position_id: UUID | None = None
        with self._engine.begin() as conn:
            position = (
                conn.execute(
                    text(
                        "SELECT p.position_id, p.state FROM trading.positions p "
                        "JOIN trading.decisions d ON d.decision_id = :did "
                        "WHERE p.account_id = :aid AND p.instrument_id = d.instrument_id "
                        "AND p.strategy_id = d.strategy_id AND p.strategy_version = d.strategy_version "
                        "AND p.state <> 'CLOSED' FOR UPDATE OF p"
                    ),
                    {"did": str(decision_id), "aid": str(entry["account_id"])},
                )
                .mappings()
                .first()
            )
            if position is not None:
                failure_position_id = UUID(str(position["position_id"]))
                if PositionState(str(position["state"])) is PositionState.PENDING_PROTECTION:
                    set_position_state(
                        conn,
                        position_id=failure_position_id,
                        event=PositionEvent.STOP_FAILED,
                        occurred_at=now,
                        audit_action="position.protection_failed",
                        payload={
                            "protective_order_id": str(prot_order_id),
                            "reason": outcome.reject_code or "UNKNOWN_SUBMIT",
                            "severity": "P1",
                        },
                    )
        if failure_position_id is not None:
            with contextlib.suppress(ExecutionError):
                self.flatten_position(
                    failure_position_id,
                    now=now,
                    actor="system:protection-failed",
                    reason="PROTECTION_FAILED",
                )

    def _cancel_resting_stops(
        self, account_id: UUID, symbol: str, *, strategy_id: UUID | None = None, now: datetime
    ) -> None:
        now = as_utc(now)
        params: dict[str, Any] = {"aid": str(account_id), "sym": symbol}
        strategy_filter = ""
        if strategy_id is not None:
            strategy_filter = "AND d.strategy_id = :sid"
            params["sid"] = str(strategy_id)
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    text(
                        "SELECT o.order_id, o.state, o.venue_order_id, d.idempotency_key FROM trading.orders o "
                        "JOIN trading.decisions d ON d.decision_id = o.decision_id "
                        "WHERE o.account_id = :aid AND o.symbol = :sym AND o.reduce_only = TRUE "
                        "AND o.order_type IN ('stop','stop_limit') AND o.state IN "
                        f"{_OPEN_STATES_SQL} {strategy_filter}"
                    ),
                    params,
                )
                .mappings()
                .all()
            )
        for row in rows:
            key = protective_order_key(str(row["idempotency_key"]), "sl")
            vo = row.get("venue_order_id")
            if not self._adapter.cancel(key, now=now, venue_order_id=str(vo) if vo else None):
                continue
            with self._engine.begin() as conn:
                current = (
                    conn.execute(
                        text("SELECT state FROM trading.orders WHERE order_id = :id"),
                        {"id": str(row["order_id"])},
                    )
                    .mappings()
                    .first()
                )
                if current is None:
                    continue
                state_now = OrderState(str(current["state"]))
                if state_now not in {OrderState.ACKNOWLEDGED, OrderState.PARTIALLY_FILLED}:
                    continue
                transition_order_state(
                    conn,
                    order_id=UUID(str(row["order_id"])),
                    expected=state_now,
                    event=OrderEvent.CANCEL_ACK,
                    occurred_at=now,
                    audit_action="order.canceled",
                    payload={"reason": "position_closed"},
                )

    # ---------------------------------------------------------------- cancel

    def cancel_order(
        self,
        order_id: UUID,
        *,
        now: datetime,
        actor: str = "user:operator",
    ) -> dict[str, Any]:
        """Cancel an open order at the venue and persist the cancellation (docs/03 §2.7)."""
        now = as_utc(now)
        with self._engine.begin() as conn:
            row = (
                conn.execute(
                    text(
                        "SELECT o.order_id, o.state, o.reduce_only, o.order_type, o.venue_order_id, "
                        "d.idempotency_key FROM trading.orders o "
                        "JOIN trading.decisions d ON d.decision_id = o.decision_id "
                        "WHERE o.order_id = :id FOR UPDATE"
                    ),
                    {"id": str(order_id)},
                )
                .mappings()
                .first()
            )
        if row is None:
            raise ExecutionError("ORDER_NOT_FOUND", f"order not found: {order_id}", status=404)
        current = OrderState(str(row["state"]))
        if current in TERMINAL_ORDER_STATES:
            raise ExecutionError("ORDER_TERMINAL", f"order is {current}", status=409)
        if current not in {OrderState.ACKNOWLEDGED, OrderState.PARTIALLY_FILLED}:
            raise ExecutionError(
                "ORDER_NOT_CANCELABLE", f"order in state {current} cannot be canceled", status=409
            )
        idempotency_key = str(row["idempotency_key"])
        reduce_only = bool(row["reduce_only"])
        order_type = str(row["order_type"])
        if reduce_only and order_type in {"stop", "stop_limit"}:
            client_order_id = protective_order_key(idempotency_key, "sl")
        else:
            client_order_id = str(order_id)
        venue_order_id = row.get("venue_order_id")
        try:
            cancelled = self._adapter.cancel(
                client_order_id, now=now, venue_order_id=str(venue_order_id) if venue_order_id else None
            )
        except VenueTimeout as exc:
            raise ExecutionError("VENUE_TIMEOUT", "venue did not acknowledge cancel", status=504) from exc
        if not cancelled:
            raise ExecutionError("CANCEL_REJECTED", "venue rejected the cancel request", status=409)
        with self._engine.begin() as conn:
            new_state, _ = transition_order_state(
                conn,
                order_id=order_id,
                expected=current,
                event=OrderEvent.CANCEL_ACK,
                occurred_at=now,
                audit_action="order.canceled",
                payload={"reason": "manual_cancel", "actor": actor},
                actor=actor,
            )
        self._release_risk_reservation_for_order(order_id, status="released", reason="canceled", now=now)
        return {"order_id": str(order_id), "state": new_state}

    # --------------------------------------------------------------- flatten

    def flatten_position(
        self,
        position_id: UUID,
        *,
        now: datetime,
        actor: str = "user:operator",
        reason: str = "MANUAL_FLATTEN",
    ) -> dict[str, Any]:
        """Create a position-bound emergency intent and route it through signed Risk Kernel approval."""
        now = as_utc(now)
        if self._risk_decider is None:
            raise ExecutionError(
                "RISK_DECIDER_UNAVAILABLE",
                "flatten requires an available Risk Kernel decision provider",
                status=503,
            )

        with self._engine.connect() as conn:
            pos = (
                conn.execute(
                    text(
                        "SELECT p.position_id, p.portfolio_id, p.account_id, p.instrument_id, p.strategy_id, "
                        "p.strategy_version, p.side, p.quantity, p.state, p.opened_at, p.avg_entry_price, "
                        "i.symbol, pf.mode "
                        "FROM trading.positions p "
                        "JOIN market_data.instruments i ON i.instrument_id = p.instrument_id "
                        "JOIN core.portfolios pf ON pf.portfolio_id = p.portfolio_id "
                        "WHERE p.position_id = :id"
                    ),
                    {"id": str(position_id)},
                )
                .mappings()
                .first()
            )
            if pos is None:
                raise ExecutionError("POSITION_NOT_FOUND", f"position not found: {position_id}", status=404)
            if str(pos["state"]) == PositionState.CLOSED.value:
                raise ExecutionError("POSITION_CLOSED", "position is already closed", status=409)

            legacy_active = (
                conn.execute(
                    text(
                        "SELECT o.order_id, o.state FROM trading.decisions d "
                        "JOIN trading.orders o ON o.decision_id = d.decision_id "
                        "WHERE d.intent_type = 'flatten' AND d.signal ->> 'position_id' IS NULL "
                        "AND d.portfolio_id = :pid AND d.instrument_id = :iid AND d.strategy_id = :sid "
                        "AND o.account_id = :aid AND o.state IN "
                        "('RISK_APPROVED','SUBMITTING','UNKNOWN_SUBMIT','ACKNOWLEDGED','PARTIALLY_FILLED') "
                        "ORDER BY d.created_at DESC"
                    ),
                    {
                        "pid": str(pos["portfolio_id"]),
                        "iid": str(pos["instrument_id"]),
                        "sid": str(pos["strategy_id"]),
                        "aid": str(pos["account_id"]),
                    },
                )
                .mappings()
                .all()
            )
            if legacy_active:
                raise ExecutionError(
                    "FLATTEN_RECONCILIATION_REQUIRED",
                    "an unbound legacy flatten order is still active; reconcile it before a new flatten",
                    status=409,
                )

            attempts = (
                conn.execute(
                    text(
                        "SELECT d.decision_id, d.idempotency_key, o.order_id, "
                        "COALESCE((d.signal ->> 'flatten_attempt')::integer, 0) AS attempt, o.state "
                        "FROM trading.decisions d JOIN trading.orders o ON o.decision_id = d.decision_id "
                        "WHERE d.intent_type = 'flatten' AND d.portfolio_id = :pfid "
                        "AND COALESCE(d.position_id::text, d.signal ->> 'position_id') = :pid "
                        "ORDER BY attempt DESC, d.created_at DESC, d.decision_id DESC"
                    ),
                    {"pid": str(position_id), "pfid": str(pos["portfolio_id"])},
                )
                .mappings()
                .all()
            )
            active_attempts = [
                row
                for row in attempts
                if str(row["state"])
                in {
                    "RISK_APPROVED",
                    "SUBMITTING",
                    "UNKNOWN_SUBMIT",
                    "ACKNOWLEDGED",
                    "PARTIALLY_FILLED",
                }
            ]
            if len(active_attempts) > 1:
                raise ExecutionError(
                    "FLATTEN_RECONCILIATION_REQUIRED",
                    "multiple active flatten attempts exist for this position",
                    status=409,
                )
            if active_attempts:
                active = active_attempts[0]
                return {
                    "order_id": UUID(str(active["order_id"])),
                    "decision_id": UUID(str(active["decision_id"])),
                    "state": OrderState(str(active["state"])),
                    "idempotent_replay": True,
                }
            elif attempts:
                latest = attempts[0]
                latest_state = str(latest["state"])
                if latest_state not in {"REJECTED", "CANCELED"}:
                    raise ExecutionError(
                        "FLATTEN_RECONCILIATION_REQUIRED",
                        f"previous flatten attempt is {latest_state}; reconcile before retrying",
                        status=409,
                    )
                attempt = int(latest["attempt"]) + 1
            else:
                attempt = 0

            bar = (
                conn.execute(
                    text(
                        "SELECT ts, close FROM market_data.bars WHERE instrument_id = :iid AND ts <= :now "
                        "AND received_at <= :now ORDER BY ts DESC LIMIT 1"
                    ),
                    {"iid": str(pos["instrument_id"]), "now": now},
                )
                .mappings()
                .first()
            )
            reference_price = (
                Decimal(str(bar["close"])) if bar is not None else Decimal(str(pos["avg_entry_price"]))
            )
            signal_bar_ts = bar["ts"] if bar is not None else pos["opened_at"]
            quantity = Decimal(str(pos["quantity"]))
            side = closing_side_for_position(str(pos["side"]))

        intent = TradeIntent(
            portfolio_id=UUID(str(pos["portfolio_id"])),
            account_id=UUID(str(pos["account_id"])),
            mode=str(pos["mode"]),
            strategy_id=UUID(str(pos["strategy_id"])),
            strategy_version=int(pos["strategy_version"]),
            instrument_id=UUID(str(pos["instrument_id"])),
            side=side,
            intent_type=IntentType.FLATTEN,
            signal_bar_ts=signal_bar_ts,
            entry_ref_price=reference_price,
            requested_quantity=quantity,
            position_id=position_id,
            flatten_attempt=attempt,
            emergency_exit=True,
            signal={"reason": reason, "actor": actor},
            as_of=now,
        )
        order = OrderSpec(order_type=OrderType.MARKET, reduce_only=True)
        decision = self._risk_decider(intent, order, now)
        if decision.verdict is RiskVerdict.REJECT:
            raise ExecutionError(
                "RISK_REJECTED",
                f"Risk Kernel rejected flatten: {','.join(decision.reason_codes)}",
                status=422,
            )
        return self.submit_order(
            intent=intent,
            decision=decision,
            order=order,
            idempotency_key=intent.idempotency_key,
            now=now,
        )

    # -------------------------------------------------------- reconciliation

    def _release_risk_reservation_for_order(
        self, order_id: UUID, *, status: str, reason: str, now: datetime
    ) -> None:
        now = as_utc(now)
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    text(
                        "SELECT d.intent_type, d.idempotency_key FROM trading.orders o "
                        "JOIN trading.decisions d ON d.decision_id = o.decision_id "
                        "WHERE o.order_id = :id"
                    ),
                    {"id": str(order_id)},
                )
                .mappings()
                .first()
            )
        if row is None or str(row["intent_type"]) != "entry":
            return
        with self._engine.begin() as conn:
            conn.execute(
                text(
                    "UPDATE risk.risk_reservations SET status = :status, released_at = :at, "
                    "reason = :reason WHERE decision_ref = :ref AND status = 'active'"
                ),
                {
                    "status": status,
                    "at": now,
                    "reason": reason,
                    "ref": str(row["idempotency_key"]),
                },
            )

    def _lock_reason(
        self, conn: Connection, account_id: UUID, *, allow_unprotected_exit: bool = False
    ) -> str | None:
        row = conn.execute(
            text(
                "SELECT order_id FROM trading.orders WHERE account_id = :aid "
                "AND state = 'UNKNOWN_SUBMIT' LIMIT 1"
            ),
            {"aid": str(account_id)},
        ).first()
        if row is not None:
            return "account has an order in UNKNOWN_SUBMIT awaiting reconciliation"
        issue = conn.execute(
            text(
                "SELECT ri.issue_type FROM ops.reconciliation_issues ri "
                "WHERE ri.account_id = :aid AND ri.resolved_at IS NULL "
                "AND NOT ("
                "  :allow_unprotected_exit = TRUE AND ("
                "    ri.issue_type = 'POSITION_UNPROTECTED' OR ("
                "      ri.issue_type IN ('ORDER_HISTORY_NOT_FOUND', 'ORDER_MISSING_AT_VENUE') AND EXISTS ("
                "        SELECT 1 FROM trading.orders o WHERE o.order_id::text = ri.subject_id "
                "        AND o.reduce_only = TRUE AND o.order_type IN ('stop', 'stop_limit')"
                "      )"
                "    )"
                "  )"
                ") LIMIT 1"
            ),
            {"aid": str(account_id), "allow_unprotected_exit": allow_unprotected_exit},
        ).first()
        if issue is not None:
            return f"account has an unresolved reconciliation issue: {issue[0]}"
        return None

    def run_reconciliation(self, *, now: datetime) -> dict[str, Any]:
        now = as_utc(now)
        venue = self._adapter.venue
        with self._engine.connect() as conn:
            accounts = (
                conn.execute(
                    text(
                        "SELECT account_id, venue_account_ref FROM core.accounts "
                        "WHERE venue = :v ORDER BY account_id"
                    ),
                    {"v": venue},
                )
                .mappings()
                .all()
            )
        summary: dict[str, Any] = {"accounts": len(accounts), "unknown_resolved": 0, "issues": 0}
        for acct in accounts:
            account_id = UUID(str(acct["account_id"]))
            ref = str(acct["venue_account_ref"])
            try:
                venue_open = self._adapter.open_orders(ref)
                venue_positions = self._adapter.positions(ref)
            except (VenueAPIError, VenueTimeout) as exc:
                issue = ReconIssue(
                    issue_type="VENUE_API_ERROR",
                    account_id=account_id,
                    subject_id=str(account_id),
                    severity="P1",
                    detail={"error": str(exc)},
                )
                summary["issues"] += self._record_issues(account_id, venue, [issue], now=now)
                continue
            summary["unknown_resolved"] += self._reconcile_unknown(account_id, venue_open, now=now)
            summary["issues"] += self._reconcile_fills(account_id, venue_open, now=now)
            # Reconciliation may create protective orders or update positions.
            # Compare the database against a fresh venue snapshot afterwards.
            try:
                venue_open = self._adapter.open_orders(ref)
                venue_positions = self._adapter.positions(ref)
            except (VenueAPIError, VenueTimeout) as exc:
                issue = ReconIssue(
                    issue_type="VENUE_API_ERROR_AFTER_RECONCILIATION",
                    account_id=account_id,
                    subject_id=str(account_id),
                    severity="P1",
                    detail={"error": str(exc)},
                )
                summary["issues"] += self._record_issues(account_id, venue, [issue], now=now)
                continue
            with self._engine.connect() as conn:
                db_open_rows = (
                    conn.execute(
                        text(
                            "SELECT o.order_id, o.state, o.quantity, o.filled_quantity, o.reduce_only, "
                            "o.order_type, d.idempotency_key FROM trading.orders o "
                            "JOIN trading.decisions d ON d.decision_id = o.decision_id "
                            "WHERE o.account_id = :aid AND o.state IN ('ACKNOWLEDGED','PARTIALLY_FILLED')"
                        ),
                        {"aid": str(account_id)},
                    )
                    .mappings()
                    .all()
                )
                db_positions = (
                    conn.execute(
                        text(
                            "SELECT p.position_id, p.side, p.quantity, i.symbol FROM trading.positions p "
                            "JOIN market_data.instruments i ON i.instrument_id = p.instrument_id "
                            "WHERE p.account_id = :aid AND p.state <> 'CLOSED'"
                        ),
                        {"aid": str(account_id)},
                    )
                    .mappings()
                    .all()
                )
            mirrors = tuple(
                OrderMirror(
                    order_id=UUID(str(r["order_id"])),
                    client_order_id=client_order_key(
                        reduce_only=bool(r["reduce_only"]),
                        order_type=str(r["order_type"]),
                        decision_ref=str(r["idempotency_key"]),
                        order_id=str(r["order_id"]),
                    ),
                    state=str(r["state"]),
                    quantity=Decimal(str(r["quantity"])),
                    filled_quantity=Decimal(str(r["filled_quantity"])),
                )
                for r in db_open_rows
            )
            pos_mirrors = tuple(
                PositionMirror(
                    position_id=UUID(str(r["position_id"])),
                    symbol=str(r["symbol"]),
                    side=str(r["side"]),
                    quantity=Decimal(str(r["quantity"])),
                )
                for r in db_positions
            )
            issues = diff_open_orders(account_id, mirrors, venue_open) + diff_positions(
                account_id, pos_mirrors, venue_positions
            )
            summary["issues"] += self._record_issues(account_id, venue, issues, now=now)
        return summary

    def _execution_history(self, client_order_id: str, *, expected_filled: Decimal) -> tuple[VenueFill, ...]:
        """Load and validate complete, individually identified venue executions."""
        lookup = getattr(self._adapter, "executions", None)
        if not callable(lookup):
            raise VenueAPIError(
                f"{self._adapter.venue} adapter does not expose authoritative execution history"
            )
        fills = tuple(lookup(client_order_id))
        identifiers: set[str] = set()
        total = Decimal("0")
        for fill in fills:
            if (
                not fill.venue_fill_id
                or fill.venue_fill_id in identifiers
                or not fill.quantity.is_finite()
                or fill.quantity <= 0
                or not fill.price.is_finite()
                or fill.price <= 0
                or not fill.fee.is_finite()
                or fill.fee < 0
            ):
                raise VenueAPIError(f"{self._adapter.venue} returned invalid or duplicate execution details")
            identifiers.add(fill.venue_fill_id)
            total += fill.quantity
        if total != expected_filled:
            raise VenueAPIError(
                f"{self._adapter.venue} execution history is incomplete: "
                f"expected {expected_filled}, received {total}"
            )
        return fills

    def _resolve_order_issues(self, account_id: UUID, order_id: UUID, *, now: datetime) -> None:
        with self._engine.begin() as conn:
            rows = (
                conn.execute(
                    text(
                        "SELECT issue_id, issue_type FROM ops.reconciliation_issues "
                        "WHERE account_id = :aid AND subject_id = :sid AND resolved_at IS NULL"
                    ),
                    {"aid": str(account_id), "sid": str(order_id)},
                )
                .mappings()
                .all()
            )
            if not rows:
                return
            conn.execute(
                text(
                    "UPDATE ops.reconciliation_issues SET resolved_at = :at "
                    "WHERE account_id = :aid AND subject_id = :sid AND resolved_at IS NULL"
                ),
                {"at": now, "aid": str(account_id), "sid": str(order_id)},
            )
            append_audit(
                conn,
                actor=EXECUTION_ACTOR,
                action="reconciliation.order_issues.resolved",
                subject_type="order",
                subject_id=str(order_id),
                payload={"resolved_issue_types": [str(row["issue_type"]) for row in rows]},
                occurred_at=now,
            )

    def _reconcile_unknown(self, account_id: UUID, venue_open: tuple[Any, ...], *, now: datetime) -> int:
        # Never hold a database transaction while querying the venue.
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    text(
                        "SELECT o.order_id, o.symbol, o.quantity, o.reduce_only, o.order_type, "
                        "d.idempotency_key FROM trading.orders o "
                        "JOIN trading.decisions d ON d.decision_id = o.decision_id "
                        "WHERE o.account_id = :aid AND o.state = 'UNKNOWN_SUBMIT'"
                    ),
                    {"aid": str(account_id)},
                )
                .mappings()
                .all()
            )

        resolved = 0
        for row in rows:
            order_id = UUID(str(row["order_id"]))
            key = client_order_key(
                reduce_only=bool(row["reduce_only"]),
                order_type=str(row["order_type"]),
                decision_ref=str(row["idempotency_key"]),
                order_id=str(order_id),
            )
            match = next((item for item in venue_open if item.client_order_id == key), None)
            if match is None:
                lookup = getattr(self._adapter, "get_order", None)
                if callable(lookup):
                    try:
                        match = lookup(key, now=now)
                    except (VenueAPIError, VenueTimeout) as exc:
                        self._record_issues(
                            account_id,
                            self._adapter.venue,
                            [
                                ReconIssue(
                                    issue_type="UNKNOWN_SUBMIT_LOOKUP_FAILED",
                                    account_id=account_id,
                                    subject_id=str(order_id),
                                    severity="P1",
                                    detail={
                                        "order_id": str(order_id),
                                        "client_order_id": key,
                                        "error": str(exc),
                                    },
                                )
                            ],
                            now=now,
                        )
                        continue
            if match is None:
                # A successful empty lookup is not enough to prove a timed-out
                # submit never reached the venue. Keep UNKNOWN_SUBMIT fail-closed.
                continue
            expected_symbol = str(row["symbol"])
            expected_quantity = Decimal(str(row["quantity"]))
            if match.symbol != expected_symbol or match.quantity != expected_quantity:
                self._record_issues(
                    account_id,
                    self._adapter.venue,
                    [
                        ReconIssue(
                            issue_type="UNKNOWN_SUBMIT_INSTRUMENT_MISMATCH",
                            account_id=account_id,
                            subject_id=str(order_id),
                            severity="P1",
                            detail={
                                "expected_symbol": expected_symbol,
                                "venue_symbol": match.symbol,
                                "expected_quantity": str(expected_quantity),
                                "venue_quantity": str(match.quantity),
                            },
                        )
                    ],
                    now=now,
                )
                continue

            venue_state = match.state.upper()
            try:
                if match.filled_quantity > 0:
                    fills = self._execution_history(key, expected_filled=match.filled_quantity)
                    # First bind the confirmed venue order to the local order.
                    # Individual fills are then applied through the normal ledger path.
                    with self._engine.begin() as conn:
                        transition_order_state(
                            conn,
                            order_id=order_id,
                            expected=OrderState.UNKNOWN_SUBMIT,
                            event=OrderEvent.RECONCILE_FOUND,
                            occurred_at=now,
                            audit_action="order.reconciled",
                            payload={
                                "venue_order_id": match.venue_order_id,
                                "venue_state": match.state,
                                "venue_filled": str(match.filled_quantity),
                            },
                            venue_order_id=match.venue_order_id,
                            reconcile_filled=Decimal("0"),
                        )
                    for fill in fills:
                        self._apply_fill(order_id, fill, now=now)
                    if venue_state in {"CANCELED", "CANCELLED"}:
                        current = self._order_state(order_id)
                        if current in {OrderState.ACKNOWLEDGED, OrderState.PARTIALLY_FILLED}:
                            with self._engine.begin() as conn:
                                transition_order_state(
                                    conn,
                                    order_id=order_id,
                                    expected=current,
                                    event=OrderEvent.CANCEL_ACK,
                                    occurred_at=now,
                                    audit_action="order.cancel.reconciled",
                                    payload={"venue_order_id": match.venue_order_id},
                                )
                    elif venue_state == "REJECTED":
                        raise VenueAPIError(
                            "venue reports REJECTED after executions; manual terminal-state review required"
                        )
                elif venue_state in {"CANCELED", "CANCELLED", "REJECTED"}:
                    event = (
                        OrderEvent.RECONCILE_CANCELED
                        if venue_state in {"CANCELED", "CANCELLED"}
                        else OrderEvent.RECONCILE_REJECTED
                    )
                    with self._engine.begin() as conn:
                        transition_order_state(
                            conn,
                            order_id=order_id,
                            expected=OrderState.UNKNOWN_SUBMIT,
                            event=event,
                            occurred_at=now,
                            audit_action="order.terminal_state.reconciled",
                            payload={"venue_order_id": match.venue_order_id, "venue_state": match.state},
                            venue_order_id=match.venue_order_id,
                        )
                elif is_unfilled_acknowledged_match(
                    match,
                    expected_symbol=expected_symbol,
                    expected_quantity=expected_quantity,
                ):
                    with self._engine.begin() as conn:
                        transition_order_state(
                            conn,
                            order_id=order_id,
                            expected=OrderState.UNKNOWN_SUBMIT,
                            event=OrderEvent.RECONCILE_FOUND,
                            occurred_at=now,
                            audit_action="order.reconciled",
                            payload={"venue_order_id": match.venue_order_id, "venue_state": match.state},
                            venue_order_id=match.venue_order_id,
                        )
                else:
                    continue
            except (VenueAPIError, VenueTimeout, ExecutionError, StaleTransition) as exc:
                self._record_issues(
                    account_id,
                    self._adapter.venue,
                    [
                        ReconIssue(
                            issue_type="UNKNOWN_SUBMIT_EXECUTION_RECONCILIATION_FAILED",
                            account_id=account_id,
                            subject_id=str(order_id),
                            severity="P1",
                            detail={
                                "order_id": str(order_id),
                                "client_order_id": key,
                                "error": str(exc),
                            },
                        )
                    ],
                    now=now,
                )
                continue
            self._resolve_order_issues(account_id, order_id, now=now)
            resolved += 1
        return resolved

    def _reconcile_fills(self, account_id: UUID, venue_open: tuple[Any, ...], *, now: datetime) -> int:
        """Reconcile authoritative individual executions and terminal order states."""
        issues: list[ReconIssue] = []
        venue_by_client = {item.client_order_id: item for item in venue_open}
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    text(
                        "SELECT o.order_id, o.state, o.symbol, o.quantity, o.filled_quantity, "
                        "o.reduce_only, o.order_type, d.idempotency_key FROM trading.orders o "
                        "JOIN trading.decisions d ON d.decision_id = o.decision_id "
                        "WHERE o.account_id = :aid AND o.state IN ('ACKNOWLEDGED','PARTIALLY_FILLED')"
                    ),
                    {"aid": str(account_id)},
                )
                .mappings()
                .all()
            )
        for row in rows:
            order_id = UUID(str(row["order_id"]))
            key = client_order_key(
                reduce_only=bool(row["reduce_only"]),
                order_type=str(row["order_type"]),
                decision_ref=str(row["idempotency_key"]),
                order_id=str(order_id),
            )
            match = venue_by_client.get(key)
            if match is None:
                lookup = getattr(self._adapter, "get_order", None)
                if callable(lookup):
                    try:
                        match = lookup(key, now=now)
                    except (VenueAPIError, VenueTimeout) as exc:
                        issues.append(
                            ReconIssue(
                                issue_type="FILL_HISTORY_LOOKUP_FAILED",
                                account_id=account_id,
                                subject_id=str(order_id),
                                severity="P1",
                                detail={
                                    "order_id": str(order_id),
                                    "client_order_id": key,
                                    "error": str(exc),
                                },
                            )
                        )
                        continue
            if match is None:
                issues.append(
                    ReconIssue(
                        issue_type="ORDER_HISTORY_NOT_FOUND",
                        account_id=account_id,
                        subject_id=str(order_id),
                        severity="P1",
                        detail={
                            "order_id": str(order_id),
                            "client_order_id": key,
                            "required_action": "verify order in authoritative venue history",
                        },
                    )
                )
                continue
            expected_symbol = str(row["symbol"])
            expected_quantity = Decimal(str(row["quantity"]))
            if match.symbol != expected_symbol or match.quantity != expected_quantity:
                issues.append(
                    ReconIssue(
                        issue_type="ORDER_HISTORY_INSTRUMENT_MISMATCH",
                        account_id=account_id,
                        subject_id=str(order_id),
                        severity="P1",
                        detail={
                            "expected_symbol": expected_symbol,
                            "venue_symbol": match.symbol,
                            "expected_quantity": str(expected_quantity),
                            "venue_quantity": str(match.quantity),
                        },
                    )
                )
                continue

            db_filled = Decimal(str(row["filled_quantity"]))
            venue_filled = match.filled_quantity
            try:
                if venue_filled > db_filled:
                    fills = self._execution_history(key, expected_filled=venue_filled)
                    for fill in fills:
                        self._apply_fill(order_id, fill, now=now)
                elif venue_filled < db_filled:
                    raise VenueAPIError(
                        f"venue cumulative fill regressed: database={db_filled}, venue={venue_filled}"
                    )

                venue_state = match.state.upper()
                current = self._order_state(order_id)
                if venue_state in {"CANCELED", "CANCELLED"} and current in {
                    OrderState.ACKNOWLEDGED,
                    OrderState.PARTIALLY_FILLED,
                }:
                    with self._engine.begin() as conn:
                        transition_order_state(
                            conn,
                            order_id=order_id,
                            expected=current,
                            event=OrderEvent.CANCEL_ACK,
                            occurred_at=now,
                            audit_action="order.cancel.reconciled",
                            payload={"venue_order_id": match.venue_order_id},
                        )
                elif venue_state == "REJECTED" and current is OrderState.ACKNOWLEDGED and db_filled == 0:
                    with self._engine.begin() as conn:
                        transition_order_state(
                            conn,
                            order_id=order_id,
                            expected=current,
                            event=OrderEvent.RECONCILE_REJECTED,
                            occurred_at=now,
                            audit_action="order.reject.reconciled",
                            payload={"venue_order_id": match.venue_order_id},
                        )
                elif venue_state == "FILLED" and current is not OrderState.FILLED:
                    raise VenueAPIError(
                        "venue reports FILLED but local execution ledger has not reached full quantity"
                    )
            except (VenueAPIError, VenueTimeout, ExecutionError, StaleTransition) as exc:
                issues.append(
                    ReconIssue(
                        issue_type="FILL_EXECUTION_RECONCILIATION_FAILED",
                        account_id=account_id,
                        subject_id=str(order_id),
                        severity="P1",
                        detail={"order_id": str(order_id), "client_order_id": key, "error": str(exc)},
                    )
                )
                continue
            self._resolve_order_issues(account_id, order_id, now=now)

        return self._record_issues(account_id, self._adapter.venue, issues, now=now)

    def _record_issues(self, account_id: UUID, venue: str, issues: list[ReconIssue], *, now: datetime) -> int:
        inserted = 0
        with self._engine.begin() as conn:
            for issue in issues:
                existing = conn.execute(
                    text(
                        "SELECT issue_id FROM ops.reconciliation_issues WHERE account_id = :aid "
                        "AND issue_type = :t AND subject_id = :s AND resolved_at IS NULL"
                    ),
                    {"aid": str(account_id), "t": issue.issue_type, "s": issue.subject_id},
                ).first()
                if existing is not None:
                    continue
                conn.execute(
                    text(
                        "INSERT INTO ops.reconciliation_issues (detected_at, account_id, venue, issue_type, "
                        "subject_id, severity, detail) VALUES (:at, :aid, :v, :t, :s, :sev, CAST(:d AS jsonb))"
                    ),
                    {
                        "at": now,
                        "aid": str(account_id),
                        "v": venue,
                        "t": issue.issue_type,
                        "s": issue.subject_id,
                        "sev": issue.severity,
                        "d": json.dumps(issue.detail, sort_keys=True, default=str),
                    },
                )
                append_audit(
                    conn,
                    actor=EXECUTION_ACTOR,
                    action="reconciliation.issue.detected",
                    subject_type="account",
                    subject_id=str(account_id),
                    payload={
                        "issue_type": issue.issue_type,
                        "subject_id": issue.subject_id,
                        "severity": issue.severity,
                        "detail": issue.detail,
                    },
                    occurred_at=now,
                )
                inserted += 1
        return inserted

    def recover_on_startup(self, *, now: datetime) -> dict[str, Any]:
        """Restart recovery (docs/05 §1): reconcile unknown submits and re-protect/flatten."""
        now = as_utc(now)
        venue = self._adapter.venue
        to_unknown = 0
        with self._engine.begin() as conn:
            rows = (
                conn.execute(
                    text(
                        "SELECT o.order_id FROM trading.orders o "
                        "JOIN core.accounts a ON a.account_id = o.account_id "
                        "WHERE a.venue = :v AND o.state = 'SUBMITTING' FOR UPDATE OF o"
                    ),
                    {"v": venue},
                )
                .mappings()
                .all()
            )
            for r in rows:
                transition_order_state(
                    conn,
                    order_id=UUID(str(r["order_id"])),
                    expected=OrderState.SUBMITTING,
                    event=OrderEvent.TIMEOUT,
                    occurred_at=now,
                    audit_action="order.recovery_unknown",
                    payload={"reason": "restart_recovery"},
                )
                to_unknown += 1
        summary = self.run_reconciliation(now=now)
        summary["submitting_to_unknown"] = to_unknown
        with self._engine.connect() as conn:
            positions = (
                conn.execute(
                    text(
                        "SELECT p.position_id, p.account_id, p.state, p.side, p.quantity, i.symbol, a.venue_account_ref "
                        "FROM trading.positions p "
                        "JOIN market_data.instruments i ON i.instrument_id = p.instrument_id "
                        "JOIN core.accounts a ON a.account_id = p.account_id "
                        "WHERE a.venue = :v AND p.state <> 'CLOSED'"
                    ),
                    {"v": venue},
                )
                .mappings()
                .all()
            )
        unprotected = 0
        flattened = 0
        flatten_attempts = 0
        flatten_failures: list[dict[str, str]] = []
        for pos in positions:
            venue_positions = self._adapter.positions(str(pos["venue_account_ref"]))
            venue_match = next(
                (
                    venue_position
                    for venue_position in venue_positions
                    if venue_position.symbol == str(pos["symbol"])
                    and venue_position.side == str(pos["side"])
                    and abs(venue_position.quantity - Decimal(str(pos["quantity"]))) <= _EIGHT
                ),
                None,
            )
            # Never submit a close when the authoritative venue position is absent
            # or its side/size differs from the local mirror. Reconcile first.
            if venue_match is None:
                continue
            open_orders = self._adapter.open_orders(str(pos["venue_account_ref"]))
            protected = any(
                o.reduce_only and o.order_type in {"stop", "stop_limit"} and o.symbol == str(pos["symbol"])
                for o in open_orders
            )
            if protected:
                continue
            unprotected += 1
            with self._engine.begin() as conn:
                existing = conn.execute(
                    text(
                        "SELECT issue_id FROM ops.reconciliation_issues WHERE account_id = :aid "
                        "AND issue_type = 'POSITION_UNPROTECTED' AND subject_id = :s "
                        "AND resolved_at IS NULL"
                    ),
                    {"aid": str(pos["account_id"]), "s": str(pos["position_id"])},
                ).first()
                if existing is None:
                    conn.execute(
                        text(
                            "INSERT INTO ops.reconciliation_issues (detected_at, account_id, venue, "
                            "issue_type, subject_id, severity, detail) "
                            "VALUES (:at, :aid, :v, 'POSITION_UNPROTECTED', :s, 'P1', CAST(:d AS jsonb))"
                        ),
                        {
                            "at": now,
                            "aid": str(pos["account_id"]),
                            "v": venue,
                            "s": str(pos["position_id"]),
                            "d": json.dumps(
                                {"position_id": str(pos["position_id"]), "symbol": str(pos["symbol"])}
                            ),
                        },
                    )
                    append_audit(
                        conn,
                        actor=EXECUTION_ACTOR,
                        action="position.protection_missing",
                        subject_type="position",
                        subject_id=str(pos["position_id"]),
                        payload={"position_id": str(pos["position_id"]), "severity": "P1"},
                        occurred_at=now,
                    )
            try:
                result = self.flatten_position(
                    UUID(str(pos["position_id"])),
                    now=now,
                    actor="system:recovery",
                    reason="UNPROTECTED_ON_STARTUP",
                )
                flatten_attempts += 1
                if result["state"] is OrderState.FILLED:
                    flattened += 1
            except ExecutionError as exc:
                flatten_failures.append(
                    {"position_id": str(pos["position_id"]), "code": exc.code, "detail": exc.detail}
                )
                continue
        summary["unprotected_positions"] = unprotected
        summary["flatten_attempts"] = flatten_attempts
        summary["flatten_failures"] = flatten_failures
        summary["flattened_positions"] = flattened
        return summary

    # ------------------------------------------------------------------ read

    def health(self, *, now: datetime) -> dict[str, Any]:
        now = as_utc(now)
        with self._engine.connect() as conn:
            pending = conn.execute(
                text("SELECT count(*) FROM trading.orders WHERE state IN ('SUBMITTING','UNKNOWN_SUBMIT')")
            ).scalar()
            open_orders = conn.execute(
                text(
                    "SELECT count(*) FROM trading.orders WHERE state IN "
                    "('RISK_APPROVED','ACKNOWLEDGED','PARTIALLY_FILLED')"
                )
            ).scalar()
            open_positions = conn.execute(
                text("SELECT count(*) FROM trading.positions WHERE state <> 'CLOSED'")
            ).scalar()
            issues = conn.execute(
                text("SELECT count(*) FROM ops.reconciliation_issues WHERE resolved_at IS NULL")
            ).scalar()
        return {
            "venue": self._adapter.venue,
            "connected": bool(self._adapter.connected()),
            "pending_ack": int(pending or 0),
            "open_orders": int(open_orders or 0),
            "open_positions": int(open_positions or 0),
            "unresolved_issues": int(issues or 0),
            "checked_at": now,
        }

    def _order_state(self, order_id: UUID) -> OrderState:
        with self._engine.connect() as conn:
            state = conn.execute(
                text("SELECT state FROM trading.orders WHERE order_id = :id"),
                {"id": str(order_id)},
            ).scalar()
        if state is None:
            raise LookupError(f"order not found: {order_id}")
        return OrderState(str(state))
