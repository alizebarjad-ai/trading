"""Pure reconciliation comparison of DB mirrors against venue truth (docs/05 §3)."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any
from uuid import UUID

from aat_exec.adapter import VenueOrderView, VenuePositionView


@dataclass(frozen=True)
class OrderMirror:
    order_id: UUID
    client_order_id: str
    state: str
    quantity: Decimal
    filled_quantity: Decimal


@dataclass(frozen=True)
class PositionMirror:
    position_id: UUID
    symbol: str
    side: str
    quantity: Decimal


@dataclass(frozen=True)
class ReconIssue:
    issue_type: str
    account_id: UUID
    subject_id: str
    severity: str  # P1 | P2
    detail: dict[str, Any]


def diff_open_orders(
    account_id: UUID,
    db_orders: tuple[OrderMirror, ...],
    venue_orders: tuple[VenueOrderView, ...],
) -> list[ReconIssue]:
    issues: list[ReconIssue] = []
    db_by_client = {o.client_order_id: o for o in db_orders}
    venue_by_client = {v.client_order_id: v for v in venue_orders}
    for client_id, db_order in db_by_client.items():
        if client_id not in venue_by_client:
            issues.append(
                ReconIssue(
                    issue_type="ORDER_MISSING_AT_VENUE",
                    account_id=account_id,
                    subject_id=str(db_order.order_id),
                    severity="P2",
                    detail={"order_id": str(db_order.order_id), "state": db_order.state},
                )
            )
    for client_id, venue_order in venue_by_client.items():
        matched = db_by_client.get(client_id)
        if matched is None:
            issues.append(
                ReconIssue(
                    issue_type="UNKNOWN_VENUE_ORDER",
                    account_id=account_id,
                    subject_id=venue_order.venue_order_id,
                    severity="P2",
                    detail={
                        "client_order_id": client_id,
                        "venue_order_id": venue_order.venue_order_id,
                        "symbol": venue_order.symbol,
                        "quantity": str(venue_order.quantity),
                    },
                )
            )
            continue
        if matched.filled_quantity != venue_order.filled_quantity:
            issues.append(
                ReconIssue(
                    issue_type="ORDER_FILL_MISMATCH",
                    account_id=account_id,
                    subject_id=str(matched.order_id),
                    severity="P1",
                    detail={
                        "order_id": str(matched.order_id),
                        "db_filled": str(matched.filled_quantity),
                        "venue_filled": str(venue_order.filled_quantity),
                    },
                )
            )
    return issues


def diff_positions(
    account_id: UUID,
    db_positions: tuple[PositionMirror, ...],
    venue_positions: tuple[VenuePositionView, ...],
) -> list[ReconIssue]:
    issues: list[ReconIssue] = []
    db_net: dict[str, Decimal] = {}
    for pos in db_positions:
        signed = pos.quantity if pos.side == "long" else -pos.quantity
        db_net[pos.symbol] = db_net.get(pos.symbol, Decimal("0")) + signed
    venue_net = {v.symbol: (v.quantity if v.side == "long" else -v.quantity) for v in venue_positions}
    for symbol in sorted(set(db_net) | set(venue_net)):
        db_qty = db_net.get(symbol, Decimal("0"))
        venue_qty = venue_net.get(symbol, Decimal("0"))
        if db_qty == venue_qty:
            continue
        issue_type = "POSITION_QUANTITY_MISMATCH"
        if db_qty != 0 and venue_qty == 0:
            issue_type = "POSITION_MISSING_AT_VENUE"
        elif db_qty == 0 and venue_qty != 0:
            issue_type = "POSITION_UNKNOWN_AT_VENUE"
        issues.append(
            ReconIssue(
                issue_type=issue_type,
                account_id=account_id,
                subject_id=symbol,
                severity="P1",
                detail={"symbol": symbol, "db_net": str(db_qty), "venue_net": str(venue_qty)},
            )
        )
    return issues



def is_unfilled_acknowledged_match(
    venue_order: VenueOrderView,
    *,
    expected_symbol: str,
    expected_quantity: Decimal,
) -> bool:
    """Whether a venue lookup safely proves an unknown submit is merely open.

    Filled, partially filled, canceled, and rejected orders need dedicated
    fill/terminal-state reconciliation; treating them as acknowledged would
    corrupt local positions and order history.
    """
    return (
        venue_order.state.upper() == "ACKNOWLEDGED"
        and venue_order.filled_quantity == Decimal("0")
        and venue_order.quantity == expected_quantity
        and venue_order.symbol == expected_symbol
        and expected_quantity > 0
    )
