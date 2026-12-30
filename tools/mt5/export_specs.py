"""Read-only MetaTrader 5 broker/account specification exporter.

Attaches to an already logged-in terminal. Never logs in, places/modifies/
cancels orders, or exports account balance/equity/passwords.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

DEFAULT_SYMBOLS = ("EURUSD", "GBPUSD", "USDJPY", "XAUUSD")


def _plain(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, bool)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, (tuple, list)):
        return [_plain(item) for item in value]
    if isinstance(value, dict):
        return {str(key): _plain(item) for key, item in value.items()}
    if hasattr(value, "_asdict"):
        return {str(key): _plain(item) for key, item in value._asdict().items()}
    return str(value)


def _normalized_symbol(value: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", value.upper())


def resolve_symbol(requested: str, available: list[str]) -> tuple[str | None, list[str]]:
    exact = [name for name in available if name.casefold() == requested.casefold()]
    if len(exact) == 1:
        return exact[0], exact
    target = _normalized_symbol(requested)
    candidates = [
        name
        for name in available
        if _normalized_symbol(name) == target or _normalized_symbol(name).startswith(target)
    ]
    if len(candidates) == 1:
        return candidates[0], candidates
    return None, candidates


def mask_login(login: Any) -> str | None:
    if login is None:
        return None
    raw = str(login)
    return ("*" * max(3, len(raw) - 3)) + raw[-3:]


def _enum_name(mt5: Any, value: Any, prefix: str) -> str | None:
    if value is None:
        return None
    for name in dir(mt5):
        if name.startswith(prefix) and getattr(mt5, name, object()) == value:
            return name
    return None


def _account_snapshot(mt5: Any) -> dict[str, Any]:
    account = mt5.account_info()
    if account is None:
        raise RuntimeError(f"MT5 account_info() failed: {mt5.last_error()}")
    raw = account._asdict()
    return _plain(
        {
            "login_masked": mask_login(raw.get("login")),
            "server": raw.get("server"),
            "company": raw.get("company"),
            "currency": raw.get("currency"),
            "leverage": raw.get("leverage"),
            "trade_mode": raw.get("trade_mode"),
            "trade_mode_name": _enum_name(mt5, raw.get("trade_mode"), "ACCOUNT_TRADE_MODE_"),
            "margin_mode": raw.get("margin_mode"),
            "margin_mode_name": _enum_name(mt5, raw.get("margin_mode"), "ACCOUNT_MARGIN_MODE_"),
            "trade_allowed": raw.get("trade_allowed"),
            "trade_expert": raw.get("trade_expert"),
            "limit_orders": raw.get("limit_orders"),
        }
    )


def _terminal_snapshot(mt5: Any) -> dict[str, Any]:
    info = mt5.terminal_info()
    if info is None:
        raise RuntimeError(f"MT5 terminal_info() failed: {mt5.last_error()}")
    raw = info._asdict()
    return _plain(
        {
            "name": raw.get("name"),
            "company": raw.get("company"),
            "build": raw.get("build"),
            "connected": raw.get("connected"),
            "trade_allowed": raw.get("trade_allowed"),
            "dlls_allowed": raw.get("dlls_allowed"),
            "version": mt5.version(),
        }
    )


def _symbol_snapshot(mt5: Any, broker_name: str) -> dict[str, Any]:
    initial_info = mt5.symbol_info(broker_name)
    if initial_info is None:
        raise RuntimeError(f"symbol_info({broker_name!r}) failed: {mt5.last_error()}")
    was_selected = bool(initial_info._asdict().get("select"))
    if not was_selected and not mt5.symbol_select(broker_name, True):
        raise RuntimeError(f"symbol_select({broker_name!r}, True) failed: {mt5.last_error()}")

    try:
        info = mt5.symbol_info(broker_name)
        if info is None:
            raise RuntimeError(f"symbol_info({broker_name!r}) failed: {mt5.last_error()}")
        raw = info._asdict()
        tick = mt5.symbol_info_tick(broker_name)
        if tick is None:
            raise RuntimeError(f"symbol_info_tick({broker_name!r}) failed: {mt5.last_error()}")
        tick_raw = tick._asdict()
    finally:
        if not was_selected and not mt5.symbol_select(broker_name, False):
            raise RuntimeError(
                f"failed to restore Market Watch selection for {broker_name!r}: {mt5.last_error()}"
            )

    # Read the final state after restoring Market Watch, so the report describes
    # the user's original terminal configuration rather than our temporary lookup.
    final_info = mt5.symbol_info(broker_name)
    if final_info is not None:
        raw = final_info._asdict()
    point, bid, ask = raw.get("point"), tick_raw.get("bid"), tick_raw.get("ask")
    spread_points = None
    if point not in (None, 0) and bid is not None and ask is not None:
        spread_points = (float(ask) - float(bid)) / float(point)

    fields = (
        "name",
        "path",
        "description",
        "currency_base",
        "currency_profit",
        "currency_margin",
        "digits",
        "point",
        "trade_contract_size",
        "volume_min",
        "volume_max",
        "volume_step",
        "volume_limit",
        "trade_tick_size",
        "trade_tick_value",
        "trade_tick_value_profit",
        "trade_tick_value_loss",
        "trade_calc_mode",
        "trade_mode",
        "trade_exemode",
        "trade_stops_level",
        "trade_freeze_level",
        "spread",
        "spread_float",
        "swap_long",
        "swap_short",
        "swap_mode",
        "swap_rollover3days",
        "filling_mode",
        "order_mode",
        "expiration_mode",
        "chart_mode",
        "visible",
        "select",
        "custom",
    )
    result = {key: raw.get(key) for key in fields if key in raw}
    result["trade_calc_mode_name"] = _enum_name(mt5, raw.get("trade_calc_mode"), "SYMBOL_CALC_MODE_")
    result["trade_mode_name"] = _enum_name(mt5, raw.get("trade_mode"), "SYMBOL_TRADE_MODE_")
    result["swap_mode_name"] = _enum_name(mt5, raw.get("swap_mode"), "SYMBOL_SWAP_MODE_")
    result["tick_snapshot"] = {
        "time": tick_raw.get("time"),
        "time_msc": tick_raw.get("time_msc"),
        "bid": bid,
        "ask": ask,
        "last": tick_raw.get("last"),
        "volume": tick_raw.get("volume"),
        "flags": tick_raw.get("flags"),
        "spread_points": spread_points,
    }
    result["commission"] = {
        "value": None,
        "status": "not_exposed_by_symbol_info; verify from broker contract terms or demo deal history",
    }
    result["spread_snapshot_note"] = "Current bid/ask snapshot only; not historical spread data."
    return _plain(result)


def export_specs(mt5: Any, requested_symbols: tuple[str, ...]) -> dict[str, Any]:
    symbols = mt5.symbols_get()
    if symbols is None:
        raise RuntimeError(f"MT5 symbols_get() failed: {mt5.last_error()}")
    available = [str(item.name) for item in symbols]
    resolved: dict[str, Any] = {}
    unresolved: list[dict[str, Any]] = []
    for requested in requested_symbols:
        broker_name, candidates = resolve_symbol(requested, available)
        if broker_name is None:
            unresolved.append(
                {
                    "requested": requested,
                    "reason": "not_found" if not candidates else "ambiguous_suffix_match",
                    "candidates": candidates,
                }
            )
            continue
        try:
            resolved[requested] = _symbol_snapshot(mt5, broker_name)
        except Exception as exc:
            unresolved.append(
                {
                    "requested": requested,
                    "resolved_name": broker_name,
                    "reason": f"{type(exc).__name__}: {exc}",
                }
            )
    return {
        "schema_version": 1,
        "generated_at": datetime.now(UTC).isoformat(),
        "source": "MetaTrader5 Python package / connected terminal",
        "read_only": True,
        "terminal": _terminal_snapshot(mt5),
        "account": _account_snapshot(mt5),
        "requested_symbols": list(requested_symbols),
        "symbols": resolved,
        "unresolved_symbols": unresolved,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Export read-only MT5 account and symbol specifications.")
    parser.add_argument("--symbols", default=",".join(DEFAULT_SYMBOLS))
    parser.add_argument("--output", default="forexer-mt5-specs.json")
    parser.add_argument("--terminal-path", default=None)
    args = parser.parse_args(argv)
    requested = tuple(dict.fromkeys(item.strip() for item in args.symbols.split(",") if item.strip()))
    if not requested:
        parser.error("--symbols must contain at least one symbol")
    try:
        import MetaTrader5 as mt5
    except ImportError:
        print("MetaTrader5 package missing. Install with: py -m pip install MetaTrader5", file=sys.stderr)
        return 2

    initialized = mt5.initialize(args.terminal_path) if args.terminal_path else mt5.initialize()
    if not initialized:
        print(f"MT5 initialize failed: {mt5.last_error()}", file=sys.stderr)
        return 3
    try:
        report = export_specs(mt5, requested)
        output = Path(args.output).expanduser().resolve()
        output.parent.mkdir(parents=True, exist_ok=True)
        temporary = output.with_suffix(output.suffix + ".tmp")
        temporary.write_text(
            json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8"
        )
        temporary.replace(output)
        print(f"Report written: {output}")
        print(f"Resolved symbols: {len(report['symbols'])}/{len(requested)}")
        print(f"Unresolved symbols: {len(report['unresolved_symbols'])}")
        print("No orders were submitted or modified.")
        return 0 if not report["unresolved_symbols"] else 4
    except Exception as exc:
        print(f"MT5 export failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 5
    finally:
        mt5.shutdown()


if __name__ == "__main__":
    raise SystemExit(main())
