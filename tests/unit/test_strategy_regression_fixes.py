from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from aat_data.canonical import Bar

from aat_strategy_lab.engine import (
    _session_context_for_bar,
    _validate_protective_prices,
)
from aat_strategy_lab.sandbox import SandboxError
from aat_strategy_lab.stress import scale_volatility


def _bar(ts: datetime, *, open_: str, high: str, low: str, close: str) -> Bar:
    return Bar(
        ts=ts,
        open=Decimal(open_),
        high=Decimal(high),
        low=Decimal(low),
        close=Decimal(close),
        volume=Decimal("100"),
    )


def test_volatility_stress_scales_log_returns_and_preserves_ohlc_invariants() -> None:
    start = datetime(2026, 1, 1, tzinfo=UTC)
    bars = [
        _bar(start, open_="100", high="102", low="98", close="101"),
        _bar(start + timedelta(hours=1), open_="101", high="105", low="99", close="104"),
    ]

    stressed = scale_volatility({"TEST": bars}, factor=2.0)["TEST"]

    original_log_return = math.log(float(bars[1].close) / float(bars[0].close))
    stressed_log_return = math.log(float(stressed[1].close) / float(stressed[0].close))
    assert stressed_log_return == pytest.approx(original_log_return * 2.0)
    for bar in stressed:
        assert bar.low > 0
        assert bar.low <= min(bar.open, bar.close)
        assert bar.high >= max(bar.open, bar.close)


@pytest.mark.parametrize("factor", [0.0, -1.0, float("inf"), float("nan")])
def test_volatility_stress_rejects_invalid_factors(factor: float) -> None:
    with pytest.raises(ValueError, match="factor must be finite and positive"):
        scale_volatility({}, factor=factor)


def test_volatility_stress_rejects_non_positive_source_prices_instead_of_clamping() -> None:
    bar = _bar(datetime(2026, 1, 1, tzinfo=UTC), open_="100", high="102", low="0", close="101")
    with pytest.raises(ValueError, match="finite positive OHLC"):
        scale_volatility({"TEST": [bar]})


@pytest.mark.parametrize(
    ("direction", "entry", "stop", "target"),
    [
        ("long", 100.0, 99.0, 102.0),
        ("short", 100.0, 101.0, 98.0),
        ("long", 100.0, 99.0, None),
        ("short", 100.0, 101.0, None),
    ],
)
def test_protective_prices_accept_only_correct_side_of_entry(
    direction: str, entry: float, stop: float, target: float | None
) -> None:
    _validate_protective_prices(direction, entry, stop, target)


@pytest.mark.parametrize(
    ("direction", "entry", "stop", "target"),
    [
        ("long", 100.0, 101.0, 102.0),
        ("long", 100.0, 99.0, 98.0),
        ("short", 100.0, 99.0, 98.0),
        ("short", 100.0, 101.0, 102.0),
        ("long", 0.0, -1.0, 2.0),
        ("short", 100.0, float("nan"), 98.0),
    ],
)
def test_protective_prices_reject_invalid_geometry(
    direction: str, entry: float, stop: float, target: float | None
) -> None:
    with pytest.raises(SandboxError):
        _validate_protective_prices(direction, entry, stop, target)


def test_session_context_is_resolved_only_at_exact_as_of_and_rejects_future_data() -> None:
    ts = datetime(2026, 1, 1, 12, tzinfo=UTC)
    valid = {"as_of": ts, "last_bar_at": ts - timedelta(hours=1), "active_sessions": ["london"]}
    assert _session_context_for_bar({"TEST": {ts: valid}}, "TEST", ts) == valid
    serialized = {
        "as_of": ts.isoformat(),
        "last_bar_at": (ts - timedelta(hours=1)).isoformat(),
        "active_sessions": ["london"],
    }
    assert _session_context_for_bar({"TEST": {ts.isoformat(): serialized}}, "TEST", ts) == serialized
    assert _session_context_for_bar({"TEST": {}}, "TEST", ts) is None

    future = {**valid, "last_bar_at": ts + timedelta(seconds=1)}
    with pytest.raises(SandboxError, match="point-in-time"):
        _session_context_for_bar({"TEST": {ts: future}}, "TEST", ts)

    mismatched_as_of = {**valid, "as_of": ts + timedelta(seconds=1)}
    with pytest.raises(SandboxError, match="point-in-time"):
        _session_context_for_bar({"TEST": {ts: mismatched_as_of}}, "TEST", ts)
