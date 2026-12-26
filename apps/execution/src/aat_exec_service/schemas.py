"""Request/response schemas for the Execution internal API (docs/03 §4)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from aat_core import SCHEMA_VERSION
from aat_core.contracts.common import Contract
from aat_core.contracts.risk import RiskDecision, TradeIntent
from aat_core.contracts.risk import OrderSpec
from pydantic import Field


class OrderSubmission(Contract):
    """Body of POST /internal/execution/orders (docs/03 §4)."""

    schema_version: str = SCHEMA_VERSION
    risk_decision: RiskDecision
    intent: TradeIntent
    order: OrderSpec = Field(default_factory=OrderSpec)


class OrderAccepted(Contract):
    schema_version: str = SCHEMA_VERSION
    order_id: str
    decision_id: str
    state: str
    idempotent_replay: bool = False


class FlattenAccepted(Contract):
    schema_version: str = SCHEMA_VERSION
    order_id: str
    decision_id: str
    state: str
    idempotent_replay: bool = False


class CancelAccepted(Contract):
    schema_version: str = SCHEMA_VERSION
    order_id: str
    state: str


class ExecutionHealth(Contract):
    schema_version: str = SCHEMA_VERSION
    venue: str
    connected: bool
    pending_ack: int
    open_orders: int
    open_positions: int
    unresolved_issues: int
    checked_at: datetime


class ReconcileResponse(Contract):
    schema_version: str = SCHEMA_VERSION
    accounts: int
    unknown_resolved: int
    issues: int
    extra: dict[str, Any] = Field(default_factory=dict)
