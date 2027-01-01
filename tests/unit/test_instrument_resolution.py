"""Venue-aware instrument resolution tests; no database or network required."""

from __future__ import annotations

from collections.abc import Mapping
from types import TracebackType
from typing import Any, cast

import pytest

from aat_intel.service import resolve_instrument
from sqlalchemy import Engine


class _Result:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = rows

    def mappings(self) -> _Result:
        return self

    def all(self) -> list[dict[str, Any]]:
        return self._rows


class _Connection:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = rows

    def __enter__(self) -> _Connection:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        del exc_type, exc_value, traceback

    def execute(self, statement: object, params: Mapping[str, str]) -> _Result:
        del statement
        rows = [row for row in self._rows if row["symbol"].upper() == params["symbol"].upper()]
        if "venue" in params:
            rows = [row for row in rows if row["venue"].lower() == params["venue"].lower()]
        return _Result(sorted(rows, key=lambda row: (row["venue"].lower(), row["instrument_id"])))


class _Engine:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = rows

    def connect(self) -> _Connection:
        return _Connection(self._rows)


def _row(instrument_id: str, venue: str) -> dict[str, str]:
    return {
        "instrument_id": instrument_id,
        "symbol": "EUR-USD",
        "venue": venue,
        "asset_class": "forex",
    }


def test_unique_symbol_resolves_without_venue() -> None:
    result = resolve_instrument(cast(Engine, _Engine([_row("instrument-1", "forexer")])), "eur-usd")
    assert result is not None
    assert result.instrument_id == "instrument-1"
    assert result.venue == "forexer"


def test_duplicate_symbol_requires_explicit_venue() -> None:
    engine = _Engine([_row("instrument-1", "forexer"), _row("instrument-2", "yahoo")])
    with pytest.raises(ValueError, match=r"ambiguous instrument.*pass an explicit venue"):
        resolve_instrument(cast(Engine, engine), "EUR-USD")


def test_explicit_venue_selects_exact_canonical_instrument() -> None:
    engine = _Engine([_row("instrument-1", "forexer"), _row("instrument-2", "yahoo")])
    result = resolve_instrument(cast(Engine, engine), "EUR-USD", venue="FOREXER")
    assert result is not None
    assert result.instrument_id == "instrument-1"
    assert result.venue == "forexer"


def test_missing_symbol_returns_none() -> None:
    assert resolve_instrument(cast(Engine, _Engine([])), "EUR-USD") is None
