from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import pytest

from aat_data.canonical import Bar
from aat_data.gateway import Instrument
from aat_strategy_lab import data as dataset_module


def _instrument(venue: str, instrument_id: str) -> Instrument:
    return Instrument(
        instrument_id=instrument_id,
        symbol="EUR-USD",
        asset_class="forex",
        venue=venue,
        venue_symbol="EURUSD",
        tick_size=Decimal("0.00001"),
        lot_step=Decimal("0.01"),
        contract_size=Decimal("100000"),
        min_notional=Decimal("0"),
        base_ccy="EUR",
        quote_ccy="USD",
    )


class _Gateway:
    def __init__(self, instruments: list[Instrument]) -> None:
        self.instruments = instruments
        self.requested_instrument_ids: list[str] = []

    def list_instruments(self) -> list[Instrument]:
        return self.instruments

    def get_bars(self, *, instrument_id: str, **kwargs: Any) -> list[Bar]:
        self.requested_instrument_ids.append(instrument_id)
        return [
            Bar(
                ts=datetime(2026, 12, 1, 1, 0, tzinfo=UTC),
                open=Decimal("1.1"),
                high=Decimal("1.11"),
                low=Decimal("1.09"),
                close=Decimal("1.105"),
                volume=Decimal("100"),
            )
        ]


def test_load_dataset_uses_exact_venue_when_symbol_exists_at_multiple_venues(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gateway = _Gateway(
        [
            _instrument("yahoo", "yahoo-eur-usd"),
            _instrument("forexer", "forexer-eur-usd"),
        ]
    )
    monkeypatch.setattr(dataset_module, "DataGateway", lambda _engine: gateway)

    dataset_module.load_dataset(
        None,  # type: ignore[arg-type]
        symbols=["EUR-USD"],
        timeframe="1h",
        as_of=datetime(2026, 12, 1, 2, 0, tzinfo=UTC),
        venue_by_symbol={"EUR-USD": "forexer"},
    )

    assert gateway.requested_instrument_ids == ["forexer-eur-usd"]


def test_load_dataset_fails_closed_for_ambiguous_symbol_without_venue(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gateway = _Gateway(
        [
            _instrument("yahoo", "yahoo-eur-usd"),
            _instrument("forexer", "forexer-eur-usd"),
        ]
    )
    monkeypatch.setattr(dataset_module, "DataGateway", lambda _engine: gateway)

    with pytest.raises(ValueError, match="ambiguous across venues"):
        dataset_module.load_dataset(
            None,  # type: ignore[arg-type]
            symbols=["EUR-USD"],
            timeframe="1h",
            as_of=datetime(2026, 12, 1, 2, 0, tzinfo=UTC),
        )

    assert gateway.requested_instrument_ids == []


def test_load_dataset_rejects_missing_explicit_venue(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gateway = _Gateway([_instrument("yahoo", "yahoo-eur-usd")])
    monkeypatch.setattr(dataset_module, "DataGateway", lambda _engine: gateway)

    with pytest.raises(ValueError, match="found 0"):
        dataset_module.load_dataset(
            None,  # type: ignore[arg-type]
            symbols=["EUR-USD"],
            timeframe="1h",
            as_of=datetime(2026, 12, 1, 2, 0, tzinfo=UTC),
            venue_by_symbol={"EUR-USD": "forexer"},
        )
