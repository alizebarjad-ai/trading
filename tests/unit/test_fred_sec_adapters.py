"""Unit tests for the FRED CSV parser and the SEC companyfacts extractor."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime

from aat_fred.alfred import (
    VintageObservation,
    is_available_as_of,
    parse_vintage,
)
from aat_fred.calendar import (
    parse_bea_calendar,
    parse_bls_calendar,
    parse_boe_calendar,
    parse_boj_calendar,
    parse_ecb_calendar,
    parse_eurostat_calendar,
    parse_fomc_calendar,
    parse_japan_cpi_calendar,
    parse_japan_gdp_calendar,
    parse_ons_calendar,
    sync_official_calendars,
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
    assert vintages[0].published_at == datetime(2024, 1, 4, tzinfo=UTC)
    assert vintages[1].published_at == datetime(2024, 2, 6, tzinfo=UTC)
    # future vintages are dropped (conservative)
    body2 = json.dumps(
        {"observations": [{"date": "2024-03-01", "value": "4.7", "realtime_start": "2024-03-20"}]}
    )
    assert parse_vintage(body2, as_of=date(2024, 3, 10)) == []


def test_alfred_is_available_as_of() -> None:
    obs = VintageObservation(observation_date=date(2024, 1, 1), value=4.5, vintage_date=date(2024, 1, 3))
    assert is_available_as_of(obs, date(2024, 1, 2)) is False
    assert is_available_as_of(obs, date(2024, 1, 3)) is False
    assert is_available_as_of(obs, date(2024, 1, 4)) is True


def test_alfred_missing_vintage_falls_back_to_as_of() -> None:
    body = json.dumps({"observations": [{"date": "2024-01-01", "value": "4.5", "realtime_start": ""}]})
    vintages = parse_vintage(body, as_of=date(2024, 1, 10))
    assert len(vintages) == 1
    # conservative: not available until as_of when no vintage known
    assert vintages[0].vintage_date == date(2024, 1, 10)
    assert vintages[0].published_at == datetime(2024, 1, 11, tzinfo=UTC)


def test_fred_fallback_publication_lags_are_conservative_by_frequency() -> None:
    assert estimated_published_at("CPIAUCSL", date(2026, 1, 1)) == datetime(2026, 2, 15, 0, 0, tzinfo=UTC)
    assert estimated_published_at("DGS10", date(2026, 1, 2)) == datetime(2026, 1, 4, 0, 0, tzinfo=UTC)
    assert estimated_published_at("IRSTCI01JPM156N", date(2026, 1, 1)) == datetime(
        2026, 3, 2, 0, 0, tzinfo=UTC
    )


def test_bls_calendar_extracts_cpi_payrolls_and_dst_adjusted_utc_time() -> None:
    html = """<table><tr><th>Date</th><th>Time</th><th>Release</th></tr>
<tr><td>Friday, March 05, 2027</td><td>08:30 AM</td><td><b>Employment Situation</b> for February 2027</td></tr>
<tr><td>Wednesday, March 10, 2027</td><td>08:30 AM</td><td><b>Consumer Price Index</b> for February 2027</td></tr>
<tr><td>Wednesday, July 14, 2027</td><td>08:30 AM</td><td><b>Consumer Price Index</b> for June 2027</td></tr>
</table>"""
    events = parse_bls_calendar(html, year=2027)
    assert [event["event_code"] for event in events] == ["US_EMPLOYMENT_SITUATION", "US_CPI", "US_CPI"]
    assert events[0]["scheduled_at"] == "2027-03-05T13:30:00+00:00"
    assert events[1]["scheduled_at"] == "2027-03-10T13:30:00+00:00"
    assert events[2]["scheduled_at"] == "2027-07-14T12:30:00+00:00"
    assert all(event["source"] == "bls" and event["currency"] == "USD" for event in events)


def test_bea_calendar_extracts_gdp_estimate_and_pce_release() -> None:
    html = """<table><tr><th>Year 2027</th><th>Type</th><th>Release</th></tr>
<tr><td>January 28<br>8:30 AM</td><td>News</td><td>GDP (Advance Estimate), 4th Quarter and Year 2026</td></tr>
<tr><td>January 28<br>8:30 AM</td><td>News</td><td>Personal Income and Outlays, December 2026</td></tr>
</table>"""
    events = parse_bea_calendar(html, year=2027)
    assert [event["event_code"] for event in events] == ["US_GDP", "US_PCE"]
    assert all(event["scheduled_at"] == "2027-01-28T13:30:00+00:00" for event in events)
    assert events[0]["reference_period"] == "2026-Q4:advance"


def test_boj_calendar_extracts_policy_decision_and_publication_schedule() -> None:
    html = """<h2 id="p2027">2027</h2><table>
<tr><th>Date of MPM</th><th colspan="3">Release Schedule</th></tr>
<tr><th>Outlook Report</th><th>Summary of Opinions</th><th>MPM Minutes</th></tr>
<tr><td>Jan. 22 (Fri.), 23 (Sat.)</td><td>Jan. 23 (Sat.)</td><td>Feb. 1 (Mon.)</td><td>Mar. 25 (Thu.)</td></tr>
</table>"""
    events = parse_boj_calendar(html, years={2027})
    codes = {event["event_code"] for event in events}
    assert {
        "BOJ_MPM_DECISION",
        "BOJ_OUTLOOK_BANK_VIEW",
        "BOJ_SUMMARY_OF_OPINIONS",
        "BOJ_MPM_MINUTES",
    } <= codes
    decision = next(event for event in events if event["event_code"] == "BOJ_MPM_DECISION")
    assert decision["date"] == "2027-01-23"
    assert decision["currency"] == "JPY"


def test_ecb_calendar_extracts_only_monetary_policy_decision_days() -> None:
    html = """<dl>
<dt>03/02/2027</dt><dd>Governing Council of the ECB: monetary policy meeting in Frankfurt (Day 1)</dd>
<dt>04/02/2027</dt><dd>Governing Council of the ECB: monetary policy meeting in Frankfurt (Day 2), followed by press conference</dd>
<dt>24/02/2027</dt><dd>Governing Council of the ECB: non-monetary policy meeting (virtual)</dd>
<dt>18/03/2027</dt><dd>Governing Council of the ECB: monetary policy meeting in Frankfurt (Day 2), followed by press conference</dd>
</dl>"""
    events = parse_ecb_calendar(html, years={2027})
    assert [event["date"] for event in events] == ["2027-02-04", "2027-03-18"]
    assert all(event["event_code"] == "ECB_MONETARY_POLICY_DECISION" for event in events)
    assert all(event["currency"] == "EUR" and event["source"] == "ecb" for event in events)


def test_boe_calendar_extracts_confirmed_mpc_dates_only() -> None:
    html = """<h2>2027 confirmed dates</h2><table>
<tr><td>Thursday 4 February</td><td>February MPC Summary and minutes</td></tr>
<tr><td>Thursday 18 March</td><td>March MPC Summary and minutes</td></tr>
</table>
<h2>2028 provisional dates</h2><table>
<tr><td>Thursday 3 February</td><td>February MPC Summary and minutes</td></tr>
</table>"""
    events = parse_boe_calendar(html, years={2027, 2028})
    assert [event["date"] for event in events] == ["2027-02-04", "2027-03-18"]
    assert all(event["event_code"] == "BOE_MPC_DECISION" for event in events)
    assert all(event["currency"] == "GBP" and event["source"] == "boe" for event in events)


def test_ons_calendar_parses_macro_releases_and_london_dst() -> None:
    body = """<ol>
<li><a href="/releases/consumer-price-inflation-uk-june-2027"
data-gtm-release-title="Consumer price inflation, UK: June 2027"
data-gtm-release-date="20270714" data-gtm-release-time="09:30">Consumer price inflation</a>
<div><span>Release date:</span><span>14 July 2027 9:30am</span><span>Confirmed</span></div></li>
<li><a href="/releases/gdp-monthly-estimate-uk-june-2027"
data-gtm-release-title="GDP monthly estimate, UK: June 2027"
data-gtm-release-date="20270714" data-gtm-release-time="07:00">GDP monthly estimate</a>
<div><span>Provisional</span></div></li>
</ol>"""
    events = parse_ons_calendar(body)
    assert [event["event_code"] for event in events] == ["UK_CPI", "UK_GDP"]
    assert events[0]["scheduled_at"] == "2027-07-14T08:30:00+00:00"
    assert events[1]["event_status"] == "provisional"
    assert events[1]["scheduled_at"] == "2027-07-14T06:00:00+00:00"
    assert all(event["currency"] == "GBP" for event in events)


def test_ons_calendar_retains_cancelled_release_as_revision() -> None:
    body = """<li><a href="/releases/consumer-price-inflation-uk-june-2027"
data-gtm-release-title="Consumer price inflation, UK: June 2027"
data-gtm-release-date="20270714" data-gtm-release-time="09:30">Consumer price inflation</a>
<div><span>Cancelled</span></div></li>"""
    events = parse_ons_calendar(body, default_status="cancelled")
    assert len(events) == 1
    assert events[0]["event_status"] == "cancelled"
    assert events[0]["event_key"] == "ons:UK_CPI:consumer-price-inflation-uk-june-2027"


def test_ons_calendar_ignores_duplicate_time_series_entries() -> None:
    body = """<ol>
<li><a href="/releases/gdp-monthly-estimate-uk-june-2027"
data-gtm-release-title="GDP monthly estimate, UK: June 2027"
data-gtm-release-date="20270714" data-gtm-release-time="07:00">GDP monthly estimate</a>
<span>Confirmed</span></li>
<li><a href="/releases/gdp-monthly-estimate-uk-june-2027-time-series"
data-gtm-release-title="GDP monthly estimate, UK: June 2027 time series"
data-gtm-release-date="20270714" data-gtm-release-time="07:00">GDP monthly estimate time series</a>
<span>Confirmed</span></li>
</ol>"""
    events = parse_ons_calendar(body)
    assert len(events) == 1
    assert events[0]["event_code"] == "UK_GDP"
    assert "time series" not in events[0]["name"].casefold()


def test_eurostat_calendar_extracts_hicp_gdp_and_unemployment_without_inventing_time() -> None:
    body = json.dumps(
        [
            {
                "recordid": "24464650",
                "allDay": True,
                "types": [
                    {"label": "Data release", "order": 1},
                    {"label": "Euro indicators release", "order": 2},
                ],
                "period": "December 2026",
                "euroind": True,
                "euroindAuthor": "estat",
                "start": "2027-01-06T11:00Z",
                "datasetCodes": "prc_hicp_fp,prc_hicp_manr,prc_hicp_mmor",
                "theme": "Economy and finance",
                "preliminary": False,
                "title": "Flash estimate inflation euro area",
            },
            {
                "recordid": "24464759",
                "allDay": True,
                "types": [
                    {"label": "Data release", "order": 1},
                    {"label": "Euro indicators release", "order": 2},
                ],
                "period": "Q4/2026",
                "euroind": True,
                "euroindAuthor": "estat",
                "start": "2027-01-29T11:00Z",
                "datasetCodes": "namq_10_gdp",
                "theme": "Economy and finance",
                "preliminary": True,
                "title": "Preliminary flash estimate GDP - EU and euro area",
            },
            {
                "recordid": "24464770",
                "allDay": True,
                "types": [
                    {"label": "Data release", "order": 1},
                    {"label": "Euro indicators release", "order": 2},
                ],
                "period": "November 2026",
                "euroind": True,
                "euroindAuthor": "estat",
                "start": "2027-02-01T11:00Z",
                "datasetCodes": "une_rt_m",
                "theme": "Population and social conditions",
                "preliminary": False,
                "title": "Unemployment",
            },
            {
                "recordid": "ignored-ecb",
                "allDay": True,
                "types": [
                    {"label": "Data release", "order": 1},
                ],
                "euroind": True,
                "euroindAuthor": "ecb",
                "start": "2027-02-02T11:00Z",
                "datasetCodes": "",
                "title": "Interest rates (3 months)",
            },
            {
                "recordid": "ignored-non-euro",
                "allDay": True,
                "types": [{"label": "Data release", "order": 1}],
                "euroind": False,
                "euroindAuthor": "estat",
                "start": "2027-02-03T11:00Z",
                "datasetCodes": "sts_inpr_m",
                "title": "Industrial production",
            },
        ]
    )
    events = parse_eurostat_calendar(body)
    assert [event["event_code"] for event in events] == [
        "EU_HICP",
        "EU_GDP",
        "EU_UNEMPLOYMENT",
    ]
    assert events[0]["date"] == "2027-01-06"
    assert events[0]["scheduled_at"] is None
    assert events[0]["time_precision"] == "date"
    assert events[0]["currency"] == "EUR"
    assert events[0]["eurostat_dataset_codes"] == [
        "prc_hicp_fp",
        "prc_hicp_manr",
        "prc_hicp_mmor",
    ]
    assert events[1]["event_status"] == "scheduled"
    assert events[1]["eurostat_preliminary"] is True
    assert events[1]["reference_period"] == "Q4/2026"


def test_eurostat_calendar_preserves_exact_time_only_for_timed_events() -> None:
    body = json.dumps(
        [
            {
                "recordid": "timed-1",
                "allDay": False,
                "types": [{"label": "Data release", "order": 1}],
                "euroind": True,
                "euroindAuthor": "estat",
                "start": "2027-03-03T10:00:00Z",
                "datasetCodes": "prc_hicp_midx",
                "title": "Inflation (HICP)",
            }
        ]
    )
    events = parse_eurostat_calendar(body)
    assert len(events) == 1
    assert events[0]["scheduled_at"] == "2027-03-03T10:00:00+00:00"
    assert events[0]["time_precision"] == "minute"


def test_eurostat_calendar_includes_ecfin_economic_sentiment_but_not_ecb_rates() -> None:
    body = json.dumps(
        [
            {
                "recordid": "ecfin-esi",
                "allDay": True,
                "types": [{"label": "Data release", "order": 1}],
                "euroind": True,
                "euroindAuthor": "ecfin",
                "start": "2027-01-28T11:00Z",
                "datasetCodes": "teibs010",
                "title": "Economic Sentiment Indicator & Business Climate Indicator",
            },
            {
                "recordid": "ecb-rates",
                "allDay": True,
                "types": [{"label": "Data release", "order": 1}],
                "euroind": True,
                "euroindAuthor": "ecb",
                "start": "2027-01-14T11:00Z",
                "datasetCodes": "",
                "title": "Interest rates (3 months)",
            },
        ]
    )
    events = parse_eurostat_calendar(body)
    assert len(events) == 1
    assert events[0]["event_code"] == "EU_ECONOMIC_SENTIMENT"
    assert events[0]["eurostat_author"] == "ecfin"
    assert events[0]["event_status"] == "scheduled"


def test_eurostat_calendar_rejects_non_array_payload() -> None:
    import pytest
    from aat_fred.calendar import CalendarError

    with pytest.raises(CalendarError, match="JSON array"):
        parse_eurostat_calendar(json.dumps({"events": []}))


def test_fomc_calendar_preserves_both_meeting_days_without_inventing_release_time() -> None:
    html = """<h3>2027 FOMC Meetings</h3>
<div class="fomc-meeting__month"><strong>January</strong></div>
<div class="fomc-meeting__date">26-27</div>"""
    events = parse_fomc_calendar(html)
    assert len(events) == 1
    event = events[0]
    assert event["event_code"] == "US_FOMC"
    assert event["date"] == "2027-01-27"
    assert event["meeting_start_date"] == "2027-01-26"
    assert event["meeting_end_date"] == "2027-01-27"
    assert event["scheduled_at"] is None
    assert event["time_precision"] == "date"


def test_official_calendar_sync_routes_all_sources_and_persists_one_snapshot(monkeypatch) -> None:
    from aat_fred import calendar

    fomc = """<h3>2027 FOMC Meetings</h3>
<div class="fomc-meeting__month"><strong>January</strong></div>
<div class="fomc-meeting__date">26-27</div>"""
    bls = """<table><tr><td>Friday, March 05, 2027</td><td>08:30 AM</td>
<td>Employment Situation for February 2027</td></tr></table>"""
    bea = """<table><tr><td>January 28<br>8:30 AM</td><td>News</td>
<td>GDP (Advance Estimate), 4th Quarter and Year 2026</td></tr></table>"""
    boj = """<h2 id="p2027">2027</h2><table>
<tr><th>Date of MPM</th><th>Outlook</th><th>Opinions</th><th>Minutes</th></tr>
<tr><td>Jan. 22 (Fri.), 23 (Sat.)</td><td>Jan. 23 (Sat.)</td>
<td>Feb. 1 (Mon.)</td><td>Mar. 25 (Thu.)</td></tr></table>"""
    ecb = """<dl><dt>04/02/2027</dt><dd>Monetary policy meeting (Day 2)</dd></dl>"""
    boe = """<h2>2027 confirmed dates</h2><table>
<tr><td>Thursday 4 February</td><td>February MPC Summary and minutes</td></tr></table>"""
    jp_cpi = """<table><tr><th>Japan</th><th>Date of release</th><th>Tokyo</th><th>Date of release</th><th>Remarks</th></tr>\n<tr><td>December, 2026</td><td>January 22, 2027</td><td>January, 2027</td><td>January 29, 2027</td><td></td></tr></table>"""
    jp_gdp = """<table><tr><td>Oct.-Dec. 2026 (The First Preliminary)</td><td>Monday, February 15, 2027</td><td>8:50AM (JST)</td></tr>\n<tr><td>Oct.-Dec. 2026 (The Second Preliminary)</td><td>Tuesday, March 9, 2027</td><td>8:50AM (JST)</td></tr></table>"""
    ons = """<ol><li><a href="/releases/consumer-price-inflation-uk-june-2027"
data-gtm-release-title="Consumer price inflation, UK: June 2027"
data-gtm-release-date="20270714" data-gtm-release-time="09:30">CPI</a>
<span>Confirmed</span></li></ol>"""

    calls: list[tuple[str, dict[str, object]]] = []

    def get(url: str, params: dict[str, object]) -> tuple[int, str]:
        calls.append((url, params))
        if url == calendar.FOMC_URL:
            return 200, fomc
        if url.startswith("https://www.bls.gov/"):
            return 200, bls
        if url.startswith("https://www.bea.gov/"):
            return 200, bea
        if url == calendar.BOJ_URL:
            return 200, boj
        if url == calendar.JP_CPI_URL:
            return 200, jp_cpi
        if url == calendar.JP_GDP_URL:
            return 200, jp_gdp
        if url.startswith(calendar.ECB_URL):
            return 200, ecb
        if url == calendar.BOE_URL:
            return 200, boe
        if url == calendar.EUROSTAT_URL:
            return 200, "[]"
        if url == calendar.ONS_URL:
            return 200, ons if params["release-type"] == "type-upcoming" else ""
        raise AssertionError(f"unexpected calendar source: {url}")

    persisted: dict[str, object] = {}

    def persist(_engine, events, now_utc):
        persisted["events"] = events
        persisted["now"] = now_utc
        return {
            "events": len(events),
            "upcoming": len(events),
            "inserted": len(events),
            "first": "2027-01-23",
        }

    monkeypatch.setattr(calendar, "_persist_events", persist)
    result = sync_official_calendars(object(), get=get, now=datetime(2027, 1, 2, tzinfo=UTC), years=(2027,))
    codes = {event["event_code"] for event in persisted["events"]}
    assert {
        "US_FOMC",
        "US_EMPLOYMENT_SITUATION",
        "US_GDP",
        "BOJ_MPM_DECISION",
        "ECB_MONETARY_POLICY_DECISION",
        "BOE_MPC_DECISION",
        "UK_CPI",
        "JP_CPI",
        "JP_GDP",
    } <= codes
    assert result["errors"] == {}
    assert result["sources"]["fed"] == 1
    assert result["sources"]["bls:2027"] == 1
    assert result["sources"]["bea:2027"] == 1
    assert result["sources"]["boj"] == 4
    assert result["sources"]["japan_cpi"] == 2
    assert result["sources"]["japan_gdp"] == 2
    assert result["sources"]["ecb:2027"] == 1
    assert result["sources"]["boe"] == 1
    assert result["sources"]["ons:type-upcoming:1"] == 1
    assert result["events"] == len(persisted["events"])
    assert len(calls) == 17


def test_official_calendar_sync_reports_partial_provider_failure(monkeypatch) -> None:
    from aat_fred import calendar

    persisted: list[dict[str, object]] = []

    def get(url: str, params: dict[str, object]) -> tuple[int, str]:
        if url == calendar.BOJ_URL:
            return 503, ""
        if url == calendar.FOMC_URL:
            return (
                200,
                """<h3>2027 FOMC Meetings</h3>
<div class="fomc-meeting__month"><strong>January</strong></div>
<div class="fomc-meeting__date">26-27</div>""",
            )
        return 200, ""

    def persist(_engine, events, _now):
        persisted.extend(events)
        return {"events": len(events), "upcoming": len(events), "inserted": len(events), "first": None}

    monkeypatch.setattr(calendar, "_persist_events", persist)
    result = sync_official_calendars(object(), get=get, now=datetime(2027, 1, 2, tzinfo=UTC), years=(2027,))
    assert result["errors"]["boj"] == "CalendarError: HTTP 503"
    assert result["sources"]["fed"] == 1
    assert persisted


def test_official_calendar_sync_fails_when_every_source_is_unavailable() -> None:
    import pytest
    from aat_fred.calendar import CalendarError, sync_official_calendars

    def unavailable(_url: str, _params: dict[str, object]) -> tuple[int, str]:
        return 503, ""

    with pytest.raises(CalendarError, match="all official calendar sources failed"):
        sync_official_calendars(
            object(), get=unavailable, now=datetime(2027, 1, 2, tzinfo=UTC), years=(2027,)
        )


def test_japan_cpi_calendar_parses_national_and_tokyo_dates_across_year_boundary() -> None:
    html = """<table>
<tr><th colspan="2">Japan</th><th colspan="2">Ku-area of Tokyo (preliminary)</th><th>Remarks</th></tr>
<tr><th>Survey month</th><th>Date of release</th><th>Survey month</th><th>Date of release</th><th>Remarks</th></tr>
<tr><td>November, 2026</td><td>December 18, 2026</td><td>December, 2026</td><td>December 25, 2026</td><td></td></tr>
<tr><td>December</td><td>January 22, 2027</td><td>January, 2027</td><td>January 29, 2027</td><td></td></tr>
<tr><td>January, 2027</td><td>February 19</td><td>February</td><td>February 26</td><td></td></tr>
</table>"""
    events = parse_japan_cpi_calendar(html)
    national = [event for event in events if event["event_code"] == "JP_CPI"]
    tokyo = [event for event in events if event["event_code"] == "JP_TOKYO_CPI_PRELIMINARY"]
    assert [event["date"] for event in national] == ["2026-12-18", "2027-01-22", "2027-02-19"]
    assert [event["date"] for event in tokyo] == ["2026-12-25", "2027-01-29", "2027-02-26"]
    assert all(event["scheduled_at"] is None for event in events)
    assert all(event["time_precision"] == "date" for event in events)
    assert all(event["currency"] == "JPY" for event in events)


def test_japan_gdp_calendar_parses_exact_release_dates_and_omits_conditional_dates() -> None:
    html = """<h2>Quarterly Estimates of GDP</h2><table>
<tr><th>Reporting period</th><th>Release Date</th><th>Time</th></tr>
<tr><td>Oct.-Dec. 2026 (The First Preliminary)</td>
<td>Monday, February 15, 2027</td><td>8:50AM (JST)</td></tr>
<tr><td>Oct.-Dec. 2026 (The Second Preliminary)</td>
<td>Tuesday, March 9, 2027</td><td>8:50AM (JST)</td></tr>
<tr><td>Jan.-Mar. 2027 (The First Preliminary)</td>
<td>No later than the later day of the following two</td><td>8:50AM (JST)</td></tr>
</table>"""
    events = parse_japan_gdp_calendar(html)
    assert [event["reference_period"] for event in events] == ["2026-Q4:first", "2026-Q4:second"]
    assert [event["date"] for event in events] == ["2027-02-15", "2027-03-09"]
    assert all(event["scheduled_at"].endswith("23:50:00+00:00") for event in events)
    assert all(event["currency"] == "JPY" and event["event_code"] == "JP_GDP" for event in events)
