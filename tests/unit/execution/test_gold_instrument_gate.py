"""Forexer gold remains non-executable until broker integration and costs are verified."""

from decimal import Decimal

from aat_exec.instruments import GLOBAL_REGISTRY


def test_forexer_gold_spec_is_registered_but_not_executable() -> None:
    spec = GLOBAL_REGISTRY.get("forexer", "XAU-USD")

    assert spec is not None
    assert spec.asset_class == "gold"
    assert spec.contract_type == "spot"
    assert spec.broker_symbol == "XAUUSD"
    assert spec.contract_size == Decimal("100")
    assert spec.lot_step == Decimal("0.01")
    assert spec.min_quantity == Decimal("0.01")
    assert spec.max_quantity == Decimal("50")
    assert spec.tick_size == Decimal("0.01")
    assert spec.tradable is False
    assert spec.capabilities == frozenset()
    assert GLOBAL_REGISTRY.get("oanda-demo", "XAU-USD") is None
