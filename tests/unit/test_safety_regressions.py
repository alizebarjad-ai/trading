"""Regression tests for execution-safety and market-data alignment fixes."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from aat_data.canonical import Bar
from aat_data.quality import assess_bars
from aat_exec.instruments import InstrumentRegistry, _spec
from aat_strategy_lab.walkforward import _common_timestamps


def test_explicit_contract_type_never_falls_back_to_spot() -> None:
    registry = InstrumentRegistry()
    spot = _spec("BTC-USD", "BTCUSD", "test", "crypto", "BTC", "USD", "USD", "spot", "1")
    registry.register(spot)

    assert registry.get("test", "BTC-USD", "spot") is spot
    assert registry.get("test", "BTC-USD", "linear") is None
    assert registry.get("test", "BTC-USD") is spot


def test_registering_linear_does_not_replace_plain_spot_alias() -> None:
    registry = InstrumentRegistry()
    spot = _spec("BTC-USD", "BTCUSD", "test", "crypto", "BTC", "USD", "USD", "spot", "1")
    linear = _spec("BTC-USD", "BTCUSDT", "test", "crypto", "BTC", "USDT", "USDT", "linear", "1")
    registry.register(spot)
    registry.register(linear)

    assert registry.get("test", "BTC-USD") is spot
    assert registry.get("test", "BTC-USD", "linear") is linear
    assert len([spec for spec in registry.all_specs() if spec.venue == "test"]) == 2


def test_non_tradable_instrument_cannot_advertise_capabilities() -> None:
    registry = InstrumentRegistry()
    disabled = _spec(
        "XAU-USD",
        "XAU_USD",
        "test",
        "gold",
        "XAU",
        "USD",
        "USD",
        "spot",
        "100",
        caps=(),
        tradable=False,
    )
    registry.register(disabled)
    invalid = _spec(
        "XAG-USD",
        "XAG_USD",
        "test",
        "gold",
        "XAG",
        "USD",
        "USD",
        "spot",
        "100",
        caps=("market",),
        tradable=False,
    )
    with pytest.raises(ValueError, match="cannot advertise"):
        registry.register(invalid)


def test_assess_bars_normalizes_naive_and_aware_timestamps() -> None:
    instant = datetime(2026, 12, 28, 12, 0)
    bars = [
        Bar(instant, Decimal("10"), Decimal("11"), Decimal("9"), Decimal("10")),
        Bar(instant.replace(tzinfo=UTC), Decimal("10"), Decimal("11"), Decimal("9"), Decimal("10")),
        Bar(instant + timedelta(minutes=1), Decimal("10"), Decimal("11"), Decimal("9"), Decimal("10")),
    ]

    report = assess_bars(bars, now=(instant + timedelta(minutes=2)).replace(tzinfo=UTC))

    assert report.total_bars == 3
    assert report.duplicate_timestamps == 1
    assert report.gap_count == 0


def test_walk_forward_does_not_union_non_overlapping_symbols() -> None:
    t0 = datetime(2026, 12, 28, 12, 0, tzinfo=UTC)
    a = [Bar(t0, Decimal("10"), Decimal("11"), Decimal("9"), Decimal("10"))]
    b = [Bar(t0 + timedelta(minutes=1), Decimal("10"), Decimal("11"), Decimal("9"), Decimal("10"))]

    assert _common_timestamps({"EUR-USD": a, "GBP-USD": b}) == []
