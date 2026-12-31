"""Point-in-time economic-calendar risk context; advisory only, never an order action."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from aat_core.config.constants import AgentName, AgentStatus
from aat_core.contracts.agent import AgentMessage, EvidenceRef
from aat_data.gateway import Release

from aat_intel.agents.base import AgentContext, agent_message, degraded_message

AGENT_VERSION = "1.1.0"
MODEL_REF = "official_macro_calendar:event_risk:v2"
RELEASE_KIND = "macro_calendar"
CURRENCY_BY_COUNTRY = {
    "US": "USD",
    "EA": "EUR",
    "EU": "EUR",
    "GB": "GBP",
    "UK": "GBP",
    "JP": "JPY",
    "CA": "CAD",
    "AU": "AUD",
    "CH": "CHF",
    "NZ": "NZD",
}


@dataclass(frozen=True)
class EventRiskConfig:
    """Provisional advisory windows; execution policy requires separate approval."""

    lookahead_hours: int = 24
    high_block_minutes: int = 15
    high_restricted_minutes: int = 60
    high_caution_minutes: int = 180
    medium_restricted_minutes: int = 15
    medium_caution_minutes: int = 60
    low_caution_minutes: int = 15

    def __post_init__(self) -> None:
        values = (
            self.lookahead_hours,
            self.high_block_minutes,
            self.high_restricted_minutes,
            self.high_caution_minutes,
            self.medium_restricted_minutes,
            self.medium_caution_minutes,
            self.low_caution_minutes,
        )
        if any(value < 0 for value in values) or self.lookahead_hours == 0:
            raise ValueError("event-risk windows must be non-negative and lookahead must be positive")
        if not (
            self.high_block_minutes <= self.high_restricted_minutes <= self.high_caution_minutes
            and self.medium_restricted_minutes <= self.medium_caution_minutes
        ):
            raise ValueError("event-risk windows must be ordered from strict to broad")


_STATE_RANK = {"Normal": 0, "Caution": 1, "Restricted": 2, "Blocked": 3}


def _currency(event: dict[str, Any]) -> str | None:
    raw = event.get("currency")
    if isinstance(raw, str) and raw.strip():
        return raw.strip().upper()
    country = event.get("country")
    return CURRENCY_BY_COUNTRY.get(str(country).upper()) if country else None


def _is_relevant(event: dict[str, Any], ctx: AgentContext) -> bool:
    currency = _currency(event)
    if currency is None:
        return False
    if not ctx.symbol:
        return True
    components = {part.upper() for part in ctx.symbol.replace("/", "-").split("-")}
    return currency in components


def _parse_aware(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    else:
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None
    return parsed.astimezone(UTC)


def _event_day(event: dict[str, Any]) -> tuple[date | None, str | None]:
    raw_day = event.get("date")
    if not isinstance(raw_day, str):
        return None, None
    try:
        day = date.fromisoformat(raw_day[:10])
    except ValueError:
        return None, None
    timezone = event.get("timezone")
    if isinstance(timezone, str) and timezone:
        try:
            ZoneInfo(timezone)
        except ZoneInfoNotFoundError:
            return None, None
        return day, timezone
    return day, "UTC"


def _exact_state(impact: str, minutes: float, cfg: EventRiskConfig) -> str:
    if impact == "high":
        if minutes <= cfg.high_block_minutes:
            return "Blocked"
        if minutes <= cfg.high_restricted_minutes:
            return "Restricted"
        if minutes <= cfg.high_caution_minutes:
            return "Caution"
    elif impact == "medium":
        if minutes <= cfg.medium_restricted_minutes:
            return "Restricted"
        if minutes <= cfg.medium_caution_minutes:
            return "Caution"
    elif impact == "low" and minutes <= cfg.low_caution_minutes:
        return "Caution"
    return "Normal"


def _date_only_state(impact: str, days_until: int) -> str:
    # Date-only schedules never imply an exact release time or an automatic block.
    if days_until == 0:
        return "Restricted" if impact == "high" else "Caution"
    return "Caution" if impact == "high" and days_until == 1 else "Normal"


def _revision_key(release: Release) -> str:
    """Return a stable identity shared by schedule revisions of one event."""
    payload = release.payload
    event_key = payload.get("event_key")
    if isinstance(event_key, str) and event_key.strip():
        return event_key.strip()
    event_code = str(payload.get("event_code") or "").strip()
    reference_period = str(payload.get("reference_period") or "").strip()
    if event_code and reference_period:
        return f"{release.source}:{event_code}:{reference_period.casefold()}"
    name = str(payload.get("name") or "").strip().casefold()
    day = str(payload.get("date") or "").strip()[:10]
    return f"{release.source}:{event_code or name}:{day}"


def _latest_revisions(releases: list[Release]) -> list[Release]:
    """Collapse visible calendar snapshots to the latest known revision per event."""
    latest: dict[str, Release] = {}
    for release in releases:
        key = _revision_key(release)
        current = latest.get(key)
        if current is None or (release.published_at, release.received_at) > (
            current.published_at,
            current.received_at,
        ):
            latest[key] = release
    return sorted(
        latest.values(),
        key=lambda release: (_revision_key(release), release.published_at, release.received_at),
    )


def _visible_event(release: Release, ctx: AgentContext, cfg: EventRiskConfig) -> dict[str, Any] | None:
    event = release.payload
    if str(event.get("event_status", "scheduled")).casefold() in {"cancelled", "canceled"}:
        return None
    if not _is_relevant(event, ctx):
        return None
    impact = str(event.get("impact", "low")).casefold()
    if impact not in {"high", "medium", "low"}:
        impact = "low"
    now = ctx.as_of.astimezone(UTC)
    precision = str(event.get("time_precision") or "").casefold()
    scheduled = _parse_aware(event.get("scheduled_at"))
    if scheduled is not None and precision not in {"date", "day", "all_day"}:
        minutes = (scheduled - now).total_seconds() / 60.0
        if minutes < 0 or minutes > cfg.lookahead_hours * 60:
            return None
        state = _exact_state(impact, minutes, cfg)
        day, _ = _event_day(event)
        return {
            "event_key": event.get("event_key"),
            "event_code": event.get("event_code"),
            "name": event.get("name"),
            "impact": impact,
            "currency": _currency(event),
            "source": event.get("source") or release.source,
            "source_url": event.get("source_url") or release.source_url,
            "scheduled_at": scheduled.isoformat(),
            "time_precision": precision or "timestamp",
            "minutes_until": round(minutes, 2),
            "days_until": (day - now.date()).days if day else None,
            "state": state,
            "published_at": release.published_at.isoformat(),
            "received_at": release.received_at.isoformat(),
        }

    day, timezone = _event_day(event)
    if day is None or timezone is None:
        return None
    try:
        local_today = now.astimezone(ZoneInfo(timezone)).date()
    except ZoneInfoNotFoundError:
        return None
    days_until = (day - local_today).days
    if days_until < 0 or days_until > 1:
        return None
    state = _date_only_state(impact, days_until)
    return {
        "event_key": event.get("event_key"),
        "event_code": event.get("event_code"),
        "name": event.get("name"),
        "impact": impact,
        "currency": _currency(event),
        "source": event.get("source") or release.source,
        "source_url": event.get("source_url") or release.source_url,
        "scheduled_at": None,
        "time_precision": precision or "date",
        "minutes_until": None,
        "days_until": days_until,
        "state": state,
        "published_at": release.published_at.isoformat(),
        "received_at": release.received_at.isoformat(),
    }


class EventRiskAgent:
    """Classify upcoming official macro events; output is context, not execution control."""

    name = AgentName.EVENT_RISK.value
    version = AGENT_VERSION

    def __init__(self, config: EventRiskConfig | None = None) -> None:
        self.config = config or EventRiskConfig()

    def __call__(self, ctx: AgentContext) -> AgentMessage:
        if ctx.gateway is None:
            return degraded_message(
                agent=AgentName.EVENT_RISK,
                version=AGENT_VERSION,
                ctx=ctx,
                reason="no point-in-time calendar data source",
            )
        releases = ctx.gateway.get_releases(kind=RELEASE_KIND, as_of=ctx.as_of)
        if not releases:
            return degraded_message(
                agent=AgentName.EVENT_RISK,
                version=AGENT_VERSION,
                ctx=ctx,
                reason="no point-in-time macro calendar releases visible at as_of",
            )

        # Old schedule snapshots must not remain active after a reschedule or cancellation.
        latest_releases = _latest_revisions(releases)
        visible = [
            (release, item)
            for release in latest_releases
            if (item := _visible_event(release, ctx, self.config)) is not None
        ]
        events = [item for _, item in visible]
        events.sort(
            key=lambda item: (
                item["minutes_until"]
                if item["minutes_until"] is not None
                else float(item["days_until"] or 0) * 1440.0,
                str(item.get("event_key") or ""),
            )
        )
        state = max(
            (str(event["state"]) for event in events),
            key=lambda value: _STATE_RANK[value],
            default="Normal",
        )
        release_ids: list[UUID] = []
        evidence = []
        for release, event in visible:
            try:
                release_ids.append(UUID(release.release_id))
            except ValueError:
                continue
            evidence.append(
                EvidenceRef(
                    kind="macro_calendar",
                    ref=str(event.get("event_key") or release.release_id),
                    published_at=release.published_at,
                    note=str(release.payload.get("source") or release.source)[:200],
                )
            )
        payload = {
            "policy_version": MODEL_REF,
            "state": state,
            "new_entries_allowed": state != "Blocked",
            "execution_enforced": False,
            "lookahead_hours": self.config.lookahead_hours,
            "event_count": len(events),
            "relevant_events": events[:20],
            "next_event": events[0] if events else None,
            "position_management": "no_automatic_action",
            "semantics": {
                "scheduled_timestamp": "exact source timestamp when available",
                "date_only_event": "calendar-day caution/restriction; never invent an intraday time",
                "visibility": "published_at_and_received_at_must_be_at_or_before_as_of",
            },
        }
        return agent_message(
            agent=AgentName.EVENT_RISK,
            version=AGENT_VERSION,
            ctx=ctx,
            status=AgentStatus.OK,
            confidence=0.6 if events else 0.5,
            horizon="intraday",
            payload=payload,
            evidence=evidence,
            rationale=f"{state}: {len(events)} relevant official events in the next {self.config.lookahead_hours}h",
            model_ref=MODEL_REF,
            release_ids=release_ids,
        )
