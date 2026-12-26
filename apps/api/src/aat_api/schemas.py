"""Response schemas for the public API (Phase 0)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel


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
