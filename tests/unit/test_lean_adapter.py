from datetime import UTC, datetime
from decimal import Decimal

from aat_data.canonical import Bar
from aat_strategy_lab.lean_adapter import (
    LeanAdapter,
    convert_to_lean,
    lean_export,
    to_lean,
    to_lean_bars,
)


def _bars():
    b = Bar(
        ts=datetime(2024, 1, 1, tzinfo=UTC),
        open=Decimal("1"),
        high=Decimal("2"),
        low=Decimal("0.5"),
        close=Decimal("1.5"),
        volume=Decimal("10"),
    )
    return {"AAA": [b]}


def test_to_lean_bars():
    out = to_lean_bars(_bars())
    assert len(out) == 1
    assert out[0].symbol == "AAA"


def test_aliases():
    assert len(convert_to_lean(_bars())) == 1
    assert len(to_lean(_bars())) == 1
    assert len(lean_export(_bars())) == 1


def test_adapter_map():
    ad = LeanAdapter(symbol_map={"AAA": "AAA_LEAN"})
    out = ad.convert(_bars())
    assert out[0].symbol == "AAA_LEAN"
