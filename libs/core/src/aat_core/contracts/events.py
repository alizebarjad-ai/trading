"""Event envelope and NATS subject names (docs/03 §5)."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any
from uuid import UUID

from pydantic import Field

from aat_core import SCHEMA_VERSION
from aat_core.contracts.common import Contract


class Subject(StrEnum):
    MARKET_BAR_CLOSED = "market.bar.closed.{asset_class}.{timeframe}"
    INTEL_ANALYSIS_COMPLETED = "intel.analysis.completed"
    INTEL_ANALYSIS_FAILED = "intel.analysis.failed"
    STRATEGY_SIGNAL_EMITTED = "strategy.signal.emitted"
    RISK_DECISION_MADE = "risk.decision.made"
    RISK_KILL_SWITCH_TRIGGERED = "risk.kill_switch.triggered"
    RISK_KILL_SWITCH_RELEASED = "risk.kill_switch.released"
    TRADING_ORDER_STATE_CHANGED = "trading.order.state_changed"
    TRADING_FILL_RECORDED = "trading.fill.recorded"
    TRADING_POSITION_CHANGED = "trading.position.changed"
    PORTFOLIO_REBALANCE_PROPOSED = "portfolio.rebalance.proposed"
    STRATEGY_LIFECYCLE_CHANGED = "strategy.lifecycle.changed"
    AUDIT_EVENT = "audit.event"


class EventEnvelope(Contract):
    schema_version: str = SCHEMA_VERSION
    event_id: UUID
    subject: str
    producer: str
    occurred_at: datetime
    payload: dict[str, Any] = Field(default_factory=dict)

    @property
    def nats_msg_id(self) -> str:
        """Dedup id for JetStream (at-least-once delivery)."""
        return str(self.event_id)
