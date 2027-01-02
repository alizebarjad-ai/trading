"""Deterministic in-memory Paper venue adapter (dev/paper and tests).

Market orders fill immediately at the request reference price. Limit/stop orders
rest as ACKNOWLEDGED until filled or canceled. Re-submitting the same
client_order_id returns the stored ack without touching the ledger (idempotency).
This adapter holds no secret and never touches the network.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal

from aat_exec.adapter import (
    OrderRequest,
    VenueAck,
    VenueFill,
    VenueOrderView,
    VenuePositionView,
)


@dataclass
class _RestingOrder:
    request: OrderRequest
    venue_order_id: str
    state: str
    filled_quantity: Decimal = Decimal("0")
    ack: VenueAck | None = None
    fill: VenueFill | None = None


@dataclass
class _FillRecord:
    account_ref: str
    symbol: str
    side: str
    quantity: Decimal
    price: Decimal


@dataclass
class PaperBrokerAdapter:
    venue: str = "paper"
    fee_bps: Decimal = Decimal("0")
    is_connected: bool = True
    _orders: dict[str, _RestingOrder] = field(default_factory=dict)
    _fills: list[_FillRecord] = field(default_factory=list)
    _sequence: int = 0

    def __post_init__(self) -> None:
        self.fee_bps = Decimal(self.fee_bps)
        if not self.fee_bps.is_finite() or self.fee_bps < 0:
            raise ValueError("fee_bps must be finite and non-negative")

    def _next_id(self, prefix: str) -> str:
        self._sequence += 1
        return f"{self.venue}-{prefix}-{self._sequence}"

    def set_connected(self, connected: bool) -> None:
        self.is_connected = connected

    def connected(self) -> bool:
        return self.is_connected

    def _fee(self, price: Decimal, quantity: Decimal, contract_size: Decimal) -> Decimal:
        return price * quantity * contract_size * self.fee_bps / Decimal("10000")

    def _net_quantity(self, account_ref: str, symbol: str) -> Decimal:
        net = Decimal("0")
        for fill in self._fills:
            if fill.account_ref != account_ref or fill.symbol != symbol:
                continue
            net += fill.quantity if fill.side == "buy" else -fill.quantity
        return net

    def _reduce_only_rejection(
        self,
        request: OrderRequest,
        *,
        quantity: Decimal | None = None,
        exclude_client_order_id: str | None = None,
        include_reserved: bool = True,
    ) -> str | None:
        if not request.reduce_only:
            return None
        net = self._net_quantity(request.account_ref, request.symbol)
        if net == 0:
            return "REDUCE_ONLY_NO_POSITION"
        closing_side = "sell" if net > 0 else "buy"
        if request.side != closing_side:
            return "REDUCE_ONLY_SIDE_MISMATCH"

        reserved = Decimal("0")
        if include_reserved:
            for client_id, order in self._orders.items():
                if client_id == exclude_client_order_id:
                    continue
                if (
                    order.state in {"ACKNOWLEDGED", "PARTIALLY_FILLED"}
                    and order.request.reduce_only
                    and order.request.account_ref == request.account_ref
                    and order.request.symbol == request.symbol
                    and order.request.side == request.side
                ):
                    reserved += order.request.quantity - order.filled_quantity
        requested = request.quantity if quantity is None else quantity
        if requested > abs(net) - reserved:
            return "REDUCE_ONLY_EXCEEDS_POSITION"
        return None

    def _reject(self, request: OrderRequest, code: str) -> VenueAck:
        ack = VenueAck(
            venue_order_id=self._next_id("rej"),
            state="REJECTED",
            reject_code=code,
        )
        self._orders[request.client_order_id] = _RestingOrder(
            request, ack.venue_order_id, "REJECTED", ack=ack
        )
        return ack

    def submit(self, request: OrderRequest, *, now: datetime) -> VenueAck:
        del now  # deterministic adapter: no wall-clock dependency
        existing = self._orders.get(request.client_order_id)
        if existing is not None and existing.ack is not None:
            if existing.state in {"CANCELED", "REJECTED", "EXPIRED"}:
                del self._orders[request.client_order_id]
            else:
                return existing.ack
        if request.side not in {"buy", "sell"}:
            return self._reject(request, "INVALID_SIDE")
        if not request.quantity.is_finite() or request.quantity <= 0:
            return self._reject(request, "INVALID_QUANTITY")
        if request.order_type == "market":
            if (
                request.reference_price is None
                or not request.reference_price.is_finite()
                or request.reference_price <= 0
            ):
                return self._reject(request, "NO_REFERENCE_PRICE")
            reduce_only_error = self._reduce_only_rejection(request, include_reserved=False)
            if reduce_only_error is not None:
                return self._reject(request, reduce_only_error)
            return self._fill_new(request, request.reference_price, include_reserved=False)
        if (
            request.order_type == "limit"
            and request.limit_price is not None
            and request.reference_price is not None
        ):
            crosses = (
                request.reference_price <= request.limit_price
                if request.side == "buy"
                else request.reference_price >= request.limit_price
            )
            if crosses:
                reduce_only_error = self._reduce_only_rejection(request, include_reserved=False)
                if reduce_only_error is not None:
                    return self._reject(request, reduce_only_error)
                return self._fill_new(request, request.limit_price, include_reserved=False)
        reduce_only_error = self._reduce_only_rejection(request)
        if reduce_only_error is not None:
            return self._reject(request, reduce_only_error)
        venue_order_id = self._next_id("ord")
        ack = VenueAck(venue_order_id=venue_order_id, state="ACKNOWLEDGED")
        self._orders[request.client_order_id] = _RestingOrder(
            request, venue_order_id, "ACKNOWLEDGED", ack=ack
        )
        return ack

    def _fill_new(
        self,
        request: OrderRequest,
        price: Decimal,
        *,
        include_reserved: bool = True,
    ) -> VenueAck:
        if not price.is_finite() or price <= 0:
            return self._reject(request, "INVALID_FILL_PRICE")
        reduce_only_error = self._reduce_only_rejection(request, include_reserved=include_reserved)
        if reduce_only_error is not None:
            return self._reject(request, reduce_only_error)
        venue_order_id = self._next_id("ord")
        fill = VenueFill(
            venue_fill_id=self._next_id("fill"),
            quantity=request.quantity,
            price=price,
            fee=self._fee(price, request.quantity, request.contract_size),
            fee_currency=request.fee_currency,
            fee_reported=True,
        )
        ack = VenueAck(venue_order_id=venue_order_id, state="FILLED", fill=fill)
        self._orders[request.client_order_id] = _RestingOrder(
            request, venue_order_id, "FILLED", filled_quantity=request.quantity, ack=ack, fill=fill
        )
        self._fills.append(
            _FillRecord(request.account_ref, request.symbol, request.side, request.quantity, price)
        )
        return ack

    def fill_resting(self, client_order_id: str, price: Decimal, *, now: datetime | None = None) -> VenueFill:
        """Simulate a resting order fill, rechecking reduce-only capacity at fill time."""
        del now
        order = self._orders.get(client_order_id)
        if order is None or order.state not in {"ACKNOWLEDGED", "PARTIALLY_FILLED"}:
            raise KeyError(f"no resting order {client_order_id}")
        remaining = order.request.quantity - order.filled_quantity
        if not price.is_finite() or price <= 0:
            raise ValueError("fill price must be finite and positive")
        reduce_only_error = self._reduce_only_rejection(
            order.request,
            quantity=remaining,
            exclude_client_order_id=client_order_id,
        )
        if reduce_only_error is not None:
            order.state = "REJECTED"
            order.ack = VenueAck(
                venue_order_id=order.venue_order_id,
                state="REJECTED",
                reject_code=reduce_only_error,
            )
            raise RuntimeError(f"resting reduce-only order rejected at fill: {reduce_only_error}")
        fill = VenueFill(
            venue_fill_id=self._next_id("fill"),
            quantity=remaining,
            price=price,
            fee=self._fee(price, remaining, order.request.contract_size),
            fee_currency=order.request.fee_currency,
            fee_reported=True,
        )
        order.state = "FILLED"
        order.filled_quantity = order.request.quantity
        order.fill = fill
        order.ack = VenueAck(venue_order_id=order.venue_order_id, state="FILLED", fill=fill)
        self._fills.append(
            _FillRecord(order.request.account_ref, order.request.symbol, order.request.side, remaining, price)
        )
        return fill

    def cancel(self, client_order_id: str, *, now: datetime, venue_order_id: str | None = None) -> bool:
        del now, venue_order_id
        order = self._orders.get(client_order_id)
        if order is None or order.state not in {"ACKNOWLEDGED", "PARTIALLY_FILLED"}:
            return False
        order.state = "CANCELED"
        ack = VenueAck(venue_order_id=order.venue_order_id, state="CANCELED")
        order.ack = ack
        return True

    def get_order(self, client_order_id: str, *, now: datetime | None = None) -> VenueOrderView | None:
        del now
        order = self._orders.get(client_order_id)
        if order is None or order.ack is None:
            return None
        return VenueOrderView(
            client_order_id=client_order_id,
            venue_order_id=order.venue_order_id,
            state=order.state,
            quantity=order.request.quantity,
            filled_quantity=order.filled_quantity,
            avg_filled_price=order.fill.price if order.fill is not None else None,
            symbol=order.request.symbol,
            order_type=order.request.order_type,
            reduce_only=order.request.reduce_only,
        )

    def open_orders(self, account_ref: str) -> tuple[VenueOrderView, ...]:
        out: list[VenueOrderView] = []
        for client_id, order in self._orders.items():
            if order.request.account_ref != account_ref:
                continue
            if order.state not in {"ACKNOWLEDGED", "PARTIALLY_FILLED"}:
                continue
            out.append(
                VenueOrderView(
                    client_order_id=client_id,
                    venue_order_id=order.venue_order_id,
                    state=order.state,
                    quantity=order.request.quantity,
                    filled_quantity=order.filled_quantity,
                    avg_filled_price=order.fill.price if order.fill is not None else None,
                    symbol=order.request.symbol,
                    order_type=order.request.order_type,
                    reduce_only=order.request.reduce_only,
                )
            )
        return tuple(out)

    def positions(self, account_ref: str) -> tuple[VenuePositionView, ...]:
        net: dict[str, Decimal] = {}
        average_entry: dict[str, Decimal] = {}
        for fill in self._fills:
            if fill.account_ref != account_ref:
                continue
            current = net.get(fill.symbol, Decimal("0"))
            signed_fill = fill.quantity if fill.side == "buy" else -fill.quantity
            updated = current + signed_fill
            if current == 0 or (current > 0) == (signed_fill > 0):
                current_notional = abs(current) * average_entry.get(fill.symbol, Decimal("0"))
                average_entry[fill.symbol] = (current_notional + fill.quantity * fill.price) / abs(updated)
            elif updated == 0:
                average_entry.pop(fill.symbol, None)
            elif (updated > 0) != (current > 0):
                # The fill closed the old net position and opened the remainder
                # in the opposite direction at this fill's price.
                average_entry[fill.symbol] = fill.price
            # A partial close leaves the remaining position's entry basis unchanged.
            net[fill.symbol] = updated

        out: list[VenuePositionView] = []
        for symbol, signed_qty in net.items():
            if signed_qty == 0:
                continue
            out.append(
                VenuePositionView(
                    symbol=symbol,
                    side="long" if signed_qty > 0 else "short",
                    quantity=abs(signed_qty),
                    avg_entry_price=average_entry[symbol].quantize(Decimal("0.00000001")),
                )
            )
        return tuple(out)

    def last_update_at(self) -> datetime:
        return datetime.now(UTC)
