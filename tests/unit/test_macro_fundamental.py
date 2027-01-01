"""Unit tests for the FRED macro agent and the SEC fundamental agent (fake gateway)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from aat_core.config.constants import AgentName, AgentStatus
from aat_core.contracts.agent import FundamentalPayload, MacroPayload
from aat_data.canonical import Bar
from aat_data.gateway import Release
from aat_intel.agents.base import AgentContext
from aat_intel.agents.fundamental import FundamentalAgent
from aat_intel.agents.macro import MacroAgent, _recent_economic_releases

AS_OF = datetime(2026, 11, 10, 12, 0, 0, tzinfo=UTC)


class FakeGateway:
    def __init__(self, releases: list[Release], bars: list[Bar] | None = None) -> None:
        self.releases = releases
        self.bars = bars or []

    def get_releases(
        self,
        *,
        kind: str,
        as_of: datetime,
        instrument_id: str | None = None,
        start: datetime | None = None,
    ) -> list[Release]:
        out = [
            r
            for r in self.releases
            if r.kind == kind
            and r.published_at <= as_of
            and r.received_at <= as_of
            and r.instrument_id == instrument_id
        ]
        return sorted(out, key=lambda r: r.published_at)

    def get_latest_releases(self, *, kind: str, as_of: datetime) -> list[Release]:
        latest: dict[str, Release] = {}
        for r in self.releases:
            if r.kind == kind and r.instrument_id is not None and r.published_at <= as_of:
                latest[r.instrument_id] = r
        return list(latest.values())

    def get_bars(
        self,
        *,
        instrument_id: str,
        timeframe: str,
        as_of: datetime,
        start: datetime | None = None,
        end: datetime | None = None,
    ) -> list[Bar]:
        return [b for b in self.bars if b.ts <= as_of]


def _release(
    kind: str,
    payload: dict[str, Any],
    published_at: datetime,
    instrument_id: str | None = None,
    received_at: datetime | None = None,
) -> Release:
    return Release(
        release_id=str(uuid4()),
        instrument_id=instrument_id,
        kind=kind,
        published_at=published_at,
        received_at=received_at or datetime(2026, 1, 1, tzinfo=UTC),
        source=kind.split("_")[0],
        source_url=None,
        payload=payload,
    )


def _fred(series_id: str, day: str, value: float) -> Release:
    pub = datetime.fromisoformat(day) + timedelta(days=1)
    return _release(
        "fred_series",
        {"series_id": series_id, "observation_date": day, "value": value},
        pub.replace(tzinfo=UTC),
    )


def _macro_releases(*, curve: float = 0.8, fed_prev: float = 3.5, fed_now: float = 3.5) -> list[Release]:
    out: list[Release] = []
    # monthly points: 2025-01 .. 2026-10 (22 months)
    base = datetime(2025, 1, 1, tzinfo=UTC)
    for i in range(22):
        day = (base + timedelta(days=30 * i)).date().isoformat()
        value = 300.0 * (1.03 ** (i / 12))
        out.append(_fred("CPIAUCSL", day, round(value, 3)))
    for i in range(22):
        day = (base + timedelta(days=30 * i)).date().isoformat()
        out.append(_fred("UNRATE", day, 4.0))
    for i in range(22):
        day = (base + timedelta(days=30 * i)).date().isoformat()
        val = fed_prev if i < 19 else fed_now
        out.append(_fred("FEDFUNDS", day, val))
    for i in range(22):
        day = (base + timedelta(days=30 * i)).date().isoformat()
        out.append(_fred("T10Y2Y", day, curve))
        out.append(_fred("DGS10", day, 4.5))
        out.append(_fred("DGS2", day, 4.0))
    out.append(_fred("FEDFUNDS", "2026-11-01", fed_now))
    out.append(_fred("ECBDFR", "2026-11-05", 2.75))
    out.append(_fred("T10Y2Y", "2026-11-09", curve))
    out.append(_fred("DGS10", "2026-11-09", 4.5))
    out.append(_fred("DGS2", "2026-11-09", 4.0))
    return out


def _ctx(gateway: FakeGateway | None, *, asset_class: str | None = "equity") -> AgentContext:
    return AgentContext(
        graph_run_id=uuid4(),
        instrument_id=UUID("0194a0b1-0000-7000-8000-000000000101"),
        timeframe="1h",
        as_of=AS_OF,
        stale_bars=0,
        gateway=gateway,  # type: ignore[arg-type]
        asset_class=asset_class,
    )


def _bars(price: float = 100.0) -> list[Bar]:
    return [
        Bar(
            ts=AS_OF - timedelta(hours=2),
            open=Decimal(str(price)),
            high=Decimal(str(price + 1)),
            low=Decimal(str(price - 1)),
            close=Decimal(str(price)),
            volume=Decimal("1000"),
        )
    ]


def test_macro_agent_returns_valid_payload_with_positive_curve() -> None:
    gw = FakeGateway(_macro_releases(curve=0.8))
    msg = MacroAgent()(_ctx(gw))
    assert msg.status is AgentStatus.OK
    assert msg.agent is AgentName.MACRO
    payload = MacroPayload.model_validate(msg.payload)
    assert payload.regime_bias == "risk_on"
    assert payload.policy_stance["fed"] == "neutral"
    assert payload.key_rates["fed_funds"] == 3.5
    assert payload.key_rates["yield_curve_10y2y"] == 0.8
    assert payload.upcoming_events == []
    assert msg.evidence and all(e.kind == "macro_release" for e in msg.evidence)
    assert len(msg.input_refs.release_ids) >= 4
    assert 0.05 <= msg.confidence <= 0.85
    assert msg.model_ref == "macro_fred_asset_context:v3"


def test_macro_agent_preserves_calendar_source_currency_and_release_time() -> None:
    calendar = _release(
        "macro_calendar",
        {
            "date": "2026-12-15",
            "name": "Consumer Price Index",
            "impact": "high",
            "scheduled_at": "2026-12-15T13:30:00+00:00",
            "timezone": "America/New_York",
            "currency": "USD",
            "source": "bls",
            "event_code": "US_CPI",
        },
        datetime(2026, 11, 9, tzinfo=UTC),
    )
    gateway = FakeGateway([*_macro_releases(), calendar])
    payload = MacroPayload.model_validate(MacroAgent()(_ctx(gateway)).payload)
    assert len(payload.upcoming_events) == 1
    event = payload.upcoming_events[0]
    assert event.event_code == "US_CPI"
    assert event.currency == "USD"
    assert event.source == "bls"
    assert event.timezone == "America/New_York"
    assert event.scheduled_at == datetime(2026, 12, 15, 13, 30, tzinfo=UTC)


def test_macro_agent_flags_risk_off_with_inverted_curve_and_hikes() -> None:
    gw = FakeGateway(_macro_releases(curve=-0.4, fed_prev=3.0, fed_now=4.0))
    msg = MacroAgent()(_ctx(gw))
    assert msg.status is AgentStatus.OK
    payload = MacroPayload.model_validate(msg.payload)
    assert payload.regime_bias == "risk_off"
    assert payload.policy_stance["fed"] == "hawkish"


def test_macro_agent_degrades_without_source_or_required_series() -> None:
    assert MacroAgent()(_ctx(None)).status is AgentStatus.DEGRADED
    empty = MacroAgent()(_ctx(FakeGateway([])))
    assert empty.status is AgentStatus.DEGRADED
    assert "no macro releases" in (empty.rationale or "")
    partial = FakeGateway([r for r in _macro_releases() if r.payload["series_id"] != "FEDFUNDS"])
    msg = MacroAgent()(_ctx(partial))
    assert msg.status is AgentStatus.DEGRADED
    assert "FEDFUNDS" in (msg.rationale or "")


def test_macro_agent_does_not_see_releases_published_after_as_of() -> None:
    early = datetime(2026, 9, 1, tzinfo=UTC)
    gw = FakeGateway(_macro_releases(curve=0.8))
    ctx = AgentContext(
        graph_run_id=uuid4(),
        instrument_id=uuid4(),
        timeframe="1h",
        as_of=early,
        stale_bars=0,
        gateway=gw,  # type: ignore[arg-type]
    )
    msg = MacroAgent()(ctx)
    assert msg.status is AgentStatus.OK
    assert all(ev.published_at is not None and ev.published_at <= early for ev in msg.evidence)


def _sec_payload(metrics: dict[str, Any] | None = None) -> dict[str, Any]:
    def q(base: str, start_year: int, vals: list[float], fiscal_start_month: int = 1) -> list[dict[str, Any]]:
        out = []
        for idx, val in enumerate(vals):
            y = start_year + (idx // 4)
            m = fiscal_start_month + (idx % 4)
            start = datetime(y, m, 1, tzinfo=UTC)
            end = start + timedelta(days=90)
            out.append(
                {
                    "start": start.date().isoformat(),
                    "end": end.date().isoformat(),
                    "val": val,
                    "filed": (end + timedelta(days=25)).date().isoformat(),
                    "form": "10-Q",
                    "fp": f"Q{(m - 1) % 4 + 1}",
                    "unit": "USD",
                }
            )
        return out

    if metrics is not None:
        return {"symbol": "AAPL", "latest_filed": "2026-10-30", "metrics": metrics}
    return {
        "symbol": "AAPL",
        "latest_filed": "2026-10-30",
        "metrics": {
            "revenue": q("r", 2025, [100e9, 101e9, 102e9, 103e9, 108e9, 109e9, 110e9, 111e9]),
            "net_income": q("n", 2025, [24e9] * 8),
            "eps_diluted": q("e", 2025, [1.5] * 4 + [1.65] * 4),
            "operating_cash_flow": q("o", 2025, [28e9] * 8),
            "equity": [
                {"end": "2026-09-30", "val": 75e9, "filed": "2026-10-30", "form": "10-Q", "unit": "USD"}
            ],
            "liabilities": [
                {"end": "2026-09-30", "val": 300e9, "filed": "2026-10-30", "form": "10-Q", "unit": "USD"}
            ],
            "shares_outstanding": [
                {
                    "end": "2026-09-30",
                    "val": 15e9,
                    "filed": "2026-10-30",
                    "form": "10-Q",
                    "unit": "shares",
                }
            ],
        },
    }


def _fund_ctx(
    payload: dict[str, Any], *, asset_class: str | None = "equity", published_at: datetime | None = None
) -> AgentContext:
    instrument_id = "0194a0b1-0000-7000-8000-000000000101"
    release = _release(
        "sec_fundamentals",
        payload,
        published_at or datetime(2026, 10, 31, tzinfo=UTC),
        instrument_id=instrument_id,
    )
    gw = FakeGateway([release], _bars(price=200.0))
    return AgentContext(
        graph_run_id=uuid4(),
        instrument_id=UUID(instrument_id),
        timeframe="1h",
        as_of=AS_OF,
        stale_bars=0,
        gateway=gw,  # type: ignore[arg-type]
        asset_class=asset_class,
    )


def test_fundamental_agent_computes_graham_valuation_and_metrics() -> None:
    msg = FundamentalAgent()(_fund_ctx(_sec_payload()))
    assert msg.status is AgentStatus.OK
    assert msg.agent is AgentName.FUNDAMENTAL
    payload = FundamentalPayload.model_validate(msg.payload)
    # TTM EPS = 1.65 * 4 = 6.6; BVPS = 75e9 / 15e9 = 5 -> Graham = sqrt(22.5 * 6.6 * 5)
    expected_fv = (22.5 * 6.6 * 5.0) ** 0.5
    assert payload.valuation.fair_value is not None
    assert abs(float(payload.valuation.fair_value) - expected_fv) < 1e-3
    assert payload.valuation.margin_of_safety is not None
    assert abs(payload.valuation.margin_of_safety - (expected_fv - 200.0) / expected_fv) < 1e-3
    assert payload.growth["revenue_yoy"] is not None
    assert abs(payload.growth["revenue_yoy"] - (438e9 - 406e9) / 406e9) < 1e-4
    assert abs(payload.growth["eps_yoy"] - 0.1) < 1e-4
    assert payload.debt["debt_to_equity"] == 4.0
    assert payload.cash_flow["operating_cash_flow_ttm"] == 112e9
    assert payload.sector_rank is None
    assert msg.evidence and msg.evidence[0].kind == "filing"
    assert msg.input_refs.release_ids
    assert msg.model_ref == "sec_fundamentals:v1"


def test_macro_agent_lists_upcoming_calendar_events() -> None:
    gw = FakeGateway(_macro_releases())
    cal = _release(
        "macro_calendar",
        {"name": "FOMC meeting", "date": "2026-12-09", "impact": "high"},
        datetime(2026, 11, 1, tzinfo=UTC),
    )
    past = _release(
        "macro_calendar",
        {"name": "FOMC meeting", "date": "2026-10-28", "impact": "high"},
        datetime(2026, 10, 1, tzinfo=UTC),
    )
    gw.releases.extend([cal, past])
    msg = MacroAgent()(_ctx(gw))
    assert msg.status is AgentStatus.OK
    payload = MacroPayload.model_validate(msg.payload)
    assert [e.date for e in payload.upcoming_events] == ["2026-12-09"]
    assert payload.upcoming_events[0].impact == "high"


def test_fundamental_agent_ranks_sector_peers() -> None:
    instrument_id = "0194a0b1-0000-7000-8000-000000000101"
    own = _sec_payload()
    own["symbol"] = "AAPL"
    own["sector"] = "Technology"
    weak = _sec_payload()
    weak["symbol"] = "WEAK"
    weak["sector"] = "Technology"
    # Lower growth than AAPL -> lower score.
    for i, p in enumerate(weak["metrics"]["eps_diluted"]):
        p["val"] = 1.5 if i < 4 else 1.2
    stronger = _sec_payload()
    stronger["symbol"] = "STRONG"
    stronger["sector"] = "Technology"
    for i, p in enumerate(stronger["metrics"]["eps_diluted"]):
        p["val"] = 1.5 if i < 4 else 2.2
    for i, p in enumerate(stronger["metrics"]["revenue"]):
        p["val"] = (100e9 + i * 1e9) if i < 4 else (130e9 + i * 1e9)
    other_sector = _sec_payload()
    other_sector["symbol"] = "BANK"
    other_sector["sector"] = "Financials"
    other_sector["metrics"]["revenue"] = [
        dict(p, val=p["val"] * 3) for p in other_sector["metrics"]["revenue"]
    ]
    pub = datetime(2026, 10, 31, tzinfo=UTC)
    releases = [
        _release("sec_fundamentals", own, pub, instrument_id),
        _release("sec_fundamentals", weak, pub, "0194a0b1-0000-7000-8000-000000000102"),
        _release("sec_fundamentals", stronger, pub, "0194a0b1-0000-7000-8000-000000000103"),
        _release("sec_fundamentals", other_sector, pub, "0194a0b1-0000-7000-8000-000000000104"),
    ]
    gw = FakeGateway(releases, _bars(price=200.0))
    ctx = AgentContext(
        graph_run_id=uuid4(),
        instrument_id=UUID(instrument_id),
        timeframe="1h",
        as_of=AS_OF,
        stale_bars=0,
        gateway=gw,  # type: ignore[arg-type]
        asset_class="equity",
    )
    msg = FundamentalAgent()(ctx)
    assert msg.status is AgentStatus.OK
    payload = FundamentalPayload.model_validate(msg.payload)
    assert payload.sector_rank == 2  # STRONG is 1st, AAPL 2nd; other sector excluded


def test_fundamental_agent_degrades_for_non_equity_and_missing_data() -> None:
    msg = FundamentalAgent()(_fund_ctx(_sec_payload(), asset_class="crypto"))
    assert msg.status is AgentStatus.DEGRADED
    assert "equities only" in (msg.rationale or "")
    after = AS_OF + timedelta(days=1)
    early = FundamentalAgent()(_fund_ctx(_sec_payload(), published_at=after))
    assert early.status is AgentStatus.DEGRADED
    assert "no SEC fundamentals" in (early.rationale or "")
    sparse = FundamentalAgent()(_fund_ctx({"symbol": "AAPL", "metrics": {"equity": []}}))
    assert sparse.status is AgentStatus.DEGRADED
    assert "insufficient SEC metrics" in (sparse.rationale or "")


def test_macro_agent_uses_latest_calendar_revision_and_scheduled_time() -> None:
    gw = FakeGateway(_macro_releases())
    old = _release(
        "macro_calendar",
        {
            "event_key": "bls:US_CPI:December 2026",
            "event_code": "US_CPI",
            "name": "Consumer Price Index",
            "date": "2026-12-10",
            "scheduled_at": "2026-12-10T13:30:00+00:00",
            "impact": "high",
            "event_status": "scheduled",
            "currency": "USD",
        },
        datetime(2026, 11, 1, tzinfo=UTC),
    )
    revised = _release(
        "macro_calendar",
        {
            "event_key": "bls:US_CPI:December 2026",
            "event_code": "US_CPI",
            "name": "Consumer Price Index",
            "date": "2026-12-11",
            "scheduled_at": "2026-12-11T13:30:00+00:00",
            "impact": "high",
            "event_status": "rescheduled",
            "currency": "USD",
        },
        datetime(2026, 11, 5, tzinfo=UTC),
    )
    gw.releases.extend([old, revised])
    msg = MacroAgent()(_ctx(gw))
    assert msg.status is AgentStatus.OK
    payload = MacroPayload.model_validate(msg.payload)
    assert len(payload.upcoming_events) == 1
    event = payload.upcoming_events[0]
    assert event.date == "2026-12-11"
    assert event.event_code == "US_CPI"
    assert event.scheduled_at == datetime(2026, 12, 11, 13, 30, tzinfo=UTC)
    assert event.currency == "USD"
    assert any(e.kind == "macro_calendar" for e in msg.evidence)


def test_macro_agent_excludes_passed_events_on_current_day() -> None:
    gw = FakeGateway(_macro_releases())
    passed = _release(
        "macro_calendar",
        {
            "event_key": "passed",
            "event_code": "US_CPI",
            "name": "CPI",
            "date": AS_OF.date().isoformat(),
            "scheduled_at": (AS_OF - timedelta(minutes=5)).isoformat(),
            "impact": "high",
        },
        datetime(2026, 11, 1, tzinfo=UTC),
    )
    future = _release(
        "macro_calendar",
        {
            "event_key": "future",
            "event_code": "US_NFP",
            "name": "Employment Situation",
            "date": AS_OF.date().isoformat(),
            "scheduled_at": (AS_OF + timedelta(minutes=30)).isoformat(),
            "impact": "high",
        },
        datetime(2026, 11, 1, tzinfo=UTC),
    )
    gw.releases.extend([passed, future])
    msg = MacroAgent()(_ctx(gw))
    payload = MacroPayload.model_validate(msg.payload)
    assert [event.event_key for event in payload.upcoming_events] == ["future"]


def test_macro_agent_drops_cancelled_latest_calendar_revision() -> None:
    gw = FakeGateway(_macro_releases())
    scheduled = _release(
        "macro_calendar",
        {
            "event_key": "fed:fomc:2026-12",
            "event_code": "US_FOMC",
            "name": "FOMC meeting",
            "date": "2026-12-09",
            "impact": "high",
            "event_status": "scheduled",
        },
        datetime(2026, 11, 1, tzinfo=UTC),
    )
    cancelled = _release(
        "macro_calendar",
        {
            "event_key": "fed:fomc:2026-12",
            "event_code": "US_FOMC",
            "name": "FOMC meeting",
            "date": "2026-12-09",
            "impact": "high",
            "event_status": "cancelled",
        },
        datetime(2026, 11, 5, tzinfo=UTC),
    )
    gw.releases.extend([scheduled, cancelled])
    msg = MacroAgent()(_ctx(gw))
    payload = MacroPayload.model_validate(msg.payload)
    assert payload.upcoming_events == []

 
 
def test_macro_agent_exposes_point_in_time_actual_consensus_surprise_and_revision() -> None:
    old = _release(
        "macro_release_result",
        {
            "event_key": "bls:US_CPI:2026-10",
            "event_code": "US_CPI",
            "name": "Consumer Price Index",
            "reference_period": "2026-10",
            "currency": "USD",
            "actual": 3.2,
            "consensus": 3.1,
            "previous": 3.0,
            "unit": "percent_yoy",
            "source": "fixture",
        },
        datetime(2026, 11, 8, 13, 30, tzinfo=UTC),
    )
    revised = _release(
        "macro_release_result",
        {
            "event_key": "bls:US_CPI:2026-10",
            "event_code": "US_CPI",
            "name": "Consumer Price Index",
            "reference_period": "2026-10",
            "currency": "USD",
            "actual": 3.2,
            "consensus": 3.15,
            "previous": 3.0,
            "revised_previous": 2.9,
            "unit": "percent_yoy",
            "source": "fixture",
        },
        datetime(2026, 11, 9, 13, 30, tzinfo=UTC),
    )
    message = MacroAgent()(_ctx(FakeGateway([*_macro_releases(), old, revised])))
    payload = MacroPayload.model_validate(message.payload)
    assert len(payload.recent_releases) == 1
    result = payload.recent_releases[0]
    assert (
        result.actual,
        result.consensus,
        result.previous,
        result.revised_previous,
    ) == (3.2, 3.15, 3.0, 2.9)
    assert abs(result.surprise - 0.05) < 1e-12
    assert result.surprise_direction == "above"
    assert result.unit == "percent_yoy"
    assert result.published_at == revised.published_at
    assert any(e.note == "US_CPI" for e in message.evidence)
    assert UUID(revised.release_id) in message.input_refs.release_ids


def test_macro_release_surprise_requires_valid_actual_and_explicit_unit() -> None:
    valid = _release(
        "macro_release_result",
        {
            "event_key": "bea:US_PCE:2026-10",
            "name": "PCE Price Index",
            "reference_period": "2026-10",
            "actual": 2.8,
            "consensus": 2.9,
            "unit": "percent_yoy",
        },
        datetime(2026, 11, 9, tzinfo=UTC),
    )
    no_unit = _release(
        "macro_release_result",
        {
            "event_key": "invalid",
            "name": "Missing unit",
            "reference_period": "2026-10",
            "actual": 2.8,
            "consensus": 2.9,
        },
        datetime(2026, 11, 9, tzinfo=UTC),
    )
    no_actual = _release(
        "macro_release_result",
        {
            "event_key": "invalid-actual",
            "name": "Missing actual",
            "reference_period": "2026-10",
            "unit": "percent_yoy",
            "consensus": 2.9,
        },
        datetime(2026, 11, 9, tzinfo=UTC),
    )
    result, used = _recent_economic_releases([valid, no_unit, no_actual])
    assert len(result) == 1
    assert used == [valid]
    assert abs(result[0].surprise - (-0.1)) < 1e-12
    assert result[0].surprise_direction == "below"


def test_macro_agent_does_not_expose_future_received_economic_release() -> None:
    future = _release(
        "macro_release_result",
        {
            "event_key": "bls:US_CPI:2026-10",
            "name": "Consumer Price Index",
            "reference_period": "2026-10",
            "actual": 3.2,
            "consensus": 3.1,
            "unit": "percent_yoy",
        },
        AS_OF - timedelta(minutes=1),
        received_at=AS_OF + timedelta(minutes=1),
    )
    payload = MacroPayload.model_validate(
        MacroAgent()(_ctx(FakeGateway([*_macro_releases(), future]))).payload
    )
    assert payload.recent_releases == []
