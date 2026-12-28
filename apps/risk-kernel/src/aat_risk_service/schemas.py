"""Request/response schemas for the Risk Kernel internal API (docs/03 §3)."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

from aat_core import SCHEMA_VERSION
from aat_core.contracts.common import Contract
from aat_core.contracts.risk import OrderSpec, RiskCheckResult, TradeIntent
from pydantic import Field, field_validator


class TradeIntentDraft(Contract):
    """Body of POST /internal/risk/evaluate (docs/03 §3)."""

    schema_version: str = SCHEMA_VERSION
    intent: TradeIntent
    order: OrderSpec = Field(default_factory=OrderSpec)


class PortfolioCheckRequest(Contract):
    """Proposed portfolio allocation; weights are fractions of NAV."""

    schema_version: str = SCHEMA_VERSION
    portfolio_id: UUID
    target_weights: dict[str, Decimal]
    instrument_families: dict[str, str] = Field(default_factory=dict)
    correlation_clusters: list[list[str]] = Field(default_factory=list)

    @field_validator("target_weights")
    @classmethod
    def _non_negative_weights(cls, value: dict[str, Decimal]) -> dict[str, Decimal]:
        for symbol, weight in value.items():
            if weight < 0:
                raise ValueError(f"target weight for {symbol} must not be negative")
        return value


class PortfolioCheckResponse(Contract):
    schema_version: str = SCHEMA_VERSION
    portfolio_id: UUID
    policy_id: UUID
    verdict: Literal["approve", "reject"]
    reason_codes: list[str]
    checks: list[RiskCheckResult]
    checked_at: datetime


class EmergencyHaltRequest(Contract):
    schema_version: str = SCHEMA_VERSION
    scope: Literal["global", "portfolio", "strategy"]
    scope_ref: str | None = None
    reason: str = Field(min_length=1)
    actor: str = Field(min_length=1)


class EmergencyHaltResponse(Contract):
    schema_version: str = SCHEMA_VERSION
    kill_switch_id: int
    scope: str
    scope_ref: str | None
    state: str
    reason: str
    triggered_by: str
    triggered_at: datetime
    halted_portfolios: list[UUID]
    event_subject: str


class ConnectivityRequest(Contract):
    """Body of POST /internal/risk/connectivity (docs/06 §6)."""

    schema_version: str = SCHEMA_VERSION
    venue: str = Field(min_length=1)
    connected: bool
    reported_at: datetime | None = None
    detail: dict[str, Any] = Field(default_factory=dict)


class ConnectivityResponse(Contract):
    schema_version: str = SCHEMA_VERSION
    venue: str
    connected: bool
    reported_at: datetime
    connectivity_ok: bool


class VerifySignatureResponse(Contract):
    schema_version: str = SCHEMA_VERSION
    valid: bool
    error: str | None
    risk_decision_id: UUID
    age_s: float | None
    max_age_s: int
