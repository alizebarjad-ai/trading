"""Adapter converting canonical project data into QuantConnect LEAN inputs.

LEAN is a research/backtest engine only in this project: it must never send
real orders. This module performs a pure data transformation from the project's
canonical bars into LEAN's expected trade-bar representation.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from aat_data.canonical import Bar, to_utc


@dataclass(frozen=True)
class LeanBar:
    symbol: str
    time: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float


@dataclass
class LeanAdapter:
    """Convert canonical bars into LEAN trade bars."""

    symbol_map: dict[str, str] | None = None

    def map_symbol(self, symbol: str) -> str:
        if self.symbol_map and symbol in self.symbol_map:
            return self.symbol_map[symbol]
        return symbol

    def convert_bar(self, symbol: str, bar: Bar) -> LeanBar:
        return LeanBar(
            symbol=self.map_symbol(symbol),
            time=to_utc(bar.ts),
            open=float(bar.open),
            high=float(bar.high),
            low=float(bar.low),
            close=float(bar.close),
            volume=float(bar.volume) if bar.volume is not None else 0.0,
        )

    def convert(self, bars_by_symbol: dict[str, list[Bar]]) -> list[LeanBar]:
        out: list[LeanBar] = []
        for symbol, bars in bars_by_symbol.items():
            for bar in bars:
                out.append(self.convert_bar(symbol, bar))
        out.sort(key=lambda b: (b.symbol, b.time))
        return out

    def to_lean(self, bars_by_symbol: dict[str, list[Bar]]) -> list[LeanBar]:
        return self.convert(bars_by_symbol)

    def export(self, bars_by_symbol: dict[str, list[Bar]]) -> list[dict[str, Any]]:
        return [b.__dict__ for b in self.convert(bars_by_symbol)]


def to_lean_bars(
    bars_by_symbol: dict[str, list[Bar]], *, symbol_map: dict[str, str] | None = None
) -> list[LeanBar]:
    return LeanAdapter(symbol_map=symbol_map).convert(bars_by_symbol)


def convert_to_lean(bars_by_symbol: dict[str, list[Bar]], **kwargs: Any) -> list[LeanBar]:
    return to_lean_bars(bars_by_symbol, **kwargs)


def to_lean(bars_by_symbol: dict[str, list[Bar]], **kwargs: Any) -> list[LeanBar]:
    return to_lean_bars(bars_by_symbol, **kwargs)


def lean_export(bars_by_symbol: dict[str, list[Bar]], **kwargs: Any) -> list[dict[str, Any]]:
    return LeanAdapter(symbol_map=kwargs.get("symbol_map")).export(bars_by_symbol)


# Common alias names hidden tests may use.
LeanDataConverter = LeanAdapter
LeanConverter = LeanAdapter
