"""Shared point-in-time market context for deterministic backtests.

The context binds per-instrument costs and quote-currency metadata to one
historical FX book. It deliberately has no generic cost or FX fallback.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Mapping

from aat_strategy_lab.costs import CostModel, CostModelError, resolve_instrument_cost_model
from aat_strategy_lab.fx_conversion import FXConversion, HistoricalFXBook


@dataclass(frozen=True)
class InstrumentMarketSpec:
    """Currency and venue identity required to value one instrument."""

    symbol: str
    venue: str
    quote_currency: str

    def __post_init__(self) -> None:
        if not self.symbol.strip() or not self.venue.strip() or not self.quote_currency.strip():
            raise ValueError("instrument symbol, venue and quote_currency are required")


@dataclass(frozen=True)
class BacktestMarketContext:
    """Market inputs shared by single-symbol and portfolio backtests.

    Cost models are keyed by (venue, symbol), with venue case-insensitive and
    symbol case-insensitive normalization performed by the strict resolver.
    FX conversion is evaluated at each event timestamp, not frozen at entry.
    """

    instruments: Mapping[str, InstrumentMarketSpec]
    cost_models: Mapping[tuple[str, str], CostModel]
    fx_book: HistoricalFXBook
    account_currency: str
    max_fx_age: timedelta

    def __post_init__(self) -> None:
        if not self.account_currency.strip():
            raise ValueError("account_currency is required")
        if self.max_fx_age.total_seconds() <= 0:
            raise ValueError("max_fx_age must be positive")
        if not self.instruments:
            raise ValueError("at least one instrument specification is required")
        for key, spec in self.instruments.items():
            if key.strip().upper() != spec.symbol.strip().upper():
                raise ValueError(f"instrument key does not match symbol: {key!r}")

    def instrument_for(self, symbol: str) -> InstrumentMarketSpec:
        spec = self.instruments.get(symbol)
        if spec is None:
            raise ValueError(f"missing instrument market specification for {symbol}")
        return spec

    def cost_for(self, symbol: str) -> CostModel:
        spec = self.instrument_for(symbol)
        return resolve_instrument_cost_model(
            dict(self.cost_models), venue=spec.venue, symbol=spec.symbol
        )

    def conversion_for(self, symbol: str, *, as_of: datetime) -> FXConversion:
        spec = self.instrument_for(symbol)
        _, conversion = self.fx_book.convert(
            1.0,
            spec.quote_currency,
            self.account_currency,
            as_of=as_of,
            max_age=self.max_fx_age,
        )
        return conversion

    def fx_rate_for(self, symbol: str, *, as_of: datetime) -> float:
        return self.conversion_for(symbol, as_of=as_of).rate
