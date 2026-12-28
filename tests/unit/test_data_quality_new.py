from datetime import UTC, datetime, timedelta
from decimal import Decimal

from aat_data.canonical import Bar
from aat_data.quality import (
    data_quality_gate,
    is_valid_bar,
    sudden_price_change_detected,
    validate_bar,
    validate_bars,
)


def _bar(i, o=100, h=105, low=95, c=102):
    return Bar(
        ts=datetime(2024, 1, 1, tzinfo=UTC) + timedelta(minutes=i),
        open=Decimal(str(o)),
        high=Decimal(str(h)),
        low=Decimal(str(low)),
        close=Decimal(str(c)),
        volume=Decimal("1"),
    )


def test_validate_bar_valid():
    b = _bar(0)
    assert validate_bar(b) is True
    assert is_valid_bar(b) is True


def test_validate_bar_invalid_high():
    b = _bar(0, h=90)
    assert validate_bar(b) is False


def test_validate_bar_nonpositive():
    b = Bar(
        ts=datetime(2024, 1, 1, tzinfo=UTC),
        open=Decimal("0"),
        high=Decimal("1"),
        low=Decimal("0.5"),
        close=Decimal("1"),
        volume=Decimal("1"),
    )
    assert validate_bar(b) is False


def test_validate_bars_filters():
    bars = [_bar(0), _bar(1, h=90)]
    assert len(validate_bars(bars)) == 1


def test_sudden_price_change():
    bars = [_bar(0, c=100), _bar(1, c=130)]
    jumps = sudden_price_change_detected(bars, threshold_pct=0.1)
    assert len(jumps) == 1


def test_data_quality_gate():
    bars = [_bar(i) for i in range(5)]
    rep = data_quality_gate(bars, symbol="AAA", timeframe="1m")
    assert rep["symbol"] == "AAA"
    assert rep["timeframe"] == "1m"
    assert "allowed" in rep
    assert "passed" in rep
