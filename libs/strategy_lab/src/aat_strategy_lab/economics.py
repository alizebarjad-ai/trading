"""Instrument-aware opportunity valuation using broker specs and point-in-time FX.

The probability is supplied by the caller; this module does not claim to calibrate
or validate model probabilities. All monetary outputs are normalized to the
market context account currency and missing instrument/FX inputs fail closed.
"""

from __future__ import annotations

import math
from dataclasses import replace
from datetime import datetime

from aat_strategy_lab.market_context import BacktestMarketContext
from aat_strategy_lab.opportunity_engine import Opportunity, build_opportunity, score_opportunity


class OpportunityValuationError(ValueError):
    """Raised when an opportunity cannot be valued from explicit market inputs."""


def build_market_costed_opportunity(
    *,
    market_context: BacktestMarketContext,
    instrument: str,
    direction: str,
    entry_price: float,
    stop_loss: float,
    take_profit: float,
    volume: float,
    probability: float,
    as_of: datetime,
    holding_days: float,
    confidence: float = 0.5,
    model_agreement: float = 1.0,
    entry_hypothesis: str = "",
    supporting: list[str] | None = None,
    conflicting: list[str] | None = None,
    model_refs: list[str] | None = None,
    expires_at: str = "",
    decision_ref: str = "",
) -> Opportunity:
    """Build an opportunity with broker-sized payoff, stop risk, costs and FX.

    Volume is in broker lots/contracts as represented by the instrument volume
    step. The cost estimate uses the largest of entry/stop/target notionals for
    both execution legs, making the estimate conservative. Negative swap credits
    are not counted as income. Probability must be calibrated upstream.
    """
    numeric = (entry_price, stop_loss, take_profit, volume, probability, holding_days)
    if not all(math.isfinite(float(value)) for value in numeric):
        raise OpportunityValuationError("prices, volume, probability and holding_days must be finite")
    if entry_price <= 0 or stop_loss <= 0 or take_profit <= 0 or volume <= 0:
        raise OpportunityValuationError("prices and volume must be positive")
    if holding_days < 0:
        raise OpportunityValuationError("holding_days cannot be negative")
    if direction not in {"long", "short"}:
        raise OpportunityValuationError("direction must be long or short")
    if direction == "long" and not stop_loss < entry_price < take_profit:
        raise OpportunityValuationError("long requires stop_loss < entry_price < take_profit")
    if direction == "short" and not take_profit < entry_price < stop_loss:
        raise OpportunityValuationError("short requires take_profit < entry_price < stop_loss")
    if as_of.tzinfo is None:
        raise OpportunityValuationError("as_of must be timezone-aware")

    try:
        spec = market_context.instrument_for(instrument)
        model = market_context.cost_for(instrument)
    except (KeyError, ValueError) as exc:
        raise OpportunityValuationError(str(exc)) from exc

    if spec.contract_size is None or spec.contract_size <= 0:
        raise OpportunityValuationError("broker contract_size is required")
    if not math.isclose(model.contract_size, spec.contract_size, rel_tol=1e-9, abs_tol=1e-12):
        raise OpportunityValuationError(
            "cost model contract_size differs from broker instrument specification"
        )
    if spec.volume_step is not None and not math.isclose(
        model.lot_step, spec.volume_step, rel_tol=1e-9, abs_tol=1e-12
    ):
        raise OpportunityValuationError("cost model lot_step differs from broker volume_step")
    if spec.min_volume is not None and volume + 1e-12 < spec.min_volume:
        raise OpportunityValuationError("volume is below broker minimum")
    if spec.max_volume is not None and volume - 1e-12 > spec.max_volume:
        raise OpportunityValuationError("volume exceeds broker maximum")
    if spec.volume_step is not None:
        volume_steps = volume / spec.volume_step
        nearest_step = round(volume_steps)
        if not math.isclose(volume_steps, nearest_step, rel_tol=1e-9, abs_tol=1e-9):
            raise OpportunityValuationError("volume is not aligned to broker volume_step")
    if model.account_currency and model.account_currency.upper() != market_context.account_currency.upper():
        raise OpportunityValuationError("cost model account_currency differs from market context")
    if model.quote_currency and model.quote_currency.upper() != spec.quote_currency.upper():
        raise OpportunityValuationError("cost model quote_currency differs from instrument specification")

    profit_currency = (spec.profit_currency or spec.quote_currency).upper()
    quote_currency = spec.quote_currency.upper()
    if not profit_currency:
        raise OpportunityValuationError("instrument profit_currency is required")

    contract_value = spec.contract_size * volume
    gross_payoff_profit_ccy = abs(take_profit - entry_price) * contract_value
    gross_loss_profit_ccy = abs(entry_price - stop_loss) * contract_value
    largest_exit_price = max(entry_price, stop_loss, take_profit)
    quote_notional = largest_exit_price * contract_value
    execution_cost_quote = quote_notional * (2.0 * model.one_way_bps()) / 10_000.0
    financing_cost_quote = (
        entry_price * contract_value * max(model.daily_financing_bps, 0.0) / 10_000.0 * holding_days
    )

    try:
        payoff, _ = market_context.fx_book.convert(
            gross_payoff_profit_ccy,
            profit_currency,
            market_context.account_currency,
            as_of=as_of,
            max_age=market_context.max_fx_age,
        )
        expected_loss, _ = market_context.fx_book.convert(
            gross_loss_profit_ccy,
            profit_currency,
            market_context.account_currency,
            as_of=as_of,
            max_age=market_context.max_fx_age,
        )
        execution_cost, _ = market_context.fx_book.convert(
            execution_cost_quote,
            quote_currency,
            market_context.account_currency,
            as_of=as_of,
            max_age=market_context.max_fx_age,
        )
        financing_cost, _ = market_context.fx_book.convert(
            financing_cost_quote,
            quote_currency,
            market_context.account_currency,
            as_of=as_of,
            max_age=market_context.max_fx_age,
        )
    except ValueError as exc:
        raise OpportunityValuationError(f"point-in-time valuation FX conversion failed: {exc}") from exc

    total_cost = execution_cost + financing_cost
    opportunity = build_opportunity(
        instrument=instrument,
        direction=direction,
        probability=probability,
        payoff=payoff,
        expected_loss=expected_loss,
        cost=total_cost,
        valuation_currency=market_context.account_currency,
        confidence=confidence,
        model_agreement=model_agreement,
        entry_hypothesis=entry_hypothesis,
        stop_loss=stop_loss,
        take_profit=take_profit,
        supporting=supporting,
        conflicting=conflicting,
        model_refs=model_refs,
        expires_at=expires_at,
        as_of=as_of.isoformat(),
        decision_ref=decision_ref,
    )
    total_stop_risk = round(expected_loss + total_cost, 6)
    valued = replace(opportunity, expected_risk=total_stop_risk, score=0.0)
    return replace(valued, score=score_opportunity(valued))
