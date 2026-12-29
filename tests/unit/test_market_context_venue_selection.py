"""Regression tests for selecting duplicate canonical symbols by venue."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import pytest
from aat_data.gateway import Instrument
from aat_strategy_lab.market_context_factory import (
    MarketContextConfigError,
    build_market_context_from_gateway,
)


class DuplicateVenueGateway:
    def __init__(self) -> None:
        self.instruments = [
            Instrument(
                instrument_id="yahoo-eurusd",
                symbol="EUR-USD",
                asset_class="forex",
                venue="yahoo",
                venue_symbol="EURUSD=X",
                tick_size=Decimal("0.0001"),
                lot_step=Decimal("0.01"),
                contract_size=Decimal("100000"),
                min_notional=Decimal("1000"),
                base_ccy="EUR",
                quote_ccy="USD",
            ),
            Instrument(
                instrument_id="forexer-eurusd",
                symbol="EUR-USD",
                asset_class="forex",
                venue="forexer",
                venue_symbol="EURUSD",
                tick_size=Decimal("0.00001"),
                lot_step=Decimal("0.01"),
                contract_size=Decimal("100000"),
                min_notional=Decimal("0"),
                base_ccy="EUR",
                quote_ccy="USD",
            ),
        ]

    def list_instruments(self) -> list[Instrument]:
        return self.instruments

    def get_fx_rate_observations(self, **kwargs: Any) -> list[Any]:
        return []


def _config(*, select_venue: bool) -> dict[str, Any]:
    config: dict[str, Any] = {
        "account_currency": "USD",
        "max_fx_age_seconds": 3600,
        "fx_timeframe": "1h",
        "fx_venues": ["yahoo"],
        "cost_models": [
            {
                "venue": "forexer",
                "symbol": "EUR-USD",
                "model": {
                    "venue": "forexer",
                    "asset_class": "forex",
                    "spread_bps": 0.0,
                    "commission_bps": 0.0,
                    "slippage_base_bps": 0.0,
                    "slippage_k_sqrt": 0.0,
                    "contract_size": 100000,
                    "lot_step": 0.01,
                    "min_volume": 0.01,
                    "max_volume": 50,
                },
            }
        ],
    }
    if select_venue:
        config["instrument_venues"] = {"EUR-USD": "Forexer"}
    return config


def test_market_context_selects_broker_venue_without_overwriting_yahoo() -> None:
    context = build_market_context_from_gateway(
        DuplicateVenueGateway(),  # type: ignore[arg-type]
        symbols=("EUR-USD",),
        timeframe="1h",
        as_of=datetime(2026, 12, 29, 12, 0, tzinfo=UTC),
        config=_config(select_venue=True),
    )

    assert context.instrument_for("EUR-USD").venue == "forexer"
    assert context.cost_for("EUR-USD").venue == "forexer"


def test_market_context_rejects_duplicate_symbol_without_venue_selector() -> None:
    with pytest.raises(MarketContextConfigError, match="instrument_venues"):
        build_market_context_from_gateway(
            DuplicateVenueGateway(),  # type: ignore[arg-type]
            symbols=("EUR-USD",),
            timeframe="1h",
            as_of=datetime(2026, 12, 29, 12, 0, tzinfo=UTC),
            config=_config(select_venue=False),
        )
