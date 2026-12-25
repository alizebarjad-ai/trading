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
    RiskVerdict,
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

    signal: dict[str, Any] = Field(default_factory=dict)
    as_of: datetime

    @model_validator(mode="after")
    def _entry_requires_stop(self) -> TradeIntent:
        if self.intent_type is IntentType.ENTRY and self.stop_price is None:
            raise ValueError("entry intent requires stop_price (risk rule R020)")
        if self.requested_quantity is not None and self.requested_quantity <= 0:
            raise ValueError("requested_quantity must be positive")
        return self

    @property
    def idempotency_key(self) -> str:
        from aat_core.contracts.idempotency import decision_idempotency_key

        return decision_idempotency_key(
            strategy_id=self.strategy_id,
            strategy_version=self.strategy_version,
            instrument_id=self.instrument_id,
            signal_bar_ts=self.signal_bar_ts,
            side=self.side,
            intent_type=self.intent_type,
        )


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
