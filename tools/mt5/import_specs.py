"""Import a read-only MT5 symbol export into versioned market-data tables.

This tool never connects to MT5 and never submits orders. It writes only the
instrument registry, broker specification and broker cost observation tables.
It intentionally does not import the live tick snapshot into historical spreads.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any
from uuid import uuid4

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Connection


def _timestamp(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("MT5 generated_at must include a timezone")
    return parsed.astimezone(UTC)


def _decimal(value: Any, *, field: str, positive: bool = False) -> Decimal:
    try:
        result = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValueError(f"MT5 field {field} is not numeric") from exc
    if not result.is_finite() or (positive and result <= 0):
        qualifier = "finite and positive" if positive else "finite"
        raise ValueError(f"MT5 field {field} must be {qualifier}")
    return result


def _optional_decimal(value: Any, *, field: str) -> Decimal | None:
    if value is None:
        return None
    return _decimal(value, field=field)


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def _ensure_schema(conn: Connection) -> None:
    required = (
        "market_data.instruments",
        "market_data.instrument_specs",
        "market_data.instrument_costs",
    )
    for table in required:
        found = conn.execute(text("SELECT to_regclass(:name)"), {"name": table}).scalar()
        if found is None:
            raise RuntimeError(
                f"required table {table} is missing; back up the database and apply Alembic migration 0020 first"
            )


def _instrument_id(
    conn: Connection, *, venue: str, broker_symbol: str, mapping: dict[str, Any], spec: dict[str, Any]
) -> str:
    canonical = str(mapping["symbol"]).strip().upper()
    asset_class = str(mapping["asset_class"]).strip().lower()
    base_ccy = mapping.get("base_ccy")
    quote_ccy = mapping.get("quote_ccy")
    if base_ccy is not None:
        base_ccy = str(base_ccy).strip().upper()
    if quote_ccy is not None:
        quote_ccy = str(quote_ccy).strip().upper()
    if not canonical or not asset_class or not quote_ccy:
        raise ValueError(f"invalid explicit instrument mapping for {broker_symbol}")
    tradable = mapping.get("tradable", False)
    if not isinstance(tradable, bool):
        raise ValueError(f"tradable must be a boolean in the mapping for {broker_symbol}")
    if asset_class == "forex" and (not base_ccy or len(base_ccy) != 3):
        raise ValueError(f"Forex mapping for {broker_symbol} requires a three-letter base_ccy")
    contract_size = _decimal(
        spec.get("trade_contract_size"), field=f"{broker_symbol}.trade_contract_size", positive=True
    )
    tick_size = _decimal(spec.get("trade_tick_size"), field=f"{broker_symbol}.trade_tick_size", positive=True)
    volume_step = _decimal(spec.get("volume_step"), field=f"{broker_symbol}.volume_step", positive=True)
    volume_min = _decimal(spec.get("volume_min"), field=f"{broker_symbol}.volume_min", positive=True)
    volume_max = _decimal(spec.get("volume_max"), field=f"{broker_symbol}.volume_max", positive=True)
    if volume_max < volume_min:
        raise ValueError(f"invalid volume range for {broker_symbol}")
    instrument_id = str(uuid4())
    conn.execute(
        text(
            """
            INSERT INTO market_data.instruments (
              instrument_id, symbol, asset_class, venue, base_ccy, quote_ccy,
              contract_size, tick_size, lot_step, min_notional, tradable, venue_symbol
            ) VALUES (
              :id, :symbol, :asset_class, :venue, :base_ccy, :quote_ccy,
              :contract_size, :tick_size, :lot_step, :min_notional, :tradable, :venue_symbol
            )
            ON CONFLICT (symbol, venue) DO NOTHING
            """
        ),
        {
            "id": instrument_id,
            "symbol": canonical,
            "asset_class": asset_class,
            "venue": venue,
            "base_ccy": base_ccy,
            "quote_ccy": quote_ccy,
            "contract_size": contract_size,
            "tick_size": tick_size,
            "lot_step": volume_step,
            "min_notional": _decimal(mapping.get("min_notional", "0"), field="min_notional"),
            "tradable": tradable,
            "venue_symbol": str(spec.get("name") or broker_symbol),
        },
    )
    row = (
        conn.execute(
            text(
                """
                SELECT instrument_id, asset_class, base_ccy, quote_ccy
                FROM market_data.instruments
                WHERE symbol = :symbol AND venue = :venue
                """
            ),
            {"symbol": canonical, "venue": venue},
        )
        .mappings()
        .one()
    )
    if (
        str(row["asset_class"]).lower() != asset_class
        or (str(row["base_ccy"]).upper() if row["base_ccy"] is not None else None) != base_ccy
        or (str(row["quote_ccy"]).upper() if row["quote_ccy"] is not None else None) != quote_ccy
        or (not tradable and bool(row["tradable"]))
        or str(row["venue_symbol"]) != str(spec.get("name") or broker_symbol)
        or Decimal(str(row["contract_size"])) != contract_size
        or Decimal(str(row["tick_size"])) != tick_size
        or Decimal(str(row["lot_step"])) != volume_step
    ):
        raise RuntimeError(
            f"existing {venue}/{canonical} instrument metadata conflicts with the explicit mapping; "
            "no existing instrument row was overwritten"
        )
    return str(row["instrument_id"])


def import_report(
    conn: Connection,
    *,
    report: dict[str, Any],
    mapping: dict[str, Any],
) -> int:
    if report.get("read_only") is not True:
        raise ValueError("input report is not marked read_only")
    if not isinstance(report.get("symbols"), dict) or not report["symbols"]:
        raise ValueError("MT5 report has no resolved symbols")
    if report.get("unresolved_symbols"):
        raise ValueError("MT5 report contains unresolved symbols; resolve them before importing")
    venue = str(mapping.get("venue", "")).strip().lower()
    instrument_map = mapping.get("instruments")
    if not venue or not isinstance(instrument_map, dict):
        raise ValueError("mapping file requires venue and instruments object")
    missing = sorted(set(report["symbols"]) - set(instrument_map))
    if missing:
        raise ValueError(f"mapping file is missing MT5 symbols: {missing}")
    observed_at = _timestamp(str(report["generated_at"]))
    received_at = datetime.now(UTC)
    account = report.get("account") or {}
    terminal = report.get("terminal") or {}
    trading_permitted = (
        bool(account.get("trade_allowed"))
        and bool(account.get("trade_expert"))
        and bool(terminal.get("trade_allowed"))
    )
    if not trading_permitted and any(
        bool(instrument.get("tradable")) for instrument in instrument_map.values()
    ):
        raise ValueError(
            "mapping cannot mark instruments tradable while MT5 account/terminal trading permissions are disabled"
        )
    _ensure_schema(conn)

    imported = 0
    for broker_symbol, raw_spec in report["symbols"].items():
        if not isinstance(raw_spec, dict):
            raise ValueError(f"invalid symbol specification for {broker_symbol}")
        symbol_mapping = instrument_map[broker_symbol]
        if not isinstance(symbol_mapping, dict):
            raise ValueError(f"invalid explicit mapping for {broker_symbol}")
        instrument_id = _instrument_id(
            conn, venue=venue, broker_symbol=broker_symbol, mapping=symbol_mapping, spec=raw_spec
        )
        latest_spec = conn.execute(
            text(
                """
                SELECT max(effective_from)
                FROM market_data.instrument_specs
                WHERE instrument_id = :instrument_id AND source = :source
                """
            ),
            {"instrument_id": instrument_id, "source": venue},
        ).scalar()
        latest_cost = conn.execute(
            text(
                """
                SELECT max(effective_from)
                FROM market_data.instrument_costs
                WHERE instrument_id = :instrument_id AND source = :source
                """
            ),
            {"instrument_id": instrument_id, "source": venue},
        ).scalar()
        if latest_spec is not None and latest_spec > observed_at:
            raise ValueError(f"refusing out-of-order broker specification snapshot for {broker_symbol}")
        if latest_cost is not None and latest_cost > observed_at:
            raise ValueError(f"refusing out-of-order broker cost snapshot for {broker_symbol}")
        conn.execute(
            text(
                """
                UPDATE market_data.instrument_specs
                SET effective_to = :effective_from
                WHERE instrument_id = :instrument_id AND source = :source
                  AND effective_to IS NULL AND effective_from < :effective_from
                """
            ),
            {
                "instrument_id": instrument_id,
                "source": venue,
                "effective_from": observed_at,
            },
        )
        conn.execute(
            text(
                """
                UPDATE market_data.instrument_costs
                SET effective_to = :effective_from
                WHERE instrument_id = :instrument_id AND source = :source
                  AND effective_to IS NULL AND effective_from < :effective_from
                """
            ),
            {
                "instrument_id": instrument_id,
                "source": venue,
                "effective_from": observed_at,
            },
        )
        spec_values = {
            "instrument_id": instrument_id,
            "source": venue,
            "effective_from": observed_at,
            "observed_at": observed_at,
            "received_at": received_at,
            "digits": raw_spec.get("digits"),
            "point": _optional_decimal(raw_spec.get("point"), field=f"{broker_symbol}.point"),
            "tick_size": _decimal(
                raw_spec.get("trade_tick_size"), field=f"{broker_symbol}.trade_tick_size", positive=True
            ),
            "tick_value_profit": _optional_decimal(
                raw_spec.get("trade_tick_value_profit", raw_spec.get("trade_tick_value")),
                field=f"{broker_symbol}.trade_tick_value_profit",
            ),
            "tick_value_loss": _optional_decimal(
                raw_spec.get("trade_tick_value_loss", raw_spec.get("trade_tick_value")),
                field=f"{broker_symbol}.trade_tick_value_loss",
            ),
            "volume_min": _decimal(
                raw_spec.get("volume_min"), field=f"{broker_symbol}.volume_min", positive=True
            ),
            "volume_max": _decimal(
                raw_spec.get("volume_max"), field=f"{broker_symbol}.volume_max", positive=True
            ),
            "volume_step": _decimal(
                raw_spec.get("volume_step"), field=f"{broker_symbol}.volume_step", positive=True
            ),
            "stops_level": raw_spec.get("trade_stops_level"),
            "freeze_level": raw_spec.get("trade_freeze_level"),
            "trade_calc_mode": (
                str(raw_spec.get("trade_calc_mode_name") or raw_spec.get("trade_calc_mode"))
                if raw_spec.get("trade_calc_mode_name") is not None
                or raw_spec.get("trade_calc_mode") is not None
                else None
            ),
            "base_currency": raw_spec.get("currency_base"),
            "profit_currency": raw_spec.get("currency_profit"),
            "margin_currency": raw_spec.get("currency_margin"),
            "contract_size": _decimal(
                raw_spec.get("trade_contract_size"),
                field=f"{broker_symbol}.trade_contract_size",
                positive=True,
            ),
            "verified": False,
            "raw_spec": _json(raw_spec),
        }
        conn.execute(
            text(
                """
                INSERT INTO market_data.instrument_specs (
                  instrument_id, source, effective_from, observed_at, received_at, digits, point,
                  tick_size, tick_value_profit, tick_value_loss, volume_min, volume_max, volume_step,
                  stops_level, freeze_level, trade_calc_mode, base_currency, profit_currency,
                  margin_currency, contract_size, verified, raw_spec
                ) VALUES (
                  :instrument_id, :source, :effective_from, :observed_at, :received_at, :digits, :point,
                  :tick_size, :tick_value_profit, :tick_value_loss, :volume_min, :volume_max, :volume_step,
                  :stops_level, :freeze_level, :trade_calc_mode, :base_currency, :profit_currency,
                  :margin_currency, :contract_size, :verified, CAST(:raw_spec AS jsonb)
                )
                ON CONFLICT (instrument_id, source, effective_from) DO UPDATE SET
                  effective_to = NULL, observed_at = EXCLUDED.observed_at,
                  received_at = EXCLUDED.received_at, digits = EXCLUDED.digits, point = EXCLUDED.point,
                  tick_size = EXCLUDED.tick_size, tick_value_profit = EXCLUDED.tick_value_profit,
                  tick_value_loss = EXCLUDED.tick_value_loss, volume_min = EXCLUDED.volume_min,
                  volume_max = EXCLUDED.volume_max, volume_step = EXCLUDED.volume_step,
                  stops_level = EXCLUDED.stops_level, freeze_level = EXCLUDED.freeze_level,
                  trade_calc_mode = EXCLUDED.trade_calc_mode, base_currency = EXCLUDED.base_currency,
                  profit_currency = EXCLUDED.profit_currency, margin_currency = EXCLUDED.margin_currency,
                  contract_size = EXCLUDED.contract_size, verified = FALSE, raw_spec = EXCLUDED.raw_spec
                """
            ),
            spec_values,
        )
        cost_values = {
            "instrument_id": instrument_id,
            "source": venue,
            "effective_from": observed_at,
            "observed_at": observed_at,
            "received_at": received_at,
            "commission_value": None,
            "commission_currency": None,
            "commission_basis": None,
            "commission_side": None,
            "swap_long": _optional_decimal(raw_spec.get("swap_long"), field=f"{broker_symbol}.swap_long"),
            "swap_short": _optional_decimal(raw_spec.get("swap_short"), field=f"{broker_symbol}.swap_short"),
            "swap_mode": (
                str(raw_spec.get("swap_mode_name") or raw_spec.get("swap_mode"))
                if raw_spec.get("swap_mode_name") is not None or raw_spec.get("swap_mode") is not None
                else None
            ),
            "triple_swap_day": raw_spec.get("swap_rollover3days"),
            "verified": False,
            "raw_costs": _json(
                {
                    "commission": raw_spec.get("commission"),
                    "swap_long": raw_spec.get("swap_long"),
                    "swap_short": raw_spec.get("swap_short"),
                    "swap_mode": raw_spec.get("swap_mode_name") or raw_spec.get("swap_mode"),
                    "swap_rollover3days": raw_spec.get("swap_rollover3days"),
                    "note": "Broker-reported snapshot; commission and financing not independently verified.",
                }
            ),
        }
        conn.execute(
            text(
                """
                INSERT INTO market_data.instrument_costs (
                  instrument_id, source, effective_from, observed_at, received_at,
                  commission_value, commission_currency, commission_basis, commission_side,
                  swap_long, swap_short, swap_mode, triple_swap_day, verified, raw_costs
                ) VALUES (
                  :instrument_id, :source, :effective_from, :observed_at, :received_at,
                  :commission_value, :commission_currency, :commission_basis, :commission_side,
                  :swap_long, :swap_short, :swap_mode, :triple_swap_day, :verified, CAST(:raw_costs AS jsonb)
                )
                ON CONFLICT (instrument_id, source, effective_from) DO UPDATE SET
                  effective_to = NULL, observed_at = EXCLUDED.observed_at,
                  received_at = EXCLUDED.received_at, commission_value = EXCLUDED.commission_value,
                  commission_currency = EXCLUDED.commission_currency, commission_basis = EXCLUDED.commission_basis,
                  commission_side = EXCLUDED.commission_side, swap_long = EXCLUDED.swap_long,
                  swap_short = EXCLUDED.swap_short, swap_mode = EXCLUDED.swap_mode,
                  triple_swap_day = EXCLUDED.triple_swap_day, verified = FALSE, raw_costs = EXCLUDED.raw_costs
                """
            ),
            cost_values,
        )
        # The current tick snapshot is deliberately not inserted into market_data.spreads.
        # It is not historical spread data and must not contaminate backtests.
        imported += 1
    return imported


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Import a read-only MT5 export into broker specification tables."
    )
    parser.add_argument("--input", default="reports/mt5/forexer-mt5-specs.json")
    parser.add_argument("--mapping", default="tools/mt5/forexer-instrument-map.json")
    parser.add_argument("--database-url", default=None)
    args = parser.parse_args(argv)
    database_url = args.database_url or os.environ.get("DATABASE_URL")
    if not database_url:
        parser.error("DATABASE_URL or --database-url is required")
    try:
        report = json.loads(Path(args.input).read_text(encoding="utf-8"))
        mapping = json.loads(Path(args.mapping).read_text(encoding="utf-8"))
        if not isinstance(report, dict) or not isinstance(mapping, dict):
            raise ValueError("input report and mapping must be JSON objects")
        engine = create_engine(database_url, pool_pre_ping=True)
        try:
            with engine.begin() as conn:
                count = import_report(conn, report=report, mapping=mapping)
        finally:
            engine.dispose()
    except Exception as exc:
        print(f"[FAIL] MT5 specification import: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    print(f"Imported {count} broker instrument specification(s) for venue {mapping['venue']}.")
    print("Commission remains unknown; costs are marked unverified.")
    print("Live bid/ask snapshots were not inserted into historical spreads.")
    print("No MT5 connection or orders were used.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
