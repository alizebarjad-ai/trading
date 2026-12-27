"""Average Daily Range helper (docs phase 2/1)."""

from __future__ import annotations

from decimal import Decimal

from .canonical import Bar


def average_daily_range(daily_bars: list[Bar], *, window: int = 20) -> Decimal | None:
    """Mean of (high - low) over the last ``window`` completed daily bars.

    Returns None when fewer than ``window`` completed bars are available.
    """
    if len(daily_bars) < window:
        return None
    selected = daily_bars[-window:]
    ranges = [bar.high - bar.low for bar in selected]
    return sum(ranges, Decimal(0)) / Decimal(len(ranges))
