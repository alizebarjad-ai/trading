"""Structured input state for one risk evaluation. No I/O happens here."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from uuid import UUID

from aat_core.config.constants import Mode


@dataclass(frozen=True)
class InstrumentInfo:
    symbol: str
    asset_class: str
    contract_size: Decimal
    tick_size: Decimal
    lot_step: Decimal
    min_notional: Decimal
    tradable: bool = True
    spread_bps: Decimal | None = None
    avg_bar_volume: Decimal | None = None
    bid: Decimal | None = None
    ask: Decimal | None = None
    spread_ts: datetime | None = None
    data_source: str | None = None


@dataclass(frozen=True)
class OpenPosition:
    instrument_id: UUID
    symbol: str
    family: str
    strategy_id: UUID
    side: str  # "long" | "short"
    quantity: Decimal
    notional: Decimal  # base-currency notional
    open_risk: Decimal  # base-currency risk to stop
    position_id: UUID | None = None


@dataclass(frozen=True)
class KillSwitch:
    scope: str  # "global" | "portfolio" | "strategy"
    scope_ref: str | None
    state: str  # "armed" | "triggered" | "released"


@dataclass(frozen=True)
class CrossPortfolioState:
    """Investor-wide exposure across all portfolios of the same investor (docs/06 §8)."""

    investor_id: UUID
    portfolio_count: int
    total_nav: Decimal
    gross_notional: Decimal


@dataclass(frozen=True)
class RiskContext:
    """Everything the kernel may look at for one intent (built by the service layer)."""

    now: datetime
    environment: str  # "dev" | "paper" | "live"
    portfolio_mode: Mode
    investor_kind: str  # "self" | "third_party"
    legal_activation: bool
    account_status: str  # "enabled" | "disabled" | "read_only"
    instrument: InstrumentInfo
    timeframe_seconds: int
    last_bar_ts: datetime | None
    deployment_active: bool
    deployment_mode: str | None  # "paper" | "live" | None
    strategy_family: str
    regime: str
    equity: Decimal
    start_equity: Decimal
    realized_pnl: Decimal
    unrealized_pnl: Decimal
    peak_equity: Decimal
    open_positions: tuple[OpenPosition, ...] = ()
    reserved_risk: Decimal = Decimal("0")  # risk held by approved but not yet filled orders
    kill_switches: tuple[KillSwitch, ...] = ()
    correlation_cluster: tuple[str, ...] = ()  # symbols correlated with the new instrument
    seen_idempotency_keys: frozenset[str] = frozenset()
    market_open: bool = True
    connectivity_ok: bool = True
    fx_rate_quote_to_base: Decimal = Decimal("1")
    allow_pyramid: bool = False
    cross_portfolio: CrossPortfolioState | None = None
