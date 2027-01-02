"""Shared deterministic fixtures for risk kernel unit tests (no DB, no network)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from aat_core.config.constants import IntentType, Mode, OrderSide
from aat_core.contracts.risk import TradeIntent
from aat_risk.context import InstrumentInfo, KillSwitch, OpenPosition, RiskContext
from aat_risk.policy import DEFAULT_PARAMS, RiskPolicy

BAR_TS = datetime(2026, 12, 24, 15, 0, 0, tzinfo=UTC)
NOW = BAR_TS + timedelta(seconds=5)

POLICY_ID = UUID("00000000-0000-0000-0000-000000000401")
PORTFOLIO_ID = UUID("00000000-0000-0000-0000-000000000402")
ACCOUNT_ID = UUID("00000000-0000-0000-0000-000000000403")
STRATEGY_ID = UUID("00000000-0000-0000-0000-000000000404")
INSTRUMENT_ID = UUID("00000000-0000-0000-0000-000000000405")


def make_policy(**param_overrides: Any) -> RiskPolicy:
    params = dict(DEFAULT_PARAMS)
    params.update(param_overrides)
    return RiskPolicy.from_params(policy_id=POLICY_ID, version=1, params=params)


def make_instrument(**overrides: Any) -> InstrumentInfo:
    data: dict[str, Any] = {
        "symbol": "EUR-USD",
        "asset_class": "forex",
        "contract_size": Decimal("1"),
        "tick_size": Decimal("0.01"),
        "lot_step": Decimal("1"),
        "min_notional": Decimal("100"),
        "tradable": True,
        "spread_bps": Decimal("2"),
        "avg_bar_volume": Decimal("5000000"),
        "bid": Decimal("149.985"),
        "ask": Decimal("150.015"),
        "spread_ts": BAR_TS,
    }
    data.update(overrides)
    return InstrumentInfo(**data)


def make_intent(**overrides: Any) -> TradeIntent:
    data: dict[str, Any] = {
        "portfolio_id": PORTFOLIO_ID,
        "account_id": ACCOUNT_ID,
        "mode": Mode.PAPER,
        "strategy_id": STRATEGY_ID,
        "strategy_version": 1,
        "instrument_id": INSTRUMENT_ID,
        "side": OrderSide.BUY,
        "intent_type": IntentType.ENTRY,
        "signal_bar_ts": BAR_TS,
        "entry_ref_price": Decimal("150"),
        "stop_price": Decimal("147"),
        "as_of": NOW,
    }
    data.update(overrides)
    if data["intent_type"] is not IntentType.ENTRY and data.get("position_id") is None:
        data["position_id"] = uuid4()
    return TradeIntent(**data)


def make_ctx(**overrides: Any) -> RiskContext:
    data: dict[str, Any] = {
        "now": NOW,
        "environment": "dev",
        "portfolio_mode": Mode.PAPER,
        "investor_kind": "self",
        "legal_activation": False,
        "account_status": "enabled",
        "instrument": make_instrument(),
        "timeframe_seconds": 3600,
        "last_bar_ts": BAR_TS,
        "deployment_active": True,
        "deployment_mode": "paper",
        "strategy_family": "trend_following",
        "regime": "bull",
        "equity": Decimal("100000"),
        "start_equity": Decimal("100000"),
        "realized_pnl": Decimal("0"),
        "unrealized_pnl": Decimal("0"),
        "peak_equity": Decimal("100000"),
        "open_positions": (),
        "kill_switches": (),
        "correlation_cluster": (),
        "seen_idempotency_keys": frozenset(),
        "market_open": True,
        "connectivity_ok": True,
        "fx_rate_quote_to_base": Decimal("1"),
        "allow_pyramid": False,
    }
    data.update(overrides)
    return RiskContext(**data)


def open_position(**overrides: Any) -> OpenPosition:
    data: dict[str, Any] = {
        "instrument_id": uuid4(),
        "symbol": "GBP-USD",
        "family": "momentum",
        "strategy_id": uuid4(),
        "side": "long",
        "quantity": Decimal("1"),
        "notional": Decimal("0"),
        "open_risk": Decimal("0"),
    }
    data.update(overrides)
    return OpenPosition(**data)


def kill_switch(scope: str = "portfolio", scope_ref: str | None = None) -> KillSwitch:
    ref = str(PORTFOLIO_ID) if scope == "portfolio" and scope_ref is None else scope_ref
    return KillSwitch(scope=scope, scope_ref=ref, state="triggered")
