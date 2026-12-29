from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import pytest

from tools.mt5.import_specs import ImportValidationError, prepare_report


def make_report() -> dict[str, Any]:
    generated = datetime(2026, 12, 29, 11, 0, tzinfo=UTC)
    common = {
        "path": "Forex",
        "description": "test",
        "digits": 5,
        "point": 0.00001,
        "trade_contract_size": 100000.0,
        "volume_min": 0.01,
        "volume_max": 50.0,
        "volume_step": 0.01,
        "trade_tick_size": 0.00001,
        "trade_tick_value_profit": 1.0,
        "trade_tick_value_loss": 1.0,
        "trade_calc_mode_name": "SYMBOL_CALC_MODE_FOREX",
        "trade_mode_name": "SYMBOL_TRADE_MODE_FULL",
        "trade_stops_level": 5,
        "trade_freeze_level": 1,
        "currency_margin": "EUR",
        "swap_mode_name": "SYMBOL_SWAP_MODE_DISABLED",
        "swap_long": 0.0,
        "swap_short": 0.0,
        "swap_rollover3days": 3,
        "commission": {"value": None, "status": "not_exposed"},
        "tick_snapshot": {
            "time_msc": 1798541636000,
            "bid": 1.1,
            "ask": 1.1002,
        },
    }
    symbols: dict[str, Any] = {}
    for name, profit, margin, bid, ask in (
        ("EURUSD", "USD", "EUR", 1.1, 1.1002),
        ("GBPUSD", "USD", "GBP", 1.2, 1.2003),
        ("USDJPY", "JPY", "USD", 150.0, 150.02),
        ("XAUUSD", "USD", "USD", 3592.0, 3592.5),
    ):
        item = dict(common)
        item["currency_profit"] = profit
        item["currency_margin"] = margin
        item["tick_snapshot"] = {
            "time_msc": 1798541636000,
            "bid": bid,
            "ask": ask,
        }
        if name == "XAUUSD":
            item.update({
                "digits": 2,
                "point": 0.01,
                "trade_contract_size": 100.0,
                "trade_tick_size": 0.01,
                "trade_calc_mode_name": "SYMBOL_CALC_MODE_CFDLEVERAGE",
            })
        else:
            item["currency_base"] = {"EURUSD": "EUR", "GBPUSD": "GBP", "USDJPY": "USD"}[name]
        item["name"] = name
        symbols[name] = item
    return {
        "schema_version": 1,
        "generated_at": generated.isoformat(),
        "read_only": True,
        "terminal": {"connected": True, "trade_allowed": False},
        "account": {
            "currency": "USD",
            "company": "Forexer Limited",
            "server": "FOREXer-Server",
            "trade_mode_name": "ACCOUNT_TRADE_MODE_REAL",
            "trade_allowed": True,
            "trade_expert": False,
        },
        "symbols": symbols,
        "unresolved_symbols": [],
    }


def test_prepare_report_normalizes_four_forexer_instruments() -> None:
    prepared = prepare_report(make_report())
    assert [item.symbol for item in prepared] == ["EUR-USD", "GBP-USD", "USD-JPY", "XAU-USD"]
    assert prepared[0].tick_size == Decimal("0.00001")
    assert prepared[2].quote_ccy == "JPY"
    assert prepared[3].asset_class == "gold"
    assert prepared[3].base_ccy == "XAU"
    assert all(item.min_volume == Decimal("0.01") for item in prepared)
    assert all(item.observed_at == datetime(2026, 12, 29, 11, 0, tzinfo=UTC) for item in prepared)
    assert all(item.spread_bps > 0 for item in prepared)


def test_prepare_report_rejects_unresolved_or_ambiguous_symbols() -> None:
    report = make_report()
    report["unresolved_symbols"] = [{"requested": "XAUUSD", "reason": "ambiguous"}]
    with pytest.raises(ImportValidationError, match="resolve"):
        prepare_report(report)


def test_prepare_report_rejects_wrong_account_currency() -> None:
    report = make_report()
    report["account"]["currency"] = "EUR"
    with pytest.raises(ImportValidationError, match="currency"):
        prepare_report(report)


def test_prepare_report_rejects_ask_below_bid() -> None:
    report = make_report()
    report["symbols"]["EURUSD"]["tick_snapshot"]["ask"] = 1.0
    with pytest.raises(ImportValidationError, match="ask is below bid"):
        prepare_report(report)


def test_prepare_report_rejects_non_disabled_swap_mode() -> None:
    report = make_report()
    report["symbols"]["GBPUSD"]["swap_mode_name"] = "SYMBOL_SWAP_MODE_POINTS"
    with pytest.raises(ImportValidationError, match="swap mode"):
        prepare_report(report)


def test_prepare_report_rejects_trade_permission_state_change() -> None:
    report = make_report()
    report["terminal"]["trade_allowed"] = True
    with pytest.raises(ImportValidationError, match="trading permissions"):
        prepare_report(report)
