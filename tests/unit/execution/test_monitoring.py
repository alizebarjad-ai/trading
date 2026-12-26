"""Unit tests for deterministic monitoring/exit rules (docs/05 §2)."""

from __future__ import annotations

from decimal import Decimal
from uuid import uuid4

from aat_exec.monitoring import PositionSnapshot, TrailingConfig, evaluate_position


def _long(**overrides: object) -> PositionSnapshot:
    base: dict[str, object] = {
        "position_id": uuid4(),
        "side": "long",
        "quantity": Decimal("10"),
        "avg_entry_price": Decimal("100"),
        "stop_price": Decimal("97"),
    }
    base.update(overrides)
    return PositionSnapshot(**base)  # type: ignore[arg-type]


def test_stop_hit_exits() -> None:
    assert evaluate_position(_long(), Decimal("97")).action == "exit"
    assert evaluate_position(_long(), Decimal("97")).reason == "STOP_HIT"


def test_target_hit_exits() -> None:
    pos = _long(take_profit_price=Decimal("110"))
    decision = evaluate_position(pos, Decimal("110"))
    assert decision.action == "exit"
    assert decision.reason == "TARGET_HIT"


def test_hold_between_stop_and_target() -> None:
    pos = _long(take_profit_price=Decimal("110"))
    assert evaluate_position(pos, Decimal("103")).action == "hold"


def test_short_stop_and_target() -> None:
    pos = PositionSnapshot(
        position_id=uuid4(),
        side="short",
        quantity=Decimal("5"),
        avg_entry_price=Decimal("100"),
        stop_price=Decimal("103"),
        take_profit_price=Decimal("95"),
    )
    assert evaluate_position(pos, Decimal("103")).reason == "STOP_HIT"
    assert evaluate_position(pos, Decimal("95")).reason == "TARGET_HIT"
    assert evaluate_position(pos, Decimal("99")).action == "hold"


def test_trailing_stop_only_moves_in_reducing_direction() -> None:
    config = TrailingConfig(enabled=True, atr_multiple=Decimal("2"), activate_after_rr=Decimal("1"))
    pos = _long(trailing=config)
    # Price moved 1R+ in favor: stop should move up.
    decision = evaluate_position(pos, Decimal("110"), atr=Decimal("2"))
    assert decision.action == "trail_stop"
    assert decision.new_stop == Decimal("106")
    # Candidate below current stop never moves the stop down.
    pos_near_stop = _long(stop_price=Decimal("99"), trailing=config)
    decision2 = evaluate_position(pos_near_stop, Decimal("101"), atr=Decimal("2"))
    assert decision2.action == "hold"
    assert decision2.reason == "TRAIL_NO_IMPROVEMENT"


def test_trailing_not_armed_and_disabled() -> None:
    config = TrailingConfig(enabled=True, atr_multiple=Decimal("2"), activate_after_rr=Decimal("2"))
    assert evaluate_position(_long(trailing=config), Decimal("103"), atr=Decimal("1")).action == "hold"
    assert evaluate_position(_long(), Decimal("120"), atr=Decimal("1")).action == "hold"


def test_short_trailing_moves_down() -> None:
    config = TrailingConfig(enabled=True, atr_multiple=Decimal("2"), activate_after_rr=Decimal("1"))
    pos = PositionSnapshot(
        position_id=uuid4(),
        side="short",
        quantity=Decimal("5"),
        avg_entry_price=Decimal("100"),
        stop_price=Decimal("103"),
        trailing=config,
    )
    decision = evaluate_position(pos, Decimal("90"), atr=Decimal("2"))
    assert decision.action == "trail_stop"
    assert decision.new_stop == Decimal("94")
