from __future__ import annotations

from datetime import UTC, date, datetime

from aat_fred.cftc import _conservative_publication_time, parse_gold_rows


def test_parse_gold_rows_normalizes_managed_money_net_position() -> None:
    rows = [
        {
            "id": "261221088691C",
            "cftc_contract_market_code": "088691",
            "market_and_exchange_names": "GOLD - COMMODITY EXCHANGE INC.",
            "report_date_as_yyyy_mm_dd": "2026-12-21T00:00:00.000",
            "open_interest_all": "370718",
            "m_money_positions_long_all": "129294",
            "m_money_positions_short_all": "23643",
            "m_money_positions_spread": "33171",
            "pct_of_oi_m_money_long_all": "34.9",
            "pct_of_oi_m_money_short_all": "6.4",
            "change_in_m_money_long_all": "-1937",
            "change_in_m_money_short_all": "-678",
        },
        {
            "id": "other",
            "cftc_contract_market_code": "999999",
            "report_date_as_yyyy_mm_dd": "2026-12-21T00:00:00.000",
            "open_interest_all": "1",
            "m_money_positions_long_all": "1",
            "m_money_positions_short_all": "0",
        },
    ]
    parsed = parse_gold_rows(rows)
    assert len(parsed) == 1
    assert parsed[0]["managed_money_net"] == 105651
    assert parsed[0]["managed_money_net_pct_open_interest"] > 0.28
    assert parsed[0]["publication_time_estimated"] is True


def test_parse_gold_rows_skips_incomplete_records() -> None:
    assert parse_gold_rows(
        [{"cftc_contract_market_code": "088691", "report_date_as_yyyy_mm_dd": "2026-12-21"}]
    ) == []



def test_cftc_publication_proxy_handles_holiday_shifted_report_day() -> None:
    assert _conservative_publication_time(date(2026, 12, 21)) == datetime(
        2026, 12, 26, 0, 0, tzinfo=UTC
    )
    assert _conservative_publication_time(date(2026, 12, 22)) == datetime(
        2026, 12, 26, 0, 0, tzinfo=UTC
    )
