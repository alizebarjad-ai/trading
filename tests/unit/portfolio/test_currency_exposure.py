"""Portfolio FX currency exposure tests using synthetic, point-in-time inputs."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from aat_portfolio.exposure import FXConversion, FXPosition, build_currency_exposure_map

AS_OF = datetime(2027, 1, 1, 12, 0, tzinfo=UTC)


def _position(*, side: str = "buy", observed_at: datetime = AS_OF) -> FXPosition:
    return FXPosition(
        portfolio_id="portfolio-1",
        position_id="position-1",
        instrument_id="instrument-eurusd",
        venue="forexer",
        symbol="EUR-USD",
        side=side,
        quantity=Decimal("1"),
        contract_size=Decimal("100000"),
        contract_spec_source="synthetic_fixture",
        contract_spec_observation_id="spec-1",
        contract_spec_effective_from=AS_OF - timedelta(days=1),
        contract_spec_observed_at=AS_OF,
        contract_spec_received_at=AS_OF,
        base_currency="EUR",
        quote_currency="USD",
        mark_price=Decimal("1.10"),
        mark_source="synthetic_fixture",
        mark_observation_id="mark-1",
        mark_observed_at=observed_at,
        mark_received_at=observed_at,
    )


def _conversion(currency: str, rate: str, *, observed_at: datetime = AS_OF) -> FXConversion:
    return FXConversion(
        currency=currency,
        rate_to_portfolio=Decimal(rate),
        source="synthetic_fixture",
        observation_id=f"fx-{currency}",
        venue="forexer",
        instrument_id=f"{currency}-USD",
        observed_at=observed_at,
        received_at=observed_at,
    )


def test_long_fx_position_builds_signed_base_and_quote_exposure() -> None:
    result = build_currency_exposure_map(
        [_position()],
        [_conversion("EUR", "1.10")],
        portfolio_id="portfolio-1",
        portfolio_currency="USD",
        as_of=AS_OF,
    )
    assert result["status"] == "complete"
    assert result["currencies"]["EUR"]["net_amount"] == "100000"
    assert result["currencies"]["EUR"]["converted_net"] == "110000.00"
    assert result["currencies"]["USD"]["net_amount"] == "-110000.00"
    assert result["currencies"]["USD"]["converted_net"] == "-110000.00"
    assert result["currencies"]["EUR"]["conversion_provenance"]["instrument_id"] == "EUR-USD"


def test_short_fx_position_reverses_both_currency_legs() -> None:
    result = build_currency_exposure_map(
        [_position(side="sell")],
        [_conversion("EUR", "1.10")],
        portfolio_id="portfolio-1",
        portfolio_currency="USD",
        as_of=AS_OF,
    )
    assert result["currencies"]["EUR"]["net_amount"] == "-100000"
    assert result["currencies"]["USD"]["net_amount"] == "110000.00"


def test_missing_or_stale_conversion_is_reported_not_zeroed() -> None:
    stale = AS_OF - timedelta(minutes=10)
    result = build_currency_exposure_map(
        [_position()],
        [_conversion("EUR", "1.10", observed_at=stale)],
        portfolio_id="portfolio-1",
        portfolio_currency="USD",
        as_of=AS_OF,
    )
    assert result["status"] == "partial"
    assert result["currencies"]["EUR"]["conversion_status"] == "stale"
    assert result["currencies"]["EUR"]["converted_net"] is None
    assert result["unconverted_currencies"] == ["EUR"]


def test_future_or_unproven_conversion_is_rejected() -> None:
    with pytest.raises(ValueError, match="point-in-time"):
        build_currency_exposure_map(
            [_position()],
            [_conversion("EUR", "1.10", observed_at=AS_OF + timedelta(seconds=1))],
            portfolio_id="portfolio-1",
            portfolio_currency="USD",
            as_of=AS_OF,
        )


def test_duplicate_currency_pair_and_invalid_contract_inputs_fail_closed() -> None:
    with pytest.raises(ValueError, match="duplicate conversion"):
        build_currency_exposure_map(
            [_position()],
            [_conversion("EUR", "1.10"), _conversion("EUR", "1.11")],
            portfolio_id="portfolio-1",
            portfolio_currency="USD",
            as_of=AS_OF,
        )
    with pytest.raises(ValueError, match="contract_size"):
        build_currency_exposure_map(
            [FXPosition(**{**_position().__dict__, "contract_size": Decimal("0")})],
            [_conversion("EUR", "1.10")],
            portfolio_id="portfolio-1",
            portfolio_currency="USD",
            as_of=AS_OF,
        )


def test_stale_marks_and_cross_portfolio_positions_fail_closed() -> None:
    stale_mark = _position(observed_at=AS_OF - timedelta(minutes=10))
    with pytest.raises(ValueError, match="mark is stale"):
        build_currency_exposure_map(
            [stale_mark],
            [_conversion("EUR", "1.10")],
            portfolio_id="portfolio-1",
            portfolio_currency="USD",
            as_of=AS_OF,
        )
    with pytest.raises(ValueError, match="requested portfolio"):
        build_currency_exposure_map(
            [_position()],
            [_conversion("EUR", "1.10")],
            portfolio_id="another-portfolio",
            portfolio_currency="USD",
            as_of=AS_OF,
        )
