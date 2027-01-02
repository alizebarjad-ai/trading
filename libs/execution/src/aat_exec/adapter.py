"""Broker adapter protocol and venue data types (docs/05, docs/08)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Protocol


class VenueTimeout(RuntimeError):
    """No acknowledgement from the venue: order state becomes UNKNOWN_SUBMIT.

    The engine must never resend automatically; reconciliation resolves it.
    """


class VenueAPIError(RuntimeError):
    """The venue could not be queried; absence of data is NOT proof of absence."""


@dataclass(frozen=True)
class OrderRequest:
    client_order_id: str
    account_ref: str
    symbol: str
    side: str
    order_type: str
    quantity: Decimal
    limit_price: Decimal | None = None
    stop_price: Decimal | None = None
    time_in_force: str = "GTC"
    reduce_only: bool = False
    reference_price: Decimal | None = None
    contract_size: Decimal = Decimal("1")
    fee_currency: str = "USD"


@dataclass(frozen=True)
class VenueFill:
    venue_fill_id: str
    quantity: Decimal
    price: Decimal
    fee: Decimal = Decimal("0")
    fee_currency: str = "USD"
    filled_at: datetime | None = None
    fee_reported: bool = False


@dataclass(frozen=True)
class VenueAck:
    venue_order_id: str
    state: str  # ACKNOWLEDGED | PARTIALLY_FILLED | FILLED | REJECTED
    reject_code: str | None = None
    fill: VenueFill | None = None
    detail: dict[str, object] = field(default_factory=dict)


@dataclass(frozen=True)
class VenueOrderView:
    client_order_id: str
    venue_order_id: str
    state: str
    quantity: Decimal
    filled_quantity: Decimal
    symbol: str
    order_type: str = "market"
    reduce_only: bool = False
    avg_filled_price: Decimal | None = None


@dataclass(frozen=True)
class VenuePositionView:
    symbol: str
    side: str  # "long" | "short"
    quantity: Decimal
    avg_entry_price: Decimal


class BrokerAdapter(Protocol):
    """Synchronous venue boundary. Real sandbox adapters are marked @pytest.mark.venue."""

    venue: str

    def submit(self, request: OrderRequest, *, now: datetime) -> VenueAck: ...

    def cancel(self, client_order_id: str, *, now: datetime, venue_order_id: str | None = None) -> bool: ...

    def open_orders(self, account_ref: str) -> tuple[VenueOrderView, ...]: ...

    def positions(self, account_ref: str) -> tuple[VenuePositionView, ...]: ...

    def connected(self) -> bool: ...
