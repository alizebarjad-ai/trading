"""Response schemas for the public API (Phase 0)."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field


class ServiceStatusOut(BaseModel):
    service: str
    state: str
    instance: str
    version: str
    last_heartbeat_at: datetime
    detail: dict[str, Any]


class DatabaseStatusOut(BaseModel):
    reachable: bool
    schema_revision: str | None


class AuditStatusOut(BaseModel):
    head_seq: int | None
    head_hash: str | None
    # Latest audit chain verification job result. None = never verified; False = last
    # verification failed or does not cover the current head.
    chain_verified: bool | None = None


class StatusOut(BaseModel):
    environment: str
    api_version: str
    as_of: datetime
    services: list[ServiceStatusOut]
    database: DatabaseStatusOut
    audit: AuditStatusOut
    # Risk Kernel service ships in Phase 4.
    kill_switch: dict[str, Any] | None = None


class MarketOut(BaseModel):
    instruments: int
    latest_bar_at: str | None


class PortfolioCountsOut(BaseModel):
    total: int
    active: int
    by_status: dict[str, int]


class PortfolioOut(BaseModel):
    portfolio_id: UUID
    investor_id: UUID
    name: str
    base_currency: str
    mode: str
    status: str


class PortfolioListOut(BaseModel):
    items: list[PortfolioOut]


class PortfolioDetailOut(PortfolioOut):
    as_of: datetime | None = None
    nav: Decimal | None = None
    gross_exposure: Decimal | None = None
    pnl_daily: Decimal | None = None
    pnl_weekly: Decimal | None = None
    pnl_monthly: Decimal | None = None


class PositionsOut(BaseModel):
    items: list[dict[str, Any]]


class InvestorOut(BaseModel):
    investor_id: UUID
    kind: str
    display_name: str
    country: str
    kyc_status: str
    is_active: bool


class InvestorsOut(BaseModel):
    items: list[InvestorOut]


class LegalActivationRequest(BaseModel):
    portfolio_id: UUID
    legal_ref: str = Field(min_length=1)
    reason: str = Field(min_length=1)


class LegalActivationOut(BaseModel):
    investor_id: UUID
    portfolio_id: UUID
    legal_activation: bool
    legal_activation_ref: str


class RiskPolicyOut(BaseModel):
    policy_id: UUID
    portfolio_id: UUID | None
    version: int
    effective_from: datetime
    params: dict[str, Any]
    approved_by: str
    created_at: datetime


class RiskPoliciesOut(BaseModel):
    items: list[RiskPolicyOut]


class RiskPolicyCreateRequest(BaseModel):
    portfolio_id: UUID | None = None
    params: dict[str, Any]
    second_approver: str = Field(min_length=1)
    reason: str = Field(min_length=1)


class RiskPolicyCreateOut(BaseModel):
    policy_id: UUID
    version: int


class RiskUsageOut(BaseModel):
    equity: Decimal | None
    open_risk: Decimal | None
    max_open_risk: Decimal | None
    open_risk_utilization_pct: Decimal | None
    daily_pnl: Decimal | None
    daily_loss_limit: Decimal | None
    daily_loss_utilization_pct: Decimal | None
    drawdown_pct: Decimal | None
    drawdown_stop_pct: Decimal
    drawdown_warning_pct: Decimal
    drawdown_utilization_pct: Decimal | None
    halted: bool | None


class RiskStatusOut(BaseModel):
    portfolio_id: UUID
    as_of: datetime
    policy: RiskPolicyOut
    usage: RiskUsageOut
    halted: bool
    kill_switches: list[dict[str, Any]]


class KillSwitchRequest(BaseModel):
    scope: Literal["global", "portfolio", "strategy"]
    scope_ref: str | None = None
    reason: str = Field(min_length=1)


class KillSwitchOut(BaseModel):
    kill_switch_id: int
    scope: str
    scope_ref: str | None
    state: str
    reason: str
    triggered_by: str
    triggered_at: datetime


class KillSwitchReleaseRequest(BaseModel):
    second_approver: str = Field(min_length=1)
    reason: str = Field(min_length=1)


class KillSwitchReleaseOut(BaseModel):
    kill_switch_id: int
    state: str
    released_by: str
    second_approver: str
    reason: str


class OverviewOut(BaseModel):
    environment: str
    as_of: datetime
    markets: dict[str, MarketOut]
    investors: int
    portfolios: PortfolioCountsOut
    # Tables for strategies, positions and risk state ship in later phases.
    active_strategies: int | None = None
    open_positions: int | None = None
    risk_status: dict[str, Any] | None = None
    unavailable: list[str]
