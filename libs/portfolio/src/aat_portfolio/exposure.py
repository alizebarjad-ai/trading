"""Point-in-time FX portfolio currency exposure, independent of persistence."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any


@dataclass(frozen=True)
class FXPosition:
    """An open FX position expressed in broker contract units."""

    portfolio_id: str
    position_id: str
    instrument_id: str
    venue: str
    symbol: str
    side: str
    quantity: Decimal
    contract_size: Decimal
    contract_spec_source: str
    contract_spec_observation_id: str
    contract_spec_effective_from: datetime
    contract_spec_observed_at: datetime
    contract_spec_received_at: datetime
    base_currency: str
    quote_currency: str
    mark_price: Decimal
    mark_source: str
    mark_observation_id: str
    mark_observed_at: datetime
    mark_received_at: datetime


@dataclass(frozen=True)
class FXConversion:
    """A source-backed rate converting one currency into portfolio currency."""

    currency: str
    rate_to_portfolio: Decimal
    source: str
    observation_id: str
    venue: str
    instrument_id: str
    observed_at: datetime
    received_at: datetime


def _aware(value: datetime, field: str) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{field} must be timezone-aware")
    return value


def _positive(value: Decimal, field: str) -> Decimal:
    if not value.is_finite() or value <= 0:
        raise ValueError(f"{field} must be finite and positive")
    return value


def _currency(value: str, field: str) -> str:
    normalized = value.strip().upper()
    if len(normalized) != 3 or not normalized.isascii() or not normalized.isalpha():
        raise ValueError(f"{field} must be a three-letter currency code")
    return normalized


def build_currency_exposure_map(
    positions: list[FXPosition],
    conversions: list[FXConversion],
    *,
    portfolio_id: str,
    portfolio_currency: str,
    as_of: datetime,
    max_observation_age: timedelta = timedelta(minutes=5),
) -> dict[str, Any]:
    """Aggregate signed base/quote legs and convert them using explicit PIT rates.

    No cross-rate triangulation, venue substitution, stale-rate fallback, or
    inferred contract sizing is performed. Missing conversions remain visible
    as unconverted native-currency exposure.
    """
    cutoff = _aware(as_of, "as_of")
    base_ccy = _currency(portfolio_currency, "portfolio_currency")
    if not portfolio_id.strip():
        raise ValueError("portfolio_id is required")
    if max_observation_age < timedelta(0):
        raise ValueError("max_observation_age must not be negative")

    conversion_by_currency: dict[str, FXConversion] = {}
    for observation in conversions:
        currency = _currency(observation.currency, "conversion.currency")
        if currency == base_ccy:
            raise ValueError("portfolio base currency uses the explicit identity conversion")
        if currency in conversion_by_currency:
            raise ValueError(f"duplicate conversion for {currency}")
        _positive(observation.rate_to_portfolio, f"conversion rate for {currency}")
        if not all(
            str(value).strip()
            for value in (
                observation.source,
                observation.observation_id,
                observation.venue,
                observation.instrument_id,
            )
        ):
            raise ValueError(f"conversion provenance is incomplete for {currency}")
        observed = _aware(observation.observed_at, "observation.observed_at")
        received = _aware(observation.received_at, "observation.received_at")
        if observed > received or received > cutoff:
            raise ValueError(f"conversion timestamps are not point-in-time eligible for {currency}")
        conversion_by_currency[currency] = observation

    seen_positions: set[str] = set()
    native: dict[str, dict[str, Decimal]] = {}
    position_rows: list[dict[str, Any]] = []
    for position in positions:
        if position.portfolio_id != portfolio_id:
            raise ValueError("all positions must belong to the requested portfolio")
        if not position.position_id.strip() or position.position_id in seen_positions:
            raise ValueError("position IDs must be non-empty and unique")
        seen_positions.add(position.position_id)
        if not all(str(value).strip() for value in (position.instrument_id, position.venue, position.symbol)):
            raise ValueError("position instrument identity must be complete")
        side = position.side.strip().casefold()
        if side not in {"buy", "sell"}:
            raise ValueError(f"unsupported FX position side: {position.side!r}")
        quantity = _positive(position.quantity, "position quantity")
        contract_size = _positive(position.contract_size, "position contract_size")
        mark_price = _positive(position.mark_price, "position mark_price")
        base = _currency(position.base_currency, "position.base_currency")
        quote = _currency(position.quote_currency, "position.quote_currency")
        if base == quote:
            raise ValueError("position base and quote currencies must differ")
        if not position.mark_source.strip() or not position.mark_observation_id.strip():
            raise ValueError("position mark provenance is required")
        if not position.contract_spec_source.strip() or not position.contract_spec_observation_id.strip():
            raise ValueError("verified contract specification provenance is required")
        spec_effective = _aware(position.contract_spec_effective_from, "contract_spec_effective_from")
        spec_observed = _aware(position.contract_spec_observed_at, "contract_spec_observed_at")
        spec_received = _aware(position.contract_spec_received_at, "contract_spec_received_at")
        if spec_effective > cutoff or spec_observed > spec_received or spec_received > cutoff:
            raise ValueError(f"contract specification is not point-in-time eligible: {position.position_id}")
        observed = _aware(position.mark_observed_at, "mark_observed_at")
        received = _aware(position.mark_received_at, "mark_received_at")
        if observed > received or received > cutoff:
            raise ValueError(f"position mark is not point-in-time eligible: {position.position_id}")
        if cutoff - observed > max_observation_age:
            raise ValueError(f"position mark is stale: {position.position_id}")

        signed_units = quantity * contract_size * (Decimal("1") if side == "buy" else Decimal("-1"))
        legs = ((base, signed_units), (quote, -signed_units * mark_price))
        for currency, amount in legs:
            bucket = native.setdefault(currency, {"net": Decimal("0"), "gross": Decimal("0")})
            bucket["net"] += amount
            bucket["gross"] += abs(amount)
        position_rows.append(
            {
                "portfolio_id": position.portfolio_id,
                "position_id": position.position_id,
                "instrument_id": position.instrument_id,
                "venue": position.venue,
                "symbol": position.symbol,
                "side": side,
                "base_units": str(signed_units),
                "contract_size": str(contract_size),
                "contract_spec_source": position.contract_spec_source,
                "contract_spec_observation_id": position.contract_spec_observation_id,
                "contract_spec_effective_from": spec_effective.isoformat(),
                "contract_spec_observed_at": spec_observed.isoformat(),
                "contract_spec_received_at": spec_received.isoformat(),
                "mark_price": str(mark_price),
                "mark_source": position.mark_source,
                "mark_observation_id": position.mark_observation_id,
                "mark_observed_at": observed.isoformat(),
                "mark_received_at": received.isoformat(),
            }
        )

    currencies: dict[str, Any] = {}
    missing: list[str] = []
    for currency, amounts in sorted(native.items()):
        if currency == base_ccy:
            rate = Decimal("1")
            conversion_status = "identity"
            conversion_ref: dict[str, Any] = {
                "source": "portfolio_base_currency",
                "observation_id": "identity",
                "venue": None,
                "instrument_id": None,
                "observed_at": cutoff.isoformat(),
                "received_at": cutoff.isoformat(),
            }
        else:
            selected_conversion = conversion_by_currency.get(currency)
            if selected_conversion is None:
                rate = None
                conversion_status = "missing"
                conversion_ref = {}
            else:
                observed = _aware(selected_conversion.observed_at, "conversion.observed_at")
                received = _aware(selected_conversion.received_at, "conversion.received_at")
                if cutoff - observed > max_observation_age:
                    rate = None
                    conversion_status = "stale"
                else:
                    rate = selected_conversion.rate_to_portfolio
                    conversion_status = "available"
                conversion_ref = {
                    "source": selected_conversion.source,
                    "observation_id": selected_conversion.observation_id,
                    "venue": selected_conversion.venue,
                    "instrument_id": selected_conversion.instrument_id,
                    "observed_at": observed.isoformat(),
                    "received_at": received.isoformat(),
                }
        if rate is None:
            missing.append(currency)
            converted_net = converted_gross = None
        else:
            converted_net = amounts["net"] * rate
            converted_gross = amounts["gross"] * rate
        currencies[currency] = {
            "net_amount": str(amounts["net"]),
            "gross_amount": str(amounts["gross"]),
            "conversion_rate": str(rate) if rate is not None else None,
            "converted_net": str(converted_net) if converted_net is not None else None,
            "converted_gross": str(converted_gross) if converted_gross is not None else None,
            "conversion_status": conversion_status,
            "conversion_provenance": conversion_ref,
        }

    status = "unavailable" if not positions else ("partial" if missing else "complete")
    return {
        "status": status,
        "as_of": cutoff.isoformat(),
        "portfolio_id": portfolio_id,
        "portfolio_currency": base_ccy,
        "position_count": len(position_rows),
        "currencies": currencies,
        "unconverted_currencies": missing,
        "positions": position_rows,
        "semantics": (
            "Signed FX base/quote notional exposure using broker contract size and "
            "point-in-time marks; converted values require explicit source-backed FX rates. "
            "Not a risk limit or trade instruction."
        ),
    }
