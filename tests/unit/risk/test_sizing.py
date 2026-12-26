"""Reference sizing tests (docs/06 §4) and trailing-stop direction tests."""

from __future__ import annotations

from decimal import Decimal

import pytest
from aat_risk.sizing import floor_to_step, notional_per_unit, position_size, risk_per_unit
from aat_risk.trailing import apply_trailing, new_stop_improves_risk


def test_reference_eurusd_sizing_gives_007_lot() -> None:
    # docs/06 §4 example: equity 10,000, risk 0.25% = 25 USD, entry 1.08425, stop 1.08100
    qty = position_size(
        equity=Decimal("10000"),
        risk_pct=Decimal("0.25"),
        entry_price=Decimal("1.08425"),
        stop_price=Decimal("1.08100"),
        contract_size=Decimal("100000"),
        lot_step=Decimal("0.01"),
    )
    assert qty == Decimal("0.07")
    assert risk_per_unit(
        entry_price=Decimal("1.08425"), stop_price=Decimal("1.08100"), contract_size=Decimal("100000")
    ) == Decimal("325.00000")


def test_floor_to_step_never_rounds_up() -> None:
    assert floor_to_step(Decimal("0.0769"), Decimal("0.01")) == Decimal("0.07")
    assert floor_to_step(Decimal("0.07999"), Decimal("0.01")) == Decimal("0.07")
    assert floor_to_step(Decimal("0"), Decimal("0.01")) == Decimal("0")
    assert floor_to_step(Decimal("-1"), Decimal("0.01")) == Decimal("0")


def test_notional_per_unit_and_fx_conversion() -> None:
    assert notional_per_unit(entry_price=Decimal("150"), contract_size=Decimal("1")) == Decimal("150")
    assert notional_per_unit(
        entry_price=Decimal("1.08425"),
        contract_size=Decimal("100000"),
        fx_rate_quote_to_base=Decimal("1"),
    ) == Decimal("108425.00000")
    # quote JPY to base USD: rate = 1/150
    assert risk_per_unit(
        entry_price=Decimal("150"),
        stop_price=Decimal("149"),
        contract_size=Decimal("1000"),
        fx_rate_quote_to_base=Decimal("0.01"),
    ) == Decimal("10.00")


def test_sizing_rejects_zero_distance() -> None:
    with pytest.raises(ValueError):
        position_size(
            equity=Decimal("10000"),
            risk_pct=Decimal("0.25"),
            entry_price=Decimal("100"),
            stop_price=Decimal("100"),
            contract_size=Decimal("1"),
            lot_step=Decimal("1"),
        )


def test_trailing_only_moves_in_risk_reducing_direction() -> None:
    assert new_stop_improves_risk(Decimal("100"), Decimal("101"), "long")
    assert not new_stop_improves_risk(Decimal("100"), Decimal("99"), "long")
    assert new_stop_improves_risk(Decimal("100"), Decimal("99"), "short")
    assert not new_stop_improves_risk(Decimal("100"), Decimal("101"), "short")
    assert apply_trailing(Decimal("100"), Decimal("101"), "long") == Decimal("101")
    assert apply_trailing(Decimal("100"), Decimal("99"), "long") == Decimal("100")
    assert apply_trailing(Decimal("100"), Decimal("99"), "short") == Decimal("99")
    assert apply_trailing(Decimal("100"), Decimal("101"), "short") == Decimal("100")
