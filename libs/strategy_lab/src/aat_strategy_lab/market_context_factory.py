"""Build a strict backtest market context from PostgreSQL and explicit run config."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from aat_data.gateway import DataGateway, Instrument
from sqlalchemy import Engine

from aat_strategy_lab.costs import CostModel, CostModelError
from aat_strategy_lab.fx_conversion import FXRatePoint, HistoricalFXBook
from aat_strategy_lab.market_context import BacktestMarketContext, InstrumentMarketSpec


class MarketContextConfigError(ValueError):
    """Raised when market-context configuration or database coverage is incomplete."""


def _load_config(value: Path | str | dict[str, Any]) -> dict[str, Any]:
    if isinstance(value, dict):
        return dict(value)
    path = Path(value)
    if not path.is_file():
        raise MarketContextConfigError(f"market context config does not exist: {path}")
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise MarketContextConfigError(f"cannot read market context config {path}: {exc}") from exc
    if not isinstance(payload, dict):
        raise MarketContextConfigError("market context config root must be a JSON object")
    return payload


def _complete_observation(observation: Any, *, timeframe: str, as_of: datetime) -> bool:
    unit = timeframe[-1:].lower()
    if unit not in {"m", "h", "d"} or not timeframe[:-1].isdigit():
        return True
    interval = int(timeframe[:-1]) * ({"m": 60, "h": 3600, "d": 86400}[unit])
    if interval <= 0:
        raise MarketContextConfigError(f"invalid FX timeframe: {timeframe}")
    if as_of.tzinfo is None or observation.timestamp.tzinfo is None:
        raise MarketContextConfigError("FX observation and as_of timestamps must be timezone-aware")
    timestamp = observation.timestamp.astimezone(UTC).timestamp()
    as_of_timestamp = as_of.astimezone(UTC).timestamp()
    return int(timestamp) % interval == 0 and timestamp + interval <= as_of_timestamp


def _instrument_map(gateway: DataGateway, symbols: tuple[str, ...]) -> dict[str, Instrument]:
    all_instruments = gateway.list_instruments()
    matches: dict[str, list[Instrument]] = {}
    for item in all_instruments:
        matches.setdefault(item.symbol, []).append(item)
    missing = sorted(set(symbols) - set(matches))
    if missing:
        raise MarketContextConfigError(f"requested instruments are not seeded: {missing}")
    ambiguous = {
        symbol: [item.venue for item in matches[symbol]]
        for symbol in symbols
        if len(matches[symbol]) != 1
    }
    if ambiguous:
        raise MarketContextConfigError(
            f"requested symbols map to multiple venues; specify a unique symbol: {ambiguous}"
        )
    return {symbol: matches[symbol][0] for symbol in symbols}


def build_market_context_from_gateway(
    gateway: DataGateway,
    *,
    symbols: tuple[str, ...],
    timeframe: str,
    as_of: datetime,
    config: dict[str, Any],
) -> BacktestMarketContext:
    """Build context using exact target instruments, explicit costs and allowlisted FX venues.

    FX venue entries are ordered by preference. For a currency pair, only the first
    configured venue with an instrument is used; observations from multiple venues
    are never mixed into one rate history.
    """
    if not symbols:
        raise MarketContextConfigError("at least one requested symbol is required")
    account_currency = str(config.get("account_currency", "")).strip().upper()
    if not account_currency:
        raise MarketContextConfigError("account_currency is required")
    max_age_seconds = config.get("max_fx_age_seconds")
    if not isinstance(max_age_seconds, int | float) or max_age_seconds <= 0:
        raise MarketContextConfigError("max_fx_age_seconds must be a positive number")
    fx_timeframe = str(config.get("fx_timeframe", timeframe)).strip()
    if not fx_timeframe:
        raise MarketContextConfigError("fx_timeframe is required")
    raw_venues = config.get("fx_venues")
    if not isinstance(raw_venues, list) or not raw_venues:
        raise MarketContextConfigError("fx_venues must be a non-empty ordered list")
    fx_venues = [str(venue).strip().lower() for venue in raw_venues]
    if any(not venue for venue in fx_venues) or len(set(fx_venues)) != len(fx_venues):
        raise MarketContextConfigError("fx_venues must contain unique, non-empty venue names")

    instruments = _instrument_map(gateway, symbols)
    specs: dict[str, InstrumentMarketSpec] = {}
    for symbol, instrument in instruments.items():
        quote = (instrument.quote_ccy or "").strip().upper()
        if not quote:
            raise MarketContextConfigError(f"instrument {symbol} has no quote currency in market_data.instruments")
        specs[symbol] = InstrumentMarketSpec(
            symbol=instrument.symbol,
            venue=instrument.venue,
            quote_currency=quote,
        )

    raw_costs = config.get("cost_models")
    if not isinstance(raw_costs, list):
        raise MarketContextConfigError("cost_models must be a list of explicit per-instrument models")
    cost_models: dict[tuple[str, str], CostModel] = {}
    for item in raw_costs:
        if not isinstance(item, dict) or not isinstance(item.get("model"), dict):
            raise MarketContextConfigError("each cost_models entry requires venue, symbol and model object")
        venue = str(item.get("venue", "")).strip().lower()
        symbol = str(item.get("symbol", "")).strip().upper()
        if not venue or not symbol:
            raise MarketContextConfigError("each cost model requires non-empty venue and symbol")
        key = (venue, symbol)
        if key in cost_models:
            raise MarketContextConfigError(f"duplicate cost model for venue={venue}, symbol={symbol}")
        try:
            model = CostModel.from_dict(dict(item["model"]))
        except (CostModelError, TypeError, ValueError) as exc:
            raise MarketContextConfigError(f"invalid cost model for {venue}/{symbol}: {exc}") from exc
        if model.venue.strip().lower() != venue:
            raise MarketContextConfigError(f"cost model venue mismatch for {venue}/{symbol}")
        if (
            symbol in instruments
            and model.asset_class.lower() != instruments[symbol].asset_class.lower()
        ):
            raise MarketContextConfigError(f"cost model asset class mismatch for {venue}/{symbol}")
        cost_models[key] = model

    for symbol, instrument in instruments.items():
        key = (instrument.venue.strip().lower(), symbol.strip().upper())
        if key not in cost_models:
            raise MarketContextConfigError(
                f"missing explicit cost model for requested instrument venue={key[0]}, symbol={key[1]}"
            )

    all_instruments = gateway.list_instruments()
    fx_candidates: dict[tuple[str, str], dict[str, list[Instrument]]] = {}
    for instrument in all_instruments:
        base = (instrument.base_ccy or "").strip().upper()
        quote = (instrument.quote_ccy or "").strip().upper()
        venue = instrument.venue.strip().lower()
        if instrument.asset_class.lower() != "forex" or not base or not quote or base == quote:
            continue
        if venue in fx_venues:
            fx_candidates.setdefault((base, quote), {}).setdefault(venue, []).append(instrument)

    # Cross-currency paths may need an intermediate pair. Load all pairs from the
    # configured FX venues so the resolver can find a deterministic path.
    points: list[FXRatePoint] = []
    for (base, quote), candidates in sorted(fx_candidates.items()):
        selected = next((venue for venue in fx_venues if venue in candidates), None)
        if selected is None:
            continue
        selected_instruments = candidates[selected]
        if len(selected_instruments) != 1:
            raise MarketContextConfigError(
                f"ambiguous FX instruments for {base}/{quote} at venue={selected}: "
                f"{[item.symbol for item in selected_instruments]}"
            )
        observations = gateway.get_fx_rate_observations(
            base_currency=base,
            quote_currency=quote,
            timeframe=fx_timeframe,
            as_of=as_of,
            venue=selected,
        )
        points.extend(
            FXRatePoint(
                base=observation.base_currency,
                quote=observation.quote_currency,
                rate=observation.rate,
                timestamp=observation.timestamp,
                received_at=observation.received_at,
            )
            for observation in observations
            if _complete_observation(observation, timeframe=fx_timeframe, as_of=as_of)
        )

    fx_book = HistoricalFXBook(points)
    context = BacktestMarketContext(
        instruments=specs,
        cost_models=cost_models,
        fx_book=fx_book,
        account_currency=account_currency,
        max_fx_age=timedelta(seconds=float(max_age_seconds)),
    )
    for symbol, instrument in instruments.items():
        quote = specs[symbol].quote_currency
        if quote == account_currency:
            continue
        bars = gateway.get_bars(
            instrument_id=instrument.instrument_id,
            timeframe=timeframe,
            as_of=as_of,
        )
        if not bars:
            raise MarketContextConfigError(f"no historical bars available to validate FX coverage for {symbol}")
        first_event = min(bar.ts for bar in bars)
        try:
            context.fx_rate_for(symbol, as_of=first_event)
        except ValueError as exc:
            raise MarketContextConfigError(
                f"no fresh point-in-time FX conversion for {symbol} at first market event "
                f"{first_event.isoformat()}: {exc}"
            ) from exc
    return context


def build_market_context(
    engine: Engine,
    *,
    symbols: tuple[str, ...],
    timeframe: str,
    as_of: datetime,
    config: Path | str | dict[str, Any],
) -> BacktestMarketContext:
    """Load JSON configuration and build a market context from PostgreSQL."""
    return build_market_context_from_gateway(
        DataGateway(engine),
        symbols=symbols,
        timeframe=timeframe,
        as_of=as_of,
        config=_load_config(config),
    )
