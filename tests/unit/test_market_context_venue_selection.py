"""Regression tests for selecting duplicate canonical symbols by venue."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import pytest
from aat_data.gateway import Instrument
from aat_strategy_lab.data import resolve_dataset_instruments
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
        "require_broker_specification": False,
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


def test_market_context_infers_broker_venue_from_unique_cost_model() -> None:
    context = build_market_context_from_gateway(
        DuplicateVenueGateway(),  # type: ignore[arg-type]
        symbols=("EUR-USD",),
        timeframe="1h",
        as_of=datetime(2026, 12, 29, 12, 0, tzinfo=UTC),
        config=_config(select_venue=False),
    )

    assert context.instrument_for("EUR-USD").venue == "forexer"
    assert context.cost_for("EUR-USD").venue == "forexer"


def test_market_context_uses_effective_broker_contract_specification() -> None:
    from types import SimpleNamespace

    class SpecGateway(DuplicateVenueGateway):
        def get_instrument_specification(self, **kwargs: Any) -> Any:
            assert kwargs["instrument_id"] == "forexer-eurusd"
            assert kwargs["source"] == "forexer"
            return SimpleNamespace(
                source="forexer",
                contract_size=Decimal("100000"),
                tick_size=Decimal("0.00001"),
                point=Decimal("0.00001"),
                digits=5,
                tick_value_profit=Decimal("1"),
                tick_value_loss=Decimal("1"),
                volume_min=Decimal("0.01"),
                volume_max=Decimal("50"),
                volume_step=Decimal("0.01"),
                stops_level=5,
                freeze_level=1,
                trade_calc_mode="FOREX",
                profit_currency="USD",
                margin_currency="EUR",
                verified=False,
            )

    config = _config(select_venue=True)
    config["require_broker_specification"] = True
    config["cost_models"][0]["model"].pop("min_volume")
    config["cost_models"][0]["model"].pop("max_volume")
    context = build_market_context_from_gateway(
        SpecGateway(),  # type: ignore[arg-type]
        symbols=("EUR-USD",),
        timeframe="1h",
        as_of=datetime(2026, 12, 29, 12, 0, tzinfo=UTC),
        config=config,
    )

    spec = context.instrument_for("EUR-USD")
    model = context.cost_for("EUR-USD")
    assert spec.contract_size == 100000
    assert spec.tick_size == 0.00001
    assert spec.point == 0.00001
    assert spec.digits == 5
    assert spec.min_volume == 0.01
    assert spec.max_volume == 50
    assert spec.volume_step == 0.01
    assert spec.stops_level == 5
    assert spec.freeze_level == 1
    assert spec.specification_verified is False
    assert model.contract_size == 100000
    assert model.lot_step == 0.01
    assert model.min_volume == 0.01
    assert model.max_volume == 50


def test_market_context_requires_broker_spec_by_default_for_forex() -> None:
    config = _config(select_venue=True)
    config.pop("require_broker_specification")
    with pytest.raises(MarketContextConfigError, match="does not support broker specifications"):
        build_market_context_from_gateway(
            DuplicateVenueGateway(),  # type: ignore[arg-type]
            symbols=("EUR-USD",),
            timeframe="1h",
            as_of=datetime(2026, 12, 29, 12, 0, tzinfo=UTC),
            config=config,
        )


def test_market_context_requires_effective_broker_spec_when_configured() -> None:
    class MissingSpecGateway(DuplicateVenueGateway):
        def get_instrument_specification(self, **kwargs: Any) -> None:
            return None

    config = _config(select_venue=True)
    config["require_broker_specification"] = True
    with pytest.raises(MarketContextConfigError, match="no effective broker specification"):
        build_market_context_from_gateway(
            MissingSpecGateway(),  # type: ignore[arg-type]
            symbols=("EUR-USD",),
            timeframe="1h",
            as_of=datetime(2026, 12, 29, 12, 0, tzinfo=UTC),
            config=config,
        )


def test_market_context_uses_broker_contract_size_for_gold_cfd() -> None:
    from types import SimpleNamespace

    class GoldGateway:
        def list_instruments(self) -> list[Instrument]:
            return [
                Instrument(
                    instrument_id="forexer-xauusd",
                    symbol="XAU-USD",
                    asset_class="gold",
                    venue="forexer",
                    venue_symbol="XAUUSD",
                    tick_size=Decimal("0.01"),
                    lot_step=Decimal("0.01"),
                    contract_size=Decimal("1"),
                    min_notional=Decimal("0"),
                    base_ccy=None,
                    quote_ccy="USD",
                )
            ]

        def get_instrument_specification(self, **kwargs: Any) -> Any:
            return SimpleNamespace(
                source="forexer",
                contract_size=Decimal("100"),
                tick_size=Decimal("0.01"),
                point=Decimal("0.01"),
                digits=2,
                tick_value_profit=Decimal("1"),
                tick_value_loss=Decimal("1"),
                volume_min=Decimal("0.01"),
                volume_max=Decimal("50"),
                volume_step=Decimal("0.01"),
                stops_level=100,
                freeze_level=20,
                trade_calc_mode="CFDLEVERAGE",
                profit_currency="USD",
                margin_currency="USD",
                verified=False,
            )

        def get_fx_rate_observations(self, **kwargs: Any) -> list[Any]:
            return []

    context = build_market_context_from_gateway(
        GoldGateway(),  # type: ignore[arg-type]
        symbols=("XAU-USD",),
        timeframe="1h",
        as_of=datetime(2026, 12, 29, 12, 0, tzinfo=UTC),
        config={
            "account_currency": "USD",
            "max_fx_age_seconds": 3600,
            "fx_timeframe": "1h",
            "fx_venues": ["yahoo"],
            "instrument_venues": {"XAU-USD": "forexer"},
            "require_broker_specification": True,
            "cost_models": [
                {
                    "venue": "forexer",
                    "symbol": "XAU-USD",
                    "model": {
                        "venue": "forexer",
                        "asset_class": "gold",
                        "contract_size": 100,
                        "spread_bps": 1.0,
                        "commission_bps": 0.0,
                        "slippage_base_bps": 0.0,
                        "slippage_k_sqrt": 0.0,
                    },
                }
            ],
        },
    )

    spec = context.instrument_for("XAU-USD")
    model = context.cost_for("XAU-USD")
    assert spec.contract_size == 100
    assert spec.margin_currency == "USD"
    assert spec.profit_currency == "USD"
    assert model.contract_size == 100
    assert model.quote_currency == "USD"
    assert model.account_currency == "USD"
    assert model.lot_step == 0.01
    assert model.min_volume == 0.01
    assert model.max_volume == 50


def test_historical_data_venue_is_selected_independently_from_broker_venue() -> None:
    gateway = DuplicateVenueGateway()
    selected = resolve_dataset_instruments(
        gateway.instruments,
        symbols=["EUR-USD"],
        venues_by_symbol={"EUR-USD": "YAHOO"},
    )
    assert selected["EUR-USD"].venue == "yahoo"


def test_historical_data_venue_resolution_rejects_ambiguity() -> None:
    gateway = DuplicateVenueGateway()
    with pytest.raises(ValueError, match="configure data_venues"):
        resolve_dataset_instruments(gateway.instruments, symbols=["EUR-USD"])


def test_market_context_uses_canonical_metadata_for_bybit_spot_crypto() -> None:
    instrument = Instrument(
        instrument_id="bybit-btcusd",
        symbol="BTC-USD",
        asset_class="crypto",
        venue="bybit",
        venue_symbol="BTCUSDT",
        tick_size=Decimal("0.01"),
        lot_step=Decimal("0.00001"),
        contract_size=Decimal("1"),
        min_notional=Decimal("10"),
        base_ccy="BTC",
        quote_ccy="USD",
    )

    class BybitGateway:
        def list_instruments(self) -> list[Instrument]:
            return [instrument]

        def get_fx_rate_observations(self, **kwargs: Any) -> list[Any]:
            return []

    context = build_market_context_from_gateway(
        BybitGateway(),  # type: ignore[arg-type]
        symbols=("BTC-USD",),
        timeframe="1h",
        as_of=datetime(2026, 12, 30, 12, 0, tzinfo=UTC),
        config={
            "account_currency": "USD",
            "require_broker_specification": False,
            "max_fx_age_seconds": 3600,
            "fx_timeframe": "1h",
            "fx_venues": ["bybit"],
            "instrument_venues": {"BTC-USD": "bybit"},
            "cost_models": [
                {
                    "venue": "bybit",
                    "symbol": "BTC-USD",
                    "model": {
                        "venue": "bybit",
                        "asset_class": "crypto",
                        "spread_bps": 5.0,
                        "commission_bps": 5.5,
                        "slippage_base_bps": 3.0,
                        "slippage_k_sqrt": 12.0,
                        "funding_bps_per_day": 0.0,
                        "contract_size": 1.0,
                        "lot_step": 0.00001,
                        "min_volume": 0.00001,
                        "base_currency": "BTC",
                        "quote_currency": "USD",
                        "account_currency": "USD",
                    },
                }
            ],
        },
    )

    spec = context.instrument_for("BTC-USD")
    assert spec.venue == "bybit"
    assert spec.contract_size == 1.0
    assert spec.tick_size == 0.01
    assert spec.volume_step == 0.00001
    assert spec.min_notional == 10.0
    assert context.cost_for("BTC-USD").daily_financing_bps == 0.0
