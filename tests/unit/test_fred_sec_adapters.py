"""Unit tests for the FRED CSV parser and the SEC companyfacts extractor."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime

from aat_fred.alfred import (
    VintageObservation,
    is_available_as_of,
    parse_vintage,
)
from aat_fred.series import Observation, estimated_published_at, parse_csv
from aat_sec.companyfacts import parse_companyfacts, published_after_filed

from tests.fixtures_releases import fred_csv_body, sec_companyfacts_body


def test_fred_parse_csv_reads_observations_and_skips_missing() -> None:
    body = "observation_date,DGS10\n2026-01-02,4.5\n2026-01-03,.\n2026-01-04,4.6\nbad,row\n"
    obs = parse_csv("DGS10", body)
    assert [(o.day.isoformat(), o.value) for o in obs] == [("2026-01-02", 4.5), ("2026-01-04", 4.6)]


def test_fred_observation_publishes_after_its_day() -> None:
    obs = Observation(day=datetime(2026, 1, 2, tzinfo=UTC).date(), value=4.5)
    assert obs.published_at == datetime(2026, 1, 3, 0, 0, tzinfo=UTC)


def test_fred_csv_fixture_parses_all_rows() -> None:
    obs = parse_csv("CPIAUCSL", fred_csv_body("CPIAUCSL"))
    assert len(obs) == 24
    assert all(o.value > 0 for o in obs)


def test_sec_extract_metrics_picks_latest_values_per_metric() -> None:
    data = parse_companyfacts(sec_companyfacts_body("AAPL"))
    assert data["entity_name"] == "AAPL Inc."
    metrics = data["metrics"]
    assert {
        "revenue",
        "net_income",
        "eps_diluted",
        "equity",
        "liabilities",
        "operating_cash_flow",
        "shares_outstanding",
    } <= set(metrics)
    assert len(metrics["revenue"]) == 8
    assert metrics["revenue"][-1]["val"] == 111e9
    assert metrics["equity"][-1]["val"] == 75e9
    assert metrics["eps_diluted"][-1]["unit"] == "USD/shares"


def test_sec_published_after_filed() -> None:
    assert published_after_filed("2026-10-25") == datetime(2026, 10, 26, 0, 0, tzinfo=UTC)


def test_sec_parse_rejects_bad_json() -> None:
    import pytest
    from aat_sec.companyfacts import SecError

    with pytest.raises(SecError):
        parse_companyfacts("{not json")


def test_sec_parse_handles_missing_facts() -> None:
    data = parse_companyfacts(json.dumps({"cik": 320193, "entityName": "X", "facts": {}}))
    assert data["metrics"] == {}


def test_alfred_vintage_uses_real_publication_date() -> None:
    body = json.dumps(
        {
            "observations": [
                {
                    "date": "2024-01-01",
                    "value": "4.5",
                    "realtime_start": "2024-01-03",
                },
                {
                    "date": "2024-02-01",
                    "value": "4.6",
                    "realtime_start": "2024-02-05",
                },
            ]
        }
    )
    as_of = date(2024, 2, 10)
    vintages = parse_vintage(body, as_of=as_of)
    assert len(vintages) == 2
    assert vintages[0].published_at == datetime(2024, 1, 3, tzinfo=UTC)
    assert vintages[1].published_at == datetime(2024, 2, 5, tzinfo=UTC)
    # future vintages are dropped (conservative)
    body2 = json.dumps(
        {"observations": [{"date": "2024-03-01", "value": "4.7", "realtime_start": "2024-03-20"}]}
    )
    assert parse_vintage(body2, as_of=date(2024, 3, 10)) == []


def test_alfred_is_available_as_of() -> None:
    obs = VintageObservation(observation_date=date(2024, 1, 1), value=4.5, vintage_date=date(2024, 1, 3))
    assert is_available_as_of(obs, date(2024, 1, 2)) is False
    assert is_available_as_of(obs, date(2024, 1, 3)) is True


def test_alfred_missing_vintage_falls_back_to_as_of() -> None:
    body = json.dumps({"observations": [{"date": "2024-01-01", "value": "4.5", "realtime_start": ""}]})
    vintages = parse_vintage(body, as_of=date(2024, 1, 10))
    assert len(vintages) == 1
    # conservative: not available until as_of when no vintage known
    assert vintages[0].vintage_date == date(2024, 1, 10)
    assert vintages[0].published_at == datetime(2024, 1, 10, tzinfo=UTC)



def test_fred_fallback_publication_lags_are_conservative_by_frequency() -> None:
    assert estimated_published_at("CPIAUCSL", date(2026, 1, 1)) == datetime(
        2026, 2, 15, 0, 0, tzinfo=UTC
    )
    assert estimated_published_at("DGS10", date(2026, 1, 2)) == datetime(
        2026, 1, 4, 0, 0, tzinfo=UTC
    )
    assert estimated_published_at("IRSTCI01JPM156N", date(2026, 1, 1)) == datetime(
        2026, 3, 2, 0, 0, tzinfo=UTC
    )
