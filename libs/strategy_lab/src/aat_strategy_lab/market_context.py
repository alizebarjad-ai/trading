"""Shared point-in-time market context for deterministic backtests.

The context binds per-instrument costs and broker contract metadata to one
historical FX book. It deliberately has no generic cost or FX fallback.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta

from aat_strategy_lab.costs import CostModel, resolve_instrument_cost_model
from aat_strategy_lab.fx_conversion import FXConversion, HistoricalFXBook


@dataclass(frozen=True)
class InstrumentMarketSpec:
    """Currency, venue and broker contract identity required to value an instrument."""

    symbol: str
    venue: str
    quote_currency: str
    min_notional: float = 0.0
    contract_size: float | None = None
    tick_size: float | None = None
    point: float | None = None
    digits: int | None = None
    tick_value_profit: float | None = None
    tick_value_loss: float | None = None
    min_volume: float | None = None
    max_volume: float | None = None
    volume_step: float | None = None
    stops_level: int | None = None
    freeze_level: int | None = None
    trade_calc_mode: str | None = None
    profit_currency: str | None = None
    margin_currency: str | None = None
    specification_source: str | None = None
    specification_verified: bool | None = None

    def __post_init__(self) -> None:
        if not math.isfinite(float(self.min_notional)) or self.min_notional < 0:
            raise ValueError("min_notional must be finite and non-negative")
        if not self.symbol.strip() or not self.venue.strip() or not self.quote_currency.strip():
            raise ValueError("instrument symbol, venue and quote_currency are required")
        for name in (
            "contract_size",
            "tick_size",
            "point",
            "min_volume",
            "max_volume",
            "volume_step",
        ):
            value = getattr(self, name)
            if value is not None and value <= 0:
                raise ValueError(f"{name} must be positive when supplied")
        for name in ("tick_value_profit", "tick_value_loss"):
            value = getattr(self, name)
            if value is not None and value < 0:
                raise ValueError(f"{name} must be non-negative when supplied")
        if self.min_volume is not None and self.max_volume is not None and self.max_volume < self.min_volume:
            raise ValueError("max_volume must be >= min_volume")


@dataclass(frozen=True)
class BacktestMarketContext:
    """Market inputs shared by single-symbol and portfolio backtests.

    Cost models are keyed by (venue, symbol), with venue and symbol
    case-insensitive normalization performed by the strict resolver.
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
        return resolve_instrument_cost_model(dict(self.cost_models), venue=spec.venue, symbol=spec.symbol)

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
