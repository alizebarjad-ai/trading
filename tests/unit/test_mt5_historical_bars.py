from __future__ import annotations

from datetime import UTC, datetime

import pytest

from tools.mt5.market_history import (
    HistoryExportError,
    normalize_rates,
    validate_terminal,
)


def _rate(
    timestamp: int,
    *,
    open_price: float = 1.1,
    high: float = 1.101,
    low: float = 1.099,
    close: float = 1.1005,
    volume: int = 25,
) -> dict[str, int | float]:
    return {
        "time": timestamp,
        "open": open_price,
        "high": high,
        "low": low,
        "close": close,
        "tick_volume": volume,
    }


def test_normalize_rates_converts_mt5_open_time_to_canonical_close_time() -> None:
    start = datetime(2026, 12, 1, tzinfo=UTC)
    opened = int(start.timestamp())
    received = datetime(2026, 12, 1, 0, 3, tzinfo=UTC)

    bars = normalize_rates(
        [_rate(opened)],
        timeframe_seconds=60,
        start=start,
        end=datetime(2026, 12, 1, 0, 5, tzinfo=UTC),
        received_at=received,
    )

    assert len(bars) == 1
    assert bars[0].ts == datetime(2026, 12, 1, 0, 1, tzinfo=UTC)
    assert str(bars[0].volume) == "25"


def test_normalize_rates_excludes_forming_candles() -> None:
    start = datetime(2026, 12, 1, tzinfo=UTC)
    received = datetime(2026, 12, 1, 0, 2, 30, tzinfo=UTC)

    bars = normalize_rates(
        [_rate(int(start.timestamp())), _rate(int(datetime(2026, 12, 1, 0, 2, tzinfo=UTC).timestamp()))],
        timeframe_seconds=60,
        start=start,
        end=datetime(2026, 12, 1, 0, 5, tzinfo=UTC),
        received_at=received,
    )

    assert [bar.ts for bar in bars] == [datetime(2026, 12, 1, 0, 1, tzinfo=UTC)]


def test_normalize_rates_deduplicates_and_rejects_invalid_ohlc() -> None:
    start = datetime(2026, 12, 1, tzinfo=UTC)
    epoch = int(start.timestamp())
    rates = [
        _rate(epoch),
        _rate(epoch),
        _rate(epoch + 60, high=1.0, low=1.2),
    ]

    bars = normalize_rates(
        rates,
        timeframe_seconds=60,
        start=start,
        end=datetime(2026, 12, 1, 0, 5, tzinfo=UTC),
        received_at=datetime(2026, 12, 1, 0, 5, tzinfo=UTC),
    )

    assert len(bars) == 1
    assert bars[0].ts == datetime(2026, 12, 1, 0, 1, tzinfo=UTC)


def test_normalize_rates_fails_closed_for_missing_rates_response() -> None:
    with pytest.raises(HistoryExportError, match="no rates object"):
        normalize_rates(
            None,
            timeframe_seconds=60,
            start=datetime(2026, 12, 1, tzinfo=UTC),
            end=datetime(2026, 12, 2, tzinfo=UTC),
            received_at=datetime(2026, 12, 2, tzinfo=UTC),
        )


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


def test_validate_terminal_accepts_expected_read_only_forexer_session() -> None:
    validate_terminal(
        _MT5(
            {"connected": True, "company": "Forexer Limited", "trade_allowed": False},
            {
                "company": "Forexer Limited",
                "server": "FOREXer-Server",
                "currency": "USD",
                "trade_expert": False,
            },
        )
    )


def test_validate_terminal_rejects_enabled_algo_trading() -> None:
    with pytest.raises(HistoryExportError, match="algo trading is disabled"):
        validate_terminal(
            _MT5(
                {"connected": True, "company": "Forexer Limited", "trade_allowed": True},
                {
                    "company": "Forexer Limited",
                    "server": "FOREXer-Server",
                    "currency": "USD",
                    "trade_expert": False,
                },
            )
        )
