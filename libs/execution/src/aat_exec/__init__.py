"""Deterministic execution library: state machines, adapters, monitoring, reconciliation (docs/05)."""

from aat_exec.adapter import (
    BrokerAdapter,
    OrderRequest,
    VenueAck,
    VenueFill,
    VenueOrderView,
    VenuePositionView,
    VenueTimeout,
)
from aat_exec.errors import ExecutionError, StaleTransition
from aat_exec.mt5_adapter import (
    MT5AccountInfo,
    MT5BrokerAdapter,
    MT5TradingDisabled,
    MT5Unavailable,
)
from aat_exec.state_machine import (
    InvalidTransition,
    OrderEvent,
    PositionEvent,
    is_terminal_order_state,
    transition_order,
    transition_position,
)
from aat_exec.venues import (
    AlpacaPaperAdapter,
    KrakenPaperAdapter,
    OandaDemoAdapter,
)

__all__ = [
    "AlpacaPaperAdapter",
    "BrokerAdapter",
    "ExecutionError",
    "InvalidTransition",
    "KrakenPaperAdapter",
    "MT5AccountInfo",
    "MT5BrokerAdapter",
    "MT5TradingDisabled",
    "MT5Unavailable",
    "OandaDemoAdapter",
    "OrderEvent",
    "OrderRequest",
    "PositionEvent",
    "StaleTransition",
    "VenueAck",
    "VenueFill",
    "VenueOrderView",
    "VenuePositionView",
    "VenueTimeout",
    "is_terminal_order_state",
    "transition_order",
    "transition_position",
]
