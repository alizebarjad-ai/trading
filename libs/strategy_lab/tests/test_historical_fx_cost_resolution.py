from datetime import datetime, timedelta, timezone

import pytest

from aat_strategy_lab.costs import CostModel, CostModelError, resolve_instrument_cost_model
from aat_strategy_lab.fx_conversion import FXConversionError, FXRatePoint, HistoricalFXBook


UTC = timezone.utc
T0 = datetime(2026, 1, 2, 12, 0, tzinfo=UTC)


def point(base: str, quote: str, rate: float, *, minutes_ago: int = 0, received_delay: int = 0):
    ts = T0 - timedelta(minutes=minutes_ago)
    return FXRatePoint(base, quote, rate, ts, ts + timedelta(minutes=received_delay))


def test_direct_historical_conversion_uses_visible_rate():
    book = HistoricalFXBook([point("USD", "JPY", 150.0)])
    converted, detail = book.convert(10.0, "JPY", "USD", as_of=T0, max_age=timedelta(minutes=5))
    assert converted == pytest.approx(10.0 / 150.0)
    assert detail.path == ("JPY", "USD")


def test_cross_conversion_is_deterministic():
    book = HistoricalFXBook([point("EUR", "USD", 1.1), point("USD", "JPY", 150.0)])
    converted, detail = book.convert(2.0, "EUR", "JPY", as_of=T0, max_age=timedelta(minutes=5))
    assert converted == pytest.approx(330.0)
    assert detail.path == ("EUR", "USD", "JPY")


def test_future_or_not_yet_received_observations_are_invisible():
    book = HistoricalFXBook([
        point("USD", "JPY", 150.0, minutes_ago=0, received_delay=1),
        FXRatePoint("USD", "JPY", 155.0, T0 + timedelta(minutes=1), T0 + timedelta(minutes=1)),
    ])
    with pytest.raises(FXConversionError):
        book.convert(100.0, "JPY", "USD", as_of=T0, max_age=timedelta(minutes=5))


def test_stale_rate_fails_closed():
    book = HistoricalFXBook([point("USD", "JPY", 150.0, minutes_ago=30)])
    with pytest.raises(FXConversionError):
        book.convert(100.0, "JPY", "USD", as_of=T0, max_age=timedelta(minutes=5))


def test_same_currency_is_identity_without_market_data():
    converted, detail = HistoricalFXBook([]).convert(
        12.5, "USD", "USD", as_of=T0, max_age=timedelta(minutes=1)
    )
    assert converted == 12.5
    assert detail.rate == 1.0


def make_cost(venue: str) -> CostModel:
    return CostModel(
        venue=venue,
        asset_class="forex",
        spread_bps=1.0,
        commission_bps=0.2,
        slippage_base_bps=0.1,
        slippage_k_sqrt=0.0,
    )


def test_cost_model_requires_exact_venue_and_symbol():
    models = {("forexer", "EURUSD"): make_cost("forexer")}
    assert resolve_instrument_cost_model(models, venue="Forexer", symbol="eurusd") is models[
        ("forexer", "EURUSD")
    ]
    with pytest.raises(CostModelError):
        resolve_instrument_cost_model(models, venue="yahoo", symbol="EURUSD")
    with pytest.raises(CostModelError):
        resolve_instrument_cost_model(models, venue="forexer", symbol="GBPUSD")
