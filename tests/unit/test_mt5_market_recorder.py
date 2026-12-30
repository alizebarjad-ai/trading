from __future__ import annotations

from datetime import UTC, datetime

import pytest

from tools.mt5.record_market_data import RecorderError, normalize_tick, validate_terminal


def test_normalize_tick_calculates_bid_ask_spread_and_timestamps() -> None:
    received = datetime(2026, 12, 29, 12, 0, tzinfo=UTC)
    tick = {"time_msc": 1_798_560_000_123, "bid": 1.1, "ask": 1.1002}

    result = normalize_tick(tick, received_at=received)

    assert result is not None
    assert result["bid"].as_tuple().exponent == -1
    assert result["ask"].as_tuple().exponent == -4
    assert result["spread_bps"] > 0
    assert result["received_at"] == received
    assert result["ts"].tzinfo == UTC


@pytest.mark.parametrize(
    "tick",
    [
        {"time_msc": 0, "bid": 1.1, "ask": 1.2},
        {"time_msc": 1, "bid": 0, "ask": 1.2},
        {"time_msc": 1, "bid": 1.2, "ask": 1.1},
        {"time_msc": 1, "bid": float("nan"), "ask": 1.2},
    ],
)
def test_normalize_tick_discards_invalid_market_quotes(tick: dict[str, object]) -> None:
    assert normalize_tick(tick, received_at=datetime.now(UTC)) is None


def test_normalize_tick_rejects_missing_fields() -> None:
    with pytest.raises(RecorderError, match="missing valid"):
        normalize_tick({"time_msc": 1, "bid": 1.1}, received_at=datetime.now(UTC))


class _Snapshot:
    def __init__(self, values: dict[str, object]) -> None:
        self.values = values

    def _asdict(self) -> dict[str, object]:
        return self.values


class _MT5:
    def __init__(self, terminal: dict[str, object], account: dict[str, object]) -> None:
        self.terminal = _Snapshot(terminal)
        self.account = _Snapshot(account)

    def terminal_info(self) -> _Snapshot:
        return self.terminal

    def account_info(self) -> _Snapshot:
        return self.account

    @staticmethod
    def last_error() -> tuple[int, str]:
        return (0, "ok")


def test_validate_terminal_requires_expected_read_only_forexer_session() -> None:
    mt5 = _MT5(
        {"connected": True, "company": "Forexer Limited", "trade_allowed": False},
        {
            "company": "Forexer Limited",
            "server": "FOREXer-Server",
            "currency": "USD",
            "trade_expert": False,
        },
    )

    validate_terminal(mt5)


def test_validate_terminal_fails_closed_when_algo_trading_is_enabled() -> None:
    mt5 = _MT5(
        {"connected": True, "company": "Forexer Limited", "trade_allowed": True},
        {
            "company": "Forexer Limited",
            "server": "FOREXer-Server",
            "currency": "USD",
            "trade_expert": False,
        },
    )

    with pytest.raises(RecorderError, match="algo trading is disabled"):
        validate_terminal(mt5)
