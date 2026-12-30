"""Build a strict backtest market context from PostgreSQL and explicit run config."""

from __future__ import annotations

import json
import math
from dataclasses import replace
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


def _timeframe_duration(timeframe: str) -> timedelta | None:
    unit = timeframe[-1:].lower()
    if unit not in {"m", "h", "d"} or not timeframe[:-1].isdigit():
        return None
    interval = int(timeframe[:-1]) * ({"m": 60, "h": 3600, "d": 86400}[unit])
    if interval <= 0:
        raise MarketContextConfigError(f"invalid FX timeframe: {timeframe}")
    return timedelta(seconds=interval)


def _complete_observation(observation: Any, *, timeframe: str, as_of: datetime) -> bool:
    duration = _timeframe_duration(timeframe)
    if duration is None:
        return True
    if as_of.tzinfo is None or observation.timestamp.tzinfo is None:
        raise MarketContextConfigError("FX observation and as_of timestamps must be timezone-aware")
    timestamp = observation.timestamp.astimezone(UTC)
    as_of_utc = as_of.astimezone(UTC)
    interval = int(duration.total_seconds())
    return int(timestamp.timestamp()) % interval == 0 and timestamp + duration <= as_of_utc


def _instrument_map(
    gateway: DataGateway,
    symbols: tuple[str, ...],
    *,
    preferred_venues: dict[str, str] | None = None,
) -> dict[str, Instrument]:
    all_instruments = gateway.list_instruments()
    matches: dict[str, list[Instrument]] = {}
    for item in all_instruments:
        matches.setdefault(item.symbol.strip().upper(), []).append(item)
    preferred = {
        key.strip().upper(): value.strip().lower() for key, value in (preferred_venues or {}).items()
    }
    selected: dict[str, Instrument] = {}
    for raw_symbol in symbols:
        symbol = raw_symbol.strip().upper()
        candidates = matches.get(symbol, [])
        if not candidates:
            raise MarketContextConfigError(f"requested instrument is not seeded: {raw_symbol}")
        venue = preferred.get(symbol)
        if venue:
            candidates = [item for item in candidates if item.venue.strip().lower() == venue]
            if not candidates:
                raise MarketContextConfigError(f"no instrument {symbol} exists at configured venue={venue!r}")
        if len(candidates) != 1:
            venues = sorted({item.venue for item in candidates})
            raise MarketContextConfigError(
                f"requested symbol {symbol} maps to multiple venues {venues}; "
                "set instrument_venues or provide exactly one cost-model venue for this symbol"
            )
        selected[raw_symbol] = candidates[0]
    return selected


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
    raw_account_currency = config.get("account_currency")
    if not isinstance(raw_account_currency, str):
        raise MarketContextConfigError("account_currency must be an ISO currency code")
    account_currency = raw_account_currency.strip().upper()
    if len(account_currency) != 3 or not account_currency.isalpha():
        raise MarketContextConfigError("account_currency must be a three-letter ISO currency code")
    max_age_seconds = config.get("max_fx_age_seconds")
    if (
        isinstance(max_age_seconds, bool)
        or not isinstance(max_age_seconds, int | float)
        or not math.isfinite(float(max_age_seconds))
        or max_age_seconds <= 0
    ):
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

    raw_costs = config.get("cost_models")
    if not isinstance(raw_costs, list):
        raise MarketContextConfigError("cost_models must be a list of explicit per-instrument models")

    raw_instrument_venues = config.get("instrument_venues", {})
    if not isinstance(raw_instrument_venues, dict):
        raise MarketContextConfigError("instrument_venues must be an object mapping symbol to venue")
    preferred_venues: dict[str, str] = {}
    requested = {symbol.strip().upper() for symbol in symbols}
    for raw_symbol, raw_venue in raw_instrument_venues.items():
        symbol = str(raw_symbol).strip().upper()
        venue = str(raw_venue).strip().lower()
        if symbol not in requested or not venue:
            raise MarketContextConfigError(
                f"instrument_venues contains an unknown symbol or empty venue: {raw_symbol!r}"
            )
        preferred_venues[symbol] = venue

    configured_cost_venues: dict[str, set[str]] = {}
    for item in raw_costs:
        if not isinstance(item, dict):
            raise MarketContextConfigError("each cost_models entry must be an object")
        symbol = str(item.get("symbol", "")).strip().upper()
        venue = str(item.get("venue", "")).strip().lower()
        if symbol in requested and venue:
            configured_cost_venues.setdefault(symbol, set()).add(venue)
    for symbol in requested:
        if symbol not in preferred_venues and len(configured_cost_venues.get(symbol, set())) == 1:
            preferred_venues[symbol] = next(iter(configured_cost_venues[symbol]))

    instruments = _instrument_map(gateway, symbols, preferred_venues=preferred_venues)
    default_require_broker_spec = any(
        instrument.asset_class.strip().lower() in {"forex", "gold"} for instrument in instruments.values()
    )
    require_broker_spec = config.get("require_broker_specification", default_require_broker_spec)
    if not isinstance(require_broker_spec, bool):
        raise MarketContextConfigError("require_broker_specification must be a boolean")
    broker_specs: dict[str, Any] = {}
    if require_broker_spec:
        spec_loader = getattr(gateway, "get_instrument_specification", None)
        if not callable(spec_loader):
            raise MarketContextConfigError(
                "gateway does not support broker specifications; apply migration 0020 first"
            )
        for symbol, instrument in instruments.items():
            broker_spec = spec_loader(
                instrument_id=instrument.instrument_id,
                source=instrument.venue,
                as_of=as_of,
            )
            if broker_spec is None:
                raise MarketContextConfigError(
                    f"no effective broker specification for {instrument.venue}/{symbol} at {as_of.isoformat()}"
                )
            broker_specs[symbol] = broker_spec
    specs: dict[str, InstrumentMarketSpec] = {}
    for symbol, instrument in instruments.items():
        base = (instrument.base_ccy or "").strip().upper()
        quote = (instrument.quote_ccy or "").strip().upper()
        if instrument.asset_class.lower() == "forex" and (len(base) != 3 or not base.isalpha()):
            raise MarketContextConfigError(
                f"instrument {symbol} has no valid three-letter base currency in market_data.instruments"
            )
        if len(quote) != 3 or not quote.isalpha():
            raise MarketContextConfigError(
                f"instrument {symbol} has no valid three-letter quote currency in market_data.instruments"
            )
        broker_spec = broker_specs.get(symbol)
        specs[symbol] = InstrumentMarketSpec(
            symbol=instrument.symbol,
            venue=instrument.venue,
            quote_currency=quote,
            contract_size=(
                float(broker_spec.contract_size)
                if broker_spec is not None
                else float(instrument.contract_size)
            ),
            tick_size=(
                float(broker_spec.tick_size) if broker_spec is not None else float(instrument.tick_size)
            ),
            min_notional=float(instrument.min_notional),
            point=float(broker_spec.point)
            if broker_spec is not None and broker_spec.point is not None
            else None,
            digits=broker_spec.digits if broker_spec is not None else None,
            tick_value_profit=(
                float(broker_spec.tick_value_profit)
                if broker_spec is not None and broker_spec.tick_value_profit is not None
                else None
            ),
            tick_value_loss=(
                float(broker_spec.tick_value_loss)
                if broker_spec is not None and broker_spec.tick_value_loss is not None
                else None
            ),
            min_volume=(
                float(broker_spec.volume_min)
                if broker_spec is not None and broker_spec.volume_min is not None
                else None
            ),
            max_volume=(
                float(broker_spec.volume_max)
                if broker_spec is not None and broker_spec.volume_max is not None
                else None
            ),
            volume_step=(
                float(broker_spec.volume_step) if broker_spec is not None else float(instrument.lot_step)
            ),
            stops_level=broker_spec.stops_level if broker_spec is not None else None,
            freeze_level=broker_spec.freeze_level if broker_spec is not None else None,
            trade_calc_mode=broker_spec.trade_calc_mode if broker_spec is not None else None,
            profit_currency=broker_spec.profit_currency if broker_spec is not None else None,
            margin_currency=broker_spec.margin_currency if broker_spec is not None else None,
            specification_source=broker_spec.source if broker_spec is not None else None,
            specification_verified=broker_spec.verified if broker_spec is not None else None,
        )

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
        raw_model = dict(item["model"])
        try:
            model = CostModel.from_dict(raw_model)
        except (CostModelError, TypeError, ValueError) as exc:
            raise MarketContextConfigError(f"invalid cost model for {venue}/{symbol}: {exc}") from exc
        if model.venue.strip().lower() != venue:
            raise MarketContextConfigError(f"cost model venue mismatch for {venue}/{symbol}")
        if symbol in instruments and venue == instruments[symbol].venue.strip().lower():
            instrument = instruments[symbol]
            if model.asset_class.lower() != instrument.asset_class.lower():
                raise MarketContextConfigError(f"cost model asset class mismatch for {venue}/{symbol}")
            broker_spec = broker_specs.get(symbol)
            if instrument.asset_class.lower() == "forex":
                has_broker_volume_limits = (
                    broker_spec is not None
                    and broker_spec.volume_min is not None
                    and broker_spec.volume_max is not None
                )
                missing_spec = [
                    field
                    for field in ("min_volume", "max_volume")
                    if raw_model.get(field) is None and not has_broker_volume_limits
                ]
                if missing_spec:
                    raise MarketContextConfigError(
                        f"Forex cost model for {venue}/{symbol} requires broker volume limits "
                        f"or explicit {missing_spec}"
                    )
                db_contract = float(
                    broker_spec.contract_size if broker_spec is not None else instrument.contract_size
                )
                db_lot_step = float(
                    broker_spec.volume_step if broker_spec is not None else instrument.lot_step
                )
                if not math.isfinite(db_contract) or db_contract <= 0:
                    raise MarketContextConfigError(
                        f"invalid contract_size in market_data.instruments for {symbol}"
                    )
                if not math.isfinite(db_lot_step) or db_lot_step <= 0:
                    raise MarketContextConfigError(
                        f"invalid lot_step in market_data.instruments for {symbol}"
                    )
                if "contract_size" in raw_model and not math.isclose(
                    float(raw_model["contract_size"]), db_contract, rel_tol=1e-9
                ):
                    raise MarketContextConfigError(
                        f"cost model contract_size conflicts with market_data.instruments for {symbol}"
                    )
                if "lot_step" in raw_model and not math.isclose(
                    float(raw_model["lot_step"]), db_lot_step, rel_tol=1e-9
                ):
                    raise MarketContextConfigError(
                        f"cost model lot_step conflicts with market_data.instruments for {symbol}"
                    )
                for field, expected in (
                    ("base_currency", instrument.base_ccy),
                    ("quote_currency", instrument.quote_ccy),
                    ("account_currency", account_currency),
                ):
                    configured = raw_model.get(field)
                    if (
                        configured is not None
                        and str(configured).strip().upper() != str(expected).strip().upper()
                    ):
                        raise MarketContextConfigError(
                            f"cost model {field} conflicts with instrument/account metadata for {symbol}"
                        )
                model_min_volume = (
                    float(broker_spec.volume_min)
                    if broker_spec is not None and broker_spec.volume_min is not None
                    else float(raw_model.get("min_volume", model.min_volume))
                )
                model_max_volume = (
                    float(broker_spec.volume_max)
                    if broker_spec is not None and broker_spec.volume_max is not None
                    else float(raw_model.get("max_volume", model.max_volume))
                )
                if broker_spec is not None:
                    for volume_field, configured_volume, expected_volume in (
                        ("min_volume", raw_model.get("min_volume"), model_min_volume),
                        ("max_volume", raw_model.get("max_volume"), model_max_volume),
                    ):
                        if configured_volume is not None and not math.isclose(
                            float(configured_volume), expected_volume, rel_tol=1e-9
                        ):
                            raise MarketContextConfigError(
                                f"cost model {volume_field} conflicts with broker specification for {symbol}"
                            )
                model = replace(
                    model,
                    contract_size=db_contract,
                    lot_step=db_lot_step,
                    min_volume=model_min_volume,
                    max_volume=model_max_volume,
                    base_currency=str(
                        instrument.base_ccy or raw_model.get("base_currency") or model.base_currency or ""
                    ).upper(),
                    quote_currency=str(
                        instrument.quote_ccy or raw_model.get("quote_currency") or model.quote_currency or ""
                    ).upper(),
                    account_currency=account_currency,
                )
            elif broker_spec is not None:
                spec_contract_size = float(broker_spec.contract_size)
                spec_volume_step = float(broker_spec.volume_step)
                if not math.isfinite(spec_contract_size) or spec_contract_size <= 0:
                    raise MarketContextConfigError(f"invalid broker contract_size for {venue}/{symbol}")
                if not math.isfinite(spec_volume_step) or spec_volume_step <= 0:
                    raise MarketContextConfigError(f"invalid broker volume_step for {venue}/{symbol}")
                for spec_field, configured_value, expected_value in (
                    ("contract_size", raw_model.get("contract_size"), spec_contract_size),
                    ("lot_step", raw_model.get("lot_step"), spec_volume_step),
                    (
                        "min_volume",
                        raw_model.get("min_volume"),
                        float(broker_spec.volume_min) if broker_spec.volume_min is not None else None,
                    ),
                    (
                        "max_volume",
                        raw_model.get("max_volume"),
                        float(broker_spec.volume_max) if broker_spec.volume_max is not None else None,
                    ),
                ):
                    if (
                        configured_value is not None
                        and expected_value is not None
                        and not math.isclose(float(configured_value), expected_value, rel_tol=1e-9)
                    ):
                        raise MarketContextConfigError(
                            f"cost model {spec_field} conflicts with broker specification for {symbol}"
                        )
                model = replace(
                    model,
                    contract_size=spec_contract_size,
                    lot_step=spec_volume_step,
                    min_volume=(
                        float(broker_spec.volume_min)
                        if broker_spec.volume_min is not None
                        else model.min_volume
                    ),
                    max_volume=(
                        float(broker_spec.volume_max)
                        if broker_spec.volume_max is not None
                        else model.max_volume
                    ),
                    base_currency=str(instrument.base_ccy or "").upper(),
                    quote_currency=str(instrument.quote_ccy or "").upper(),
                    account_currency=account_currency,
                )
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
                # Historical bars may be backfilled years later. Their effective
                # availability is the candle close, not the database ingestion time.
                received_at=observation.timestamp + (_timeframe_duration(fx_timeframe) or timedelta()),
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
            raise MarketContextConfigError(
                f"no historical bars available to validate FX coverage for {symbol}"
            )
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
