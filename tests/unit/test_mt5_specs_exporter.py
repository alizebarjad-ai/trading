from __future__ import annotations

import runpy
from collections import namedtuple
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

EXPORTER = runpy.run_path(str(Path("tools/mt5/export_specs.py")))
resolve_symbol = EXPORTER["resolve_symbol"]
mask_login = EXPORTER["mask_login"]
export_specs = EXPORTER["export_specs"]


def test_resolve_symbol_prefers_exact_and_accepts_only_unique_suffix() -> None:
    assert resolve_symbol("EURUSD", ["EURUSD", "EURUSD.a"]) == ("EURUSD", ["EURUSD"])
    assert resolve_symbol("EURUSD", ["EURUSD.a"]) == ("EURUSD.a", ["EURUSD.a"])
    assert resolve_symbol("EURUSD", ["EURUSD.a", "EURUSDm"])[0] is None


def test_mask_login_does_not_expose_full_account_number() -> None:
    assert mask_login(12345678) == "*****678"
    assert mask_login(None) is None


def test_export_specs_masks_account_and_marks_commission_unknown() -> None:
    Account = namedtuple(
        "Account",
        "login server company currency leverage trade_mode margin_mode trade_allowed trade_expert limit_orders",
    )
    Terminal = namedtuple("Terminal", "name company build connected trade_allowed dlls_allowed")
    Symbol = namedtuple(
        "Symbol",
        "name path description currency_base currency_profit currency_margin digits point "
        "trade_contract_size volume_min volume_max volume_step volume_limit trade_tick_size "
        "trade_tick_value trade_tick_value_profit trade_tick_value_loss trade_calc_mode trade_mode "
        "trade_exemode trade_stops_level trade_freeze_level spread spread_float swap_long swap_short "
        "swap_mode swap_rollover3days filling_mode order_mode expiration_mode chart_mode visible select custom",
    )
    Tick = namedtuple("Tick", "time time_msc bid ask last volume flags")
    symbol = Symbol(
        "EURUSD.a",
        "Forex",
        "Euro vs US Dollar",
        "EUR",
        "USD",
        "USD",
        5,
        0.00001,
        100000,
        0.01,
        100,
        0.01,
        0,
        0.00001,
        1.0,
        1.0,
        1.0,
        0,
        4,
        2,
        0,
        0,
        12,
        True,
        -2.0,
        -1.0,
        0,
        3,
        3,
        127,
        15,
        0,
        True,
        False,
        False,
    )
    tick = Tick(1_800_000_000, 1_800_000_000_000, 1.10000, 1.10012, 1.10010, 0, 3)

    selection = {"EURUSD.a": False}

    def select_symbol(name: str, enabled: bool) -> bool:
        selection[name] = enabled
        return True

    fake = SimpleNamespace(
        symbols_get=lambda: [SimpleNamespace(name="EURUSD.a")],
        symbol_select=select_symbol,
        symbol_info=lambda name: symbol._replace(select=selection[name]),
        symbol_info_tick=lambda _name: tick,
        account_info=lambda: Account(
            12345678, "Forexer-Server", "Forexer", "USD", 100, 0, 2, True, True, 200
        ),
        terminal_info=lambda: Terminal("MetaTrader 5", "MetaQuotes", 5000, True, True, False),
        version=lambda: (5, 0, 5000),
        last_error=lambda: (0, "ok"),
        ACCOUNT_TRADE_MODE_DEMO=0,
        ACCOUNT_MARGIN_MODE_RETAIL_HEDGING=2,
        SYMBOL_CALC_MODE_FOREX=0,
        SYMBOL_TRADE_MODE_FULL=4,
        SYMBOL_SWAP_MODE_POINTS=0,
    )

    report: dict[str, Any] = export_specs(fake, ("EURUSD",))
    assert report["account"]["login_masked"] == "*****678"
    assert "balance" not in report["account"]
    assert report["account"]["currency"] == "USD"
    assert report["symbols"]["EURUSD"]["name"] == "EURUSD.a"
    assert selection["EURUSD.a"] is False
    assert report["symbols"]["EURUSD"]["select"] is False
    assert report["symbols"]["EURUSD"]["commission"]["value"] is None
    assert "not_exposed" in report["symbols"]["EURUSD"]["commission"]["status"]
    assert report["symbols"]["EURUSD"]["tick_snapshot"]["spread_points"] == pytest.approx(12.0)
