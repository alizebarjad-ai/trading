"""Tests for broker-aware opportunity valuation."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from aat_strategy_lab.costs import CostModel
from aat_strategy_lab.economics import OpportunityValuationError, build_market_costed_opportunity
from aat_strategy_lab.fx_conversion import FXRatePoint, HistoricalFXBook
from aat_strategy_lab.market_context import BacktestMarketContext, InstrumentMarketSpec

AS_OF = datetime(2026, 12, 30, 12, 0, tzinfo=UTC)


def _context(*, contract_size: float = 100.0) -> BacktestMarketContext:
    spec = InstrumentMarketSpec(
        symbol="XAU-USD",
        venue="forexer",
        quote_currency="USD",
        contract_size=contract_size,
        volume_step=0.01,
        min_volume=0.01,
        max_volume=50.0,
        profit_currency="USD",
        specification_source="forexer",
        specification_verified=False,
    )
    model = CostModel(
        venue="forexer",
        asset_class="gold",
        spread_bps=2.0,
        commission_bps=0.0,
        slippage_base_bps=0.0,
        slippage_k_sqrt=0.0,
        swap_bps_per_day=1.0,
        contract_size=contract_size,
        lot_step=0.01,
        min_volume=0.01,
        max_volume=50.0,
        quote_currency="USD",
        account_currency="USD",
    )
    return BacktestMarketContext(
        instruments={"XAU-USD": spec},
        cost_models={("forexer", "XAU-USD"): model},
        fx_book=HistoricalFXBook([]),
        account_currency="USD",
        max_fx_age=timedelta(hours=2),
    )


def test_values_gold_cfd_in_account_currency_and_includes_round_trip_costs() -> None:
    opportunity = build_market_costed_opportunity(
        market_context=_context(),
        instrument="XAU-USD",
        direction="long",
        entry_price=2000.0,
        stop_loss=1990.0,
        take_profit=2020.0,
        volume=0.02,
        probability=0.6,
        as_of=AS_OF,
        holding_days=2.0,
    )
    assert opportunity.valuation_currency == "USD"
    assert opportunity.expected_value < (0.6 * 40.0 - 0.4 * 20.0)
    assert opportunity.expected_risk > 20.0
    assert opportunity.stop_loss == 1990.0
    assert opportunity.take_profit == 2020.0


def test_rejects_volume_not_aligned_to_broker_step() -> None:
    with pytest.raises(OpportunityValuationError, match="not aligned to broker volume_step"):
        build_market_costed_opportunity(
            market_context=_context(),
            instrument="XAU-USD",
            direction="long",
            entry_price=2000.0,
            stop_loss=1990.0,
            take_profit=2020.0,
            volume=0.015,
            probability=0.6,
            as_of=AS_OF,
            holding_days=1.0,
        )


def test_rejects_contract_size_mismatch_instead_of_using_default() -> None:
    context = _context()
    mismatched_model = replace(context.cost_for("XAU-USD"), contract_size=50.0)
    context = BacktestMarketContext(
        instruments=context.instruments,
        cost_models={("forexer", "XAU-USD"): mismatched_model},
        fx_book=context.fx_book,
        account_currency=context.account_currency,
        max_fx_age=context.max_fx_age,
    )
    with pytest.raises(OpportunityValuationError, match="contract_size differs"):
        build_market_costed_opportunity(
            market_context=context,
            instrument="XAU-USD",
            direction="long",
            entry_price=2000.0,
            stop_loss=1990.0,
            take_profit=2020.0,
            volume=0.02,
            probability=0.6,
            as_of=AS_OF,
            holding_days=1.0,
        )


def test_requires_point_in_time_fx_for_non_account_profit_currency() -> None:
    context = _context()
    spec = InstrumentMarketSpec(
        symbol="XAU-USD",
        venue="forexer",
        quote_currency="EUR",
        contract_size=100.0,
        volume_step=0.01,
        min_volume=0.01,
        max_volume=50.0,
        profit_currency="EUR",
    )
    context = BacktestMarketContext(
        instruments={"XAU-USD": spec},
        cost_models={("forexer", "XAU-USD"): replace(context.cost_for("XAU-USD"), quote_currency="EUR")},
        fx_book=HistoricalFXBook(
            [
                FXRatePoint(
                    base="EUR",
                    quote="USD",
                    rate=1.1,
                    timestamp=AS_OF - timedelta(minutes=5),
                    received_at=AS_OF - timedelta(minutes=4),
                )
            ]
        ),
        account_currency="USD",
        max_fx_age=timedelta(hours=2),
    )
    result = build_market_costed_opportunity(
        market_context=context,
        instrument="XAU-USD",
        direction="long",
        entry_price=2000.0,
        stop_loss=1990.0,
        take_profit=2020.0,
        volume=0.02,
        probability=0.6,
        as_of=AS_OF,
        holding_days=0.0,
    )
    assert result.valuation_currency == "USD"
    assert result.expected_value > 0


def test_rejects_missing_point_in_time_fx_path() -> None:
    context = BacktestMarketContext(
        instruments={
            "XAU-USD": InstrumentMarketSpec(
                symbol="XAU-USD",
                venue="forexer",
                quote_currency="EUR",
                contract_size=100.0,
                volume_step=0.01,
                min_volume=0.01,
                max_volume=50.0,
                profit_currency="EUR",
            )
        },
        cost_models={
            ("forexer", "XAU-USD"): CostModel(
                venue="forexer",
                asset_class="gold",
                spread_bps=2.0,
                commission_bps=0.0,
                slippage_base_bps=0.0,
                slippage_k_sqrt=0.0,
                contract_size=100.0,
                lot_step=0.01,
                min_volume=0.01,
                max_volume=50.0,
            )
        },
        fx_book=HistoricalFXBook([]),
        account_currency="USD",
        max_fx_age=timedelta(hours=2),
    )
    with pytest.raises(OpportunityValuationError, match="FX conversion failed"):
        build_market_costed_opportunity(
            market_context=context,
            instrument="XAU-USD",
            direction="long",
            entry_price=2000.0,
            stop_loss=1990.0,
            take_profit=2020.0,
            volume=0.02,
            probability=0.6,
            as_of=AS_OF,
            holding_days=0.0,
        )
