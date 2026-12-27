from aat_strategy_lab.session_levels import (
    adr_consumed_pct,
    asia_range_breakout_signal,
    remaining_adr,
    session_levels,
)


def test_session_levels():
    ts = [0, 3600 * 9, 3600 * 14]
    highs = [10, 12, 13]
    lows = [9, 11, 12]
    levels = session_levels(ts, highs, lows)
    assert "asia" in levels
    assert "london" in levels
    assert "new_york" in levels


def test_adr():
    assert adr_consumed_pct(10, 8, 4) == 0.5
    assert remaining_adr(10, 8, 4) == 2.0


def test_asia_breakout():
    ts = list(range(0, 12 * 3600, 3600))
    highs = [10 + (i % 3) for i in range(12)]
    lows = [9 + (i % 3) for i in range(12)]
    closes = [9.5 + i * 0.1 for i in range(12)]
    sig = asia_range_breakout_signal(ts, highs, lows, closes, adr=20.0)
    assert sig in {None, "long", "short"}
