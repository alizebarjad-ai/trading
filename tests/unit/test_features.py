"""Unit tests for the technical feature set (no DB)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

from aat_data.canonical import Bar
from aat_data.features import DEFINITIONS, compute_technical_features, definition_hash

T0 = datetime(2026, 12, 1, tzinfo=UTC)


def make_bars(n: int) -> list[Bar]:
    bars = []
    for i in range(n):
        price = Decimal(100) + Decimal(i)
        bars.append(
            Bar(
                ts=T0 + timedelta(hours=i + 1),
                open=price,
                high=price + Decimal("2"),
                low=price - Decimal("1"),
                close=price + Decimal("1"),
                volume=Decimal(10),
            )
        )
    return bars


def test_warmup_rows_are_dropped() -> None:
    rows = compute_technical_features(make_bars(40))
    # return_1 valid from idx 1; vol_20 (rolling std of 20 returns) valid from idx 20
    assert len(rows) == 40 - 20
    assert rows[0].ts == T0 + timedelta(hours=21)
    assert rows[-1].ts == T0 + timedelta(hours=40)


def test_feature_values_are_correct_on_linear_series() -> None:
    rows = compute_technical_features(make_bars(40))
    last = rows[-1].values
    assert set(last) == set(DEFINITIONS)
    # close[i] = 101 + i -> return_1 = 1 / close[i-1]; last close is 140, previous is 139
    assert abs(last["return_1"] - 1 / 139) < 1e-7
    # sma_20 of closes 121..140
    assert abs(last["sma_20"] - (121 + 140) / 2) < 1e-6
    # true range is constant: high-low = 3 for every bar, gaps are inside range
    assert abs(last["atr_14"] - 3.0) < 1e-9
    # returns shrink as price rises, so volatility is small but positive
    assert 0 < last["vol_20"] < 0.001


def test_empty_and_short_input() -> None:
    assert compute_technical_features([]) == []
    assert compute_technical_features(make_bars(5)) == []


def test_definition_hash_is_stable() -> None:
    assert definition_hash() == definition_hash()
    assert len(definition_hash()) == 64
