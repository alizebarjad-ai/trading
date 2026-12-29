"""Import a read-only MT5 specification snapshot into market_data.

Dry-run is the default. --apply is required to write. The importer never
places orders and never changes existing instruments or Yahoo history.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from sqlalchemy import create_engine, text

VENUE = "forexer"
SOURCE = "forexer_mt5"
SYMBOL_MAP = {
    "EURUSD": ("EUR-USD", "forex", "EUR", "USD"),
    "GBPUSD": ("GBP-USD", "forex", "GBP", "USD"),
    "USDJPY": ("USD-JPY", "forex", "USD", "JPY"),
    # XAU is the canonical traded asset; MT5 reports currency_base=USD for
    # this CFD, which is retained verbatim in raw_spec, not misused as base_ccy.
    "XAUUSD": ("XAU-USD", "gold", "XAU", "USD"),
}


class ImportValidationError(ValueError):
    """Raised when an MT5 report is unsafe or incomplete to import."""


@dataclass(frozen=True)
class PreparedInstrument:
    requested: str
    symbol: str
    asset_class: str
    base_ccy: str
    quote_ccy: str
    venue_symbol: str
    contract_size: Decimal
    tick_size: Decimal
    lot_step: Decimal
    min_volume: Decimal
    max_volume: Decimal
    digits: int
    point: Decimal
    tick_value_profit: Decimal | None
    tick_value_loss: Decimal | None
    stops_level: int | None
    freeze_level: int | None
    trade_calc_mode: str | None
    profit_currency: str
    margin_currency: str
    bid: Decimal
    ask: Decimal
    spread_bps: Decimal
    tick_at: datetime
    effective_from: datetime
    observed_at: datetime
    raw_spec: dict[str, Any]


def _decimal(value: Any, field: str, *, positive: bool = False, nullable: bool = False) -> Decimal | None:
    if value is None and nullable:
        return None
    if isinstance(value, bool):
        raise ImportValidationError(f"{field} must be numeric, not boolean")
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise ImportValidationError(f"{field} must be numeric") from exc
    if not result.is_finite() or (positive and result <= 0):
        raise ImportValidationError(f"{field} must be finite" + (" and positive" if positive else ""))
    return result


def _timestamp(value: Any, field: str) -> datetime:
    if not isinstance(value, str):
        raise ImportValidationError(f"{field} must be an ISO-8601 timestamp")
    try:
        result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ImportValidationError(f"{field} is not a valid ISO-8601 timestamp") from exc
    if result.tzinfo is None:
        raise ImportValidationError(f"{field} must include a timezone")
    return result.astimezone(UTC)


def _epoch_timestamp(value: Any, field: str) -> datetime:
    if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(float(value)):
        raise ImportValidationError(f"{field} must be a finite Unix timestamp")
    return datetime.fromtimestamp(float(value), tz=UTC)


def prepare_report(report: dict[str, Any]) -> list[PreparedInstrument]:
    if report.get("schema_version") != 1 or report.get("read_only") is not True:
        raise ImportValidationError("unsupported report schema or report is not marked read_only")
    terminal = report.get("terminal")
    account = report.get("account")
    if not isinstance(terminal, dict) or terminal.get("connected") is not True:
        raise ImportValidationError("MT5 terminal must be connected")
    if not isinstance(account, dict) or account.get("currency") != "USD":
        raise ImportValidationError("Forexer account currency must be explicitly USD for this import profile")
    if account.get("company") != "Forexer Limited" or account.get("server") != "FOREXer-Server":
        raise ImportValidationError("report does not match the expected Forexer server")
    if account.get("trade_mode_name") != "ACCOUNT_TRADE_MODE_REAL":
        raise ImportValidationError("expected the connected Forexer real account snapshot")
    if terminal.get("trade_allowed") is not False or account.get("trade_expert") is not False:
        raise ImportValidationError("unexpected terminal trading permissions; refusing this read-only import profile")

    generated_at = _timestamp(report.get("generated_at"), "generated_at")
    symbols = report.get("symbols")
    unresolved = report.get("unresolved_symbols")
    if not isinstance(symbols, dict) or set(symbols) != set(SYMBOL_MAP) or unresolved != []:
        raise ImportValidationError("all four required symbols must resolve without ambiguity")
    if account.get("trade_allowed") is not True:
        raise ImportValidationError("broker account does not report trading permission; refusing unexpected account state")
    prepared: list[PreparedInstrument] = []
    for requested, (symbol, asset_class, base_ccy, quote_ccy) in SYMBOL_MAP.items():
        raw = symbols.get(requested)
        if not isinstance(raw, dict):
            raise ImportValidationError(f"missing resolved symbol: {requested}")
        if raw.get("name") != requested:
            raise ImportValidationError(f"{requested}: resolved broker symbol name mismatch")
        if raw.get("trade_mode_name") != "SYMBOL_TRADE_MODE_FULL":
            raise ImportValidationError(f"{requested}: broker does not report full trading mode")
        if raw.get("currency_profit") != quote_ccy:
            raise ImportValidationError(f"{requested}: profit currency conflicts with canonical quote currency")
        tick = raw.get("tick_snapshot")
        if not isinstance(tick, dict):
            raise ImportValidationError(f"{requested}: missing tick snapshot")
        bid = _decimal(tick.get("bid"), f"{requested}.bid", positive=True)
        ask = _decimal(tick.get("ask"), f"{requested}.ask", positive=True)
        assert bid is not None and ask is not None
        if ask < bid:
            raise ImportValidationError(f"{requested}: ask is below bid")
        time_msc = tick.get("time_msc")
        if time_msc is not None:
            if isinstance(time_msc, bool) or not isinstance(time_msc, int | float) or not math.isfinite(float(time_msc)):
                raise ImportValidationError(f"{requested}.tick time_msc must be a finite Unix timestamp")
            tick_at = datetime.fromtimestamp(float(time_msc) / 1000, tz=UTC)
        else:
            tick_at = _epoch_timestamp(tick.get("time"), f"{requested}.tick time")
        if tick_at > generated_at:
            raise ImportValidationError(f"{requested}: tick timestamp is later than report generation")
        point = _decimal(raw.get("point"), f"{requested}.point", positive=True)
        tick_size = _decimal(raw.get("trade_tick_size"), f"{requested}.trade_tick_size", positive=True)
        contract_size = _decimal(raw.get("trade_contract_size"), f"{requested}.contract_size", positive=True)
        lot_step = _decimal(raw.get("volume_step"), f"{requested}.volume_step", positive=True)
        min_volume = _decimal(raw.get("volume_min"), f"{requested}.volume_min", positive=True)
        max_volume = _decimal(raw.get("volume_max"), f"{requested}.volume_max", positive=True)
        assert point is not None and tick_size is not None and contract_size is not None
        assert lot_step is not None and min_volume is not None and max_volume is not None
        if max_volume < min_volume:
            raise ImportValidationError(f"{requested}: max volume is below min volume")
        if bid == 0 or ask == 0:
            raise ImportValidationError(f"{requested}: invalid quote")
        midpoint = (bid + ask) / Decimal("2")
        spread_bps = (ask - bid) / midpoint * Decimal("10000")
        digits = raw.get("digits")
        if isinstance(digits, bool) or not isinstance(digits, int) or digits < 0:
            raise ImportValidationError(f"{requested}: digits must be a non-negative integer")
        tick_profit = _decimal(raw.get("trade_tick_value_profit"), f"{requested}.tick_value_profit", nullable=True)
        tick_loss = _decimal(raw.get("trade_tick_value_loss"), f"{requested}.tick_value_loss", nullable=True)
        if (tick_profit is not None and tick_profit < 0) or (tick_loss is not None and tick_loss < 0):
            raise ImportValidationError(f"{requested}: tick values cannot be negative")
        if raw.get("swap_mode_name") != "SYMBOL_SWAP_MODE_DISABLED":
            raise ImportValidationError(
                f"{requested}: swap mode is not disabled; cost treatment requires explicit review"
            )
        prepared.append(
            PreparedInstrument(
                requested=requested,
                symbol=symbol,
                asset_class=asset_class,
                base_ccy=base_ccy,
                quote_ccy=quote_ccy,
                venue_symbol=requested,
                contract_size=contract_size,
                tick_size=tick_size,
                lot_step=lot_step,
                min_volume=min_volume,
                max_volume=max_volume,
                digits=digits,
                point=point,
                tick_value_profit=tick_profit,
                tick_value_loss=tick_loss,
                stops_level=int(raw["trade_stops_level"]) if raw.get("trade_stops_level") is not None else None,
                freeze_level=int(raw["trade_freeze_level"]) if raw.get("trade_freeze_level") is not None else None,
                trade_calc_mode=raw.get("trade_calc_mode_name"),
                profit_currency=str(raw["currency_profit"]),
                margin_currency=str(raw["currency_margin"]),
                bid=bid,
                ask=ask,
                spread_bps=spread_bps,
                tick_at=tick_at,
                effective_from=generated_at,
                observed_at=generated_at,
                raw_spec=raw,
            )
        )
    return prepared


def _existing_instrument(conn: Any, item: PreparedInstrument) -> Any:
    return conn.execute(
        text(
            "SELECT instrument_id, asset_class, base_ccy, quote_ccy, contract_size, tick_size, "
            "lot_step, venue_symbol FROM market_data.instruments "
            "WHERE symbol=:symbol AND venue=:venue FOR UPDATE"
        ),
        {"symbol": item.symbol, "venue": VENUE},
    ).mappings().first()


def import_report(engine: Any, report: dict[str, Any], *, apply: bool) -> dict[str, Any]:
    prepared = prepare_report(report)
    actions: list[dict[str, Any]] = []
    with engine.begin() as conn:
        # Serialize importer runs and make the read/check/write sequence idempotent.
        conn.execute(text("SELECT pg_advisory_xact_lock(724190261, 1)"))
        ids: dict[str, str] = {}
        for item in prepared:
            existing = _existing_instrument(conn, item)
            if existing is None:
                ids[item.symbol] = ""
                actions.append({"symbol": item.symbol, "instrument": "insert"})
            else:
                expected = (
                    item.asset_class, item.base_ccy, item.quote_ccy, item.contract_size,
                    item.tick_size, item.lot_step, item.venue_symbol,
                )
                actual = (
                    existing["asset_class"], existing["base_ccy"], existing["quote_ccy"],
                    Decimal(existing["contract_size"]), Decimal(existing["tick_size"]),
                    Decimal(existing["lot_step"]), existing["venue_symbol"],
                )
                if actual != expected:
                    raise ImportValidationError(
                        f"{item.symbol}@{VENUE} already exists with conflicting metadata; no overwrite is allowed"
                    )
                ids[item.symbol] = str(existing["instrument_id"])
                actions.append({"symbol": item.symbol, "instrument": "reuse"})

        if not apply:
            return {
                "mode": "dry-run",
                "symbols": actions,
                "spec_rows": len(prepared),
                "cost_rows": len(prepared),
                "spread_rows": len(prepared),
                "writes_performed": False,
            }

        for item in prepared:
            instrument_id = ids[item.symbol]
            if not instrument_id:
                instrument_id = str(
                    conn.execute(
                        text(
                            "INSERT INTO market_data.instruments "
                            "(instrument_id, symbol, asset_class, venue, base_ccy, quote_ccy, "
                            "contract_size, tick_size, lot_step, min_notional, tradable, venue_symbol) "
                            "VALUES (gen_random_uuid(), :symbol, :asset_class, :venue, :base, :quote, "
                            ":contract, :tick, :lot, 0, true, :venue_symbol) RETURNING instrument_id"
                        ),
                        {
                            "symbol": item.symbol, "asset_class": item.asset_class, "venue": VENUE,
                            "base": item.base_ccy, "quote": item.quote_ccy,
                            "contract": item.contract_size, "tick": item.tick_size,
                            "lot": item.lot_step, "venue_symbol": item.venue_symbol,
                        },
                    ).scalar_one()
                )
                ids[item.symbol] = instrument_id

            conn.execute(
                text(
                    "INSERT INTO market_data.instrument_specs "
                    "(instrument_id, source, effective_from, observed_at, received_at, digits, point, "
                    "tick_size, tick_value_profit, tick_value_loss, volume_min, volume_max, volume_step, "
                    "stops_level, freeze_level, trade_calc_mode, base_currency, profit_currency, "
                    "margin_currency, contract_size, verified, raw_spec) "
                    "VALUES (:id, :source, :effective, :observed, now(), :digits, :point, :tick, "
                    ":tick_profit, :tick_loss, :volume_min, :volume_max, :volume_step, :stops, :freeze, "
                    ":calc_mode, :base, :profit, :margin, :contract, false, CAST(:raw AS jsonb)) "
                    "ON CONFLICT (instrument_id, source, effective_from) DO NOTHING"
                ),
                {
                    "id": instrument_id, "source": SOURCE, "effective": item.effective_from,
                    "observed": item.observed_at, "digits": item.digits, "point": item.point,
                    "tick": item.tick_size, "tick_profit": item.tick_value_profit,
                    "tick_loss": item.tick_value_loss, "volume_min": item.min_volume,
                    "volume_max": item.max_volume, "volume_step": item.lot_step,
                    "stops": item.stops_level, "freeze": item.freeze_level,
                    "calc_mode": item.trade_calc_mode, "base": item.base_ccy,
                    "profit": item.profit_currency, "margin": item.margin_currency,
                    "contract": item.contract_size,
                    "raw": json.dumps({"symbol": item.raw_spec, "account_currency": "USD"}, allow_nan=False),
                },
            )
            raw_costs = {
                "commission": item.raw_spec.get("commission"),
                "swap_mode": item.raw_spec.get("swap_mode_name"),
                "swap_long_reported": item.raw_spec.get("swap_long"),
                "swap_short_reported": item.raw_spec.get("swap_short"),
                "note": "Unverified broker snapshot; commission is unknown and swap mode is disabled.",
            }
            conn.execute(
                text(
                    "INSERT INTO market_data.instrument_costs "
                    "(instrument_id, source, effective_from, observed_at, received_at, "
                    "commission_value, commission_currency, commission_basis, commission_side, "
                    "swap_long, swap_short, swap_mode, triple_swap_day, verified, raw_costs) "
                    "VALUES (:id, :source, :effective, :observed, now(), NULL, NULL, NULL, NULL, "
                    "NULL, NULL, 'disabled_unverified', :triple_day, false, CAST(:raw AS jsonb)) "
                    "ON CONFLICT (instrument_id, source, effective_from) DO NOTHING"
                ),
                {
                    "id": instrument_id, "source": SOURCE, "effective": item.effective_from,
                    "observed": item.observed_at,
                    "triple_day": item.raw_spec.get("swap_rollover3days"),
                    "raw": json.dumps(raw_costs, allow_nan=False),
                },
            )
            conn.execute(
                text(
                    "INSERT INTO market_data.spreads "
                    "(instrument_id, ts, bid, ask, spread_bps, received_at) "
                    "SELECT :id, :ts, :bid, :ask, :bps, now() "
                    "WHERE NOT EXISTS (SELECT 1 FROM market_data.spreads "
                    "WHERE instrument_id=:id AND ts=:ts AND bid=:bid AND ask=:ask)"
                ),
                {
                    "id": instrument_id, "ts": item.tick_at, "bid": item.bid,
                    "ask": item.ask, "bps": item.spread_bps,
                },
            )
    return {
        "mode": "applied",
        "symbols": actions,
        "spec_rows": len(prepared),
        "cost_rows": len(prepared),
        "spread_rows": len(prepared),
        "writes_performed": True,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate/import Forexer MT5 specs (dry-run by default).")
    parser.add_argument("--report", required=True, help="Path to forexer-mt5-specs.json")
    parser.add_argument("--apply", action="store_true", help="Commit validated rows; default is dry-run.")
    args = parser.parse_args(argv)
    try:
        report = json.loads(Path(args.report).read_text(encoding="utf-8"))
        prepared = prepare_report(report)
        print(json.dumps({
            "validated_symbols": [item.symbol for item in prepared],
            "account_currency": "USD",
            "source": SOURCE,
            "write_mode": "apply" if args.apply else "dry-run",
            "commission": "unknown (NULL)",
            "spread_rows": "one current snapshot per symbol; not historical spread coverage",
            "specs_verified": False,
            "costs_verified": False,
        }, indent=2))
        database_url = os.environ.get("DATABASE_URL")
        if not database_url:
            raise ImportValidationError("DATABASE_URL is required to inspect/import PostgreSQL")
        engine = create_engine(database_url, pool_pre_ping=True)
        try:
            result = import_report(engine, report, apply=args.apply)
        finally:
            engine.dispose()
        print(json.dumps(result, indent=2, default=str))
        return 0
    except (OSError, json.JSONDecodeError, ImportValidationError, ValueError) as exc:
        print(f"Import refused: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:
        print(f"Database import failed; transaction rolled back: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
