"""Risk contracts: TradeIntent (input to risk) and RiskDecision (output, signed)."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from pydantic import Field, model_validator

from aat_core import SCHEMA_VERSION
from aat_core.config.constants import (
    IntentType,
    Mode,
    OrderSide,
    OrderType,
    RiskVerdict,
    TimeInForce,
)
from aat_core.contracts.common import Contract


class TradeIntent(Contract):
    """Structured trade request. Never contains free text used for sizing or risk."""

    schema_version: str = SCHEMA_VERSION

    portfolio_id: UUID
    account_id: UUID
    mode: Mode

    strategy_id: UUID
    strategy_version: int = Field(ge=1)
    instrument_id: UUID

    side: OrderSide
    intent_type: IntentType = IntentType.ENTRY

    signal_bar_ts: datetime
    entry_ref_price: Decimal = Field(gt=0)
    stop_price: Decimal | None = Field(default=None, gt=0)
    take_profit_price: Decimal | None = Field(default=None, gt=0)
    requested_quantity: Decimal | None = Field(default=None, gt=0)
    position_id: UUID | None = None
    flatten_attempt: int = Field(default=0, ge=0)
    emergency_exit: bool = False

    signal: dict[str, Any] = Field(default_factory=dict)
    as_of: datetime

    @model_validator(mode="after")
    def _entry_requires_stop(self) -> TradeIntent:
        if self.intent_type is IntentType.ENTRY and self.stop_price is None:
            raise ValueError("entry intent requires stop_price (risk rule R020)")
        if self.requested_quantity is not None and self.requested_quantity <= 0:
            raise ValueError("requested_quantity must be positive")
        if self.intent_type is not IntentType.ENTRY and self.position_id is None:
            raise ValueError("exit/reduce/flatten intent requires position_id")
        if self.intent_type is IntentType.FLATTEN and self.requested_quantity is None:
            raise ValueError("flatten intent requires requested_quantity")
        if self.intent_type is IntentType.ENTRY and self.position_id is not None:
            raise ValueError("entry intent must not reference an open position")
        if self.intent_type is not IntentType.FLATTEN and self.flatten_attempt != 0:
            raise ValueError("flatten_attempt is only valid for flatten intents")
        if self.emergency_exit and self.intent_type is not IntentType.FLATTEN:
            raise ValueError("emergency_exit is only valid for flatten intents")
        return self

    @property
    def idempotency_key(self) -> str:
        from aat_core.contracts.idempotency import decision_idempotency_key

        base_key = decision_idempotency_key(
            strategy_id=self.strategy_id,
            strategy_version=self.strategy_version,
            instrument_id=self.instrument_id,
            signal_bar_ts=self.signal_bar_ts,
            side=self.side,
            intent_type=self.intent_type,
        )
        if self.intent_type is IntentType.FLATTEN and self.position_id is not None:
            import hashlib

            return hashlib.sha256(
                f"{base_key}:position:{self.position_id}:attempt:{self.flatten_attempt}".encode()
            ).hexdigest()
        if self.intent_type is not IntentType.ENTRY and self.position_id is not None:
            import hashlib

            return hashlib.sha256(f"{base_key}:position:{self.position_id}".encode()).hexdigest()
        return base_key


class OrderSpec(Contract):
    """Order instruction that must be bound to a signed RiskDecision."""

    order_type: OrderType = OrderType.MARKET
    limit_price: Decimal | None = Field(default=None, gt=0)
    time_in_force: TimeInForce = TimeInForce.GTC
    reduce_only: bool = False


def trade_intent_hash(intent: TradeIntent, order: OrderSpec | None = None) -> str:
    """Deterministic hash of every field that affects a trade (docs/06 §1)."""
    import hashlib
    import json

    payload = {
        "portfolio_id": str(intent.portfolio_id),
        "account_id": str(intent.account_id),
        "mode": intent.mode.value,
        "strategy_id": str(intent.strategy_id),
        "strategy_version": intent.strategy_version,
        "instrument_id": str(intent.instrument_id),
        "position_id": str(intent.position_id) if intent.position_id is not None else None,
        "side": intent.side.value,
        "intent_type": intent.intent_type.value,
        "signal_bar_ts": intent.signal_bar_ts.isoformat(),
        "entry_ref_price": format(intent.entry_ref_price, "f"),
        "stop_price": format(intent.stop_price, "f") if intent.stop_price is not None else None,
        "take_profit_price": format(intent.take_profit_price, "f")
        if intent.take_profit_price is not None
        else None,
        "requested_quantity": format(intent.requested_quantity, "f")
        if intent.requested_quantity is not None
        else None,
        "as_of": intent.as_of.isoformat(),
        "flatten_attempt": intent.flatten_attempt,
        "emergency_exit": intent.emergency_exit,
        "order_type": order.order_type.value if order is not None else None,
        "limit_price": format(order.limit_price, "f")
        if order is not None and order.limit_price is not None
        else None,
        "time_in_force": order.time_in_force.value if order is not None else None,
        "reduce_only": order.reduce_only if order is not None else None,
    }
    if intent.intent_type is IntentType.FLATTEN:
        payload.update(
            {
                "position_id": str(intent.position_id) if intent.position_id is not None else None,
                "flatten_attempt": intent.flatten_attempt,
                "emergency_exit": intent.emergency_exit,
            }
        )
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


class RiskCheckResult(Contract):
    code: str
    result: str = Field(pattern="^(pass|resize|reject|skipped)$")
    inputs: dict[str, Any] = Field(default_factory=dict)
    detail: str | None = None


class RiskDecision(Contract):
    """Deterministic verdict from the Risk Kernel. Signed with HMAC (docs/06 §1)."""

    schema_version: str = SCHEMA_VERSION

    risk_decision_id: UUID
    decision_ref: str  # equals TradeIntent.idempotency_key
    intent_hash: str | None = Field(default=None, min_length=64, max_length=64)
    portfolio_id: UUID
    account_id: UUID
    mode: Mode
    policy_id: UUID

    verdict: RiskVerdict
    reason_codes: list[str] = Field(default_factory=list)
    approved_quantity: Decimal | None = None
    checks: list[RiskCheckResult] = Field(default_factory=list)

    decided_at: datetime
    signature: str = Field(min_length=1)

    @model_validator(mode="after")
    def _verdict_consistency(self) -> RiskDecision:
        if self.verdict is RiskVerdict.REJECT:
            if not self.reason_codes:
                raise ValueError("reject decision requires at least one reason code")
            if self.approved_quantity is not None:
                raise ValueError("reject decision must not carry approved_quantity")
        else:
            if self.approved_quantity is None or self.approved_quantity <= 0:
                raise ValueError("approved/resized decision requires positive approved_quantity")
        return self
