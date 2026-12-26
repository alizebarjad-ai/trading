"""Unit tests for the FRED CSV parser and the SEC companyfacts extractor."""

from __future__ import annotations

import json
from datetime import UTC, datetime

from aat_fred.series import Observation, parse_csv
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
