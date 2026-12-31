"""Unit tests for point-in-time economic calendar event risk context."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from aat_core.config.constants import AgentName, AgentStatus
from aat_data.gateway import Release
from aat_intel.agents.base import AgentContext
from aat_intel.agents.event_risk import EventRiskAgent, EventRiskConfig

AS_OF = datetime(2026, 12, 31, 12, 0, tzinfo=UTC)


class FakeGateway:
    def __init__(self, releases: list[Release]) -> None:
        self.releases = releases

    def get_releases(
        self,
        *,
        kind: str,
        as_of: datetime,
        instrument_id: str | None = None,
        start: datetime | None = None,
    ) -> list[Release]:
        return [
            release
            for release in self.releases
            if release.kind == kind
            and release.published_at <= as_of
            and release.received_at <= as_of
            and release.instrument_id is None
        ]


def _release(
    payload: dict[str, Any],
    *,
    published_at: datetime = AS_OF - timedelta(days=2),
    received_at: datetime = AS_OF - timedelta(days=2),
) -> Release:
    return Release(
        release_id=str(uuid4()),
        instrument_id=None,
        kind="macro_calendar",
        published_at=published_at,
        received_at=received_at,
        source="official_calendar",
        source_url="https://example.test/calendar",
        payload=payload,
    )


def _ctx(releases: list[Release], *, symbol: str = "EUR-USD", as_of: datetime = AS_OF) -> AgentContext:
    return AgentContext(
        graph_run_id=uuid4(),
        instrument_id=uuid4(),
        timeframe="1h",
        as_of=as_of,
        stale_bars=0,
        gateway=FakeGateway(releases),  # type: ignore[arg-type]
        symbol=symbol,
        asset_class="forex",
    )


def test_high_impact_exact_event_blocks_new_entries_only_inside_configured_window() -> None:
    release = _release(
        {
            "event_key": "fed:cpi:2026-12",
            "event_code": "US_CPI",
            "name": "US CPI",
            "date": "2026-12-31",
            "impact": "high",
            "currency": "USD",
            "source": "bls",
            "scheduled_at": (AS_OF + timedelta(minutes=10)).isoformat(),
            "time_precision": "minute",
            "timezone": "America/New_York",
            "event_status": "scheduled",
        }
    )
    message = EventRiskAgent()(_ctx([release]))
    assert message.agent is AgentName.EVENT_RISK
    assert message.status is AgentStatus.OK
    assert message.payload["state"] == "Blocked"
    assert message.payload["new_entries_allowed"] is False
    assert message.payload["execution_enforced"] is False
    assert message.payload["position_management"] == "no_automatic_action"
    assert message.payload["next_event"]["minutes_until"] == 10.0


def test_date_only_high_impact_event_restricts_without_fabricating_release_time() -> None:
    release = _release(
        {
            "event_key": "fed:fomc:2026-12",
            "name": "FOMC meeting",
            "date": "2026-12-31",
            "impact": "high",
            "currency": "USD",
            "scheduled_at": None,
            "time_precision": "date",
            "timezone": "America/New_York",
        }
    )
    message = EventRiskAgent()(_ctx([release], symbol="XAU-USD"))
    event = message.payload["next_event"]
    assert message.payload["state"] == "Restricted"
    assert event["scheduled_at"] is None
    assert event["minutes_until"] is None
    assert event["time_precision"] == "date"


def test_event_currency_relevance_excludes_unrelated_calendar_items() -> None:
    eur = _release(
        {
            "event_key": "ecb:rate:2026-12",
            "name": "ECB decision",
            "date": "2026-12-31",
            "impact": "high",
            "currency": "EUR",
            "scheduled_at": (AS_OF + timedelta(minutes=10)).isoformat(),
            "time_precision": "minute",
        }
    )
    usd = _release(
        {
            "event_key": "fed:cpi:2026-12",
            "name": "US CPI",
            "date": "2026-12-31",
            "impact": "high",
            "currency": "USD",
            "scheduled_at": (AS_OF + timedelta(minutes=10)).isoformat(),
            "time_precision": "minute",
        }
    )

    gbp = _release(
        {
            "event_key": "boe:rate:2026-12",
            "name": "Bank of England decision",
            "date": "2026-12-31",
            "impact": "high",
            "currency": "GBP",
            "scheduled_at": (AS_OF + timedelta(minutes=10)).isoformat(),
            "time_precision": "minute",
        }
    )
    message = EventRiskAgent()(_ctx([eur, usd, gbp], symbol="EUR-USD"))
    assert message.payload["event_count"] == 2


def test_cancelled_and_already_published_events_are_not_upcoming_risk() -> None:
    cancelled = _release(
        {
            "event_key": "fed:cpi:cancelled",
            "name": "Cancelled CPI",
            "date": "2026-12-31",
            "impact": "high",
            "currency": "USD",
            "scheduled_at": (AS_OF + timedelta(minutes=5)).isoformat(),
            "time_precision": "minute",
            "event_status": "cancelled",
        }
    )
    past = _release(
        {
            "event_key": "fed:past",
            "name": "Past release",
            "date": "2026-12-31",
            "impact": "high",
            "currency": "USD",
            "scheduled_at": (AS_OF - timedelta(minutes=5)).isoformat(),
            "time_precision": "minute",
        }
    )
    message = EventRiskAgent()(_ctx([cancelled, past]))
    assert message.payload["state"] == "Normal"
    assert message.payload["event_count"] == 0


def test_rescheduled_event_uses_only_latest_visible_revision() -> None:
    event_key = "bls:US_CPI:December 2026"
    old = _release(
        {
            "event_key": event_key,
            "event_code": "US_CPI",
            "name": "US CPI",
            "date": "2026-12-31",
            "impact": "high",
            "currency": "USD",
            "scheduled_at": (AS_OF + timedelta(minutes=10)).isoformat(),
            "time_precision": "minute",
            "event_status": "scheduled",
        },
        published_at=AS_OF - timedelta(days=2),
        received_at=AS_OF - timedelta(days=2),
    )
    revised = _release(
        {
            "event_key": event_key,
            "event_code": "US_CPI",
            "name": "US CPI",
            "date": "2026-12-31",
            "impact": "high",
            "currency": "USD",
            "scheduled_at": (AS_OF + timedelta(minutes=120)).isoformat(),
            "time_precision": "minute",
            "event_status": "rescheduled",
        },
        published_at=AS_OF - timedelta(days=1),
        received_at=AS_OF - timedelta(days=1),
    )

    message = EventRiskAgent()(_ctx([old, revised]))

    assert message.payload["state"] == "Caution"
    assert message.payload["event_count"] == 1
    assert message.payload["next_event"]["minutes_until"] == 120.0
    assert [item.ref for item in message.evidence] == [event_key]
    assert message.input_refs.release_ids == [UUID(revised.release_id)]


def test_calendar_visibility_requires_both_publication_and_receipt_before_as_of() -> None:
    future_received = _release(
        {
            "event_key": "fed:future-received",
            "name": "Not yet known calendar entry",
            "date": "2026-12-31",
            "impact": "high",
            "currency": "USD",
            "scheduled_at": (AS_OF + timedelta(minutes=5)).isoformat(),
            "time_precision": "minute",
        },
        received_at=AS_OF + timedelta(seconds=1),
    )
    message = EventRiskAgent()(_ctx([future_received]))
    assert message.status is AgentStatus.DEGRADED
    assert "no point-in-time" in (message.rationale or "")


def test_missing_calendar_is_degraded_not_assumed_safe() -> None:
    message = EventRiskAgent()(_ctx([]))
    assert message.status is AgentStatus.DEGRADED
    assert message.payload == {}


def test_medium_event_uses_caution_and_restricted_thresholds() -> None:
    release = _release(
        {
            "event_key": "bls:ppi:2026-12",
            "name": "US PPI",
            "date": "2026-12-31",
            "impact": "medium",
            "currency": "USD",
            "scheduled_at": (AS_OF + timedelta(minutes=30)).isoformat(),
            "time_precision": "minute",
        }
    )
    message = EventRiskAgent()(_ctx([release]))
    assert message.payload["state"] == "Caution"


def test_event_risk_config_rejects_misordered_windows() -> None:
    try:
        EventRiskConfig(high_block_minutes=60, high_restricted_minutes=30)
    except ValueError as exc:
        assert "ordered" in str(exc)
    else:
        raise AssertionError("misordered windows should fail")
