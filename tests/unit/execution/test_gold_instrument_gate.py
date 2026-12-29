"""Gold instrument execution remains explicitly disabled until broker validation."""

from decimal import Decimal

from aat_exec.instruments import GLOBAL_REGISTRY


def test_oanda_gold_spec_is_registered_but_not_executable() -> None:
    spec = GLOBAL_REGISTRY.get("oanda-demo", "XAU-USD")

    assert spec is not None
    assert spec.asset_class == "gold"
    assert spec.contract_type == "spot"
    assert spec.contract_size == Decimal("100")
    assert spec.lot_step == Decimal("0.001")
    assert spec.min_quantity == Decimal("0.001")
    assert spec.tick_size == Decimal("0.001")
    assert spec.tradable is False
    assert spec.capabilities == frozenset()
