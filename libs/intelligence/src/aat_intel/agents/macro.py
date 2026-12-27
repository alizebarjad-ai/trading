"""Macro agent: deterministic read of FRED series stored in `market_data.releases`.

Reads only `fred_series` releases visible at `ctx.as_of` (published_at <= as_of and
received_at <= as_of). It computes a regime bias (risk_on/risk_off/neutral), a
policy stance per central bank (Fed, ECB), key rates and the US yield-curve
spread. No LLM, no side effects; degrades when the required series are missing.

Model (`macro_fred:v1`):
  - policy stance: hawkish if the policy rate rose >= 0.25 over ~6 months,
    dovish if it fell <= -0.25, neutral otherwise
  - regime bias score: yield curve > 0.5 (+1), curve < 0 (-1), unemployment
    change > 0.3 (+1 risk_off) / < -0.3 (+1 risk_on), CPI YoY > 4% and hawkish
    Fed (-1), Fed dove (+0.5) / hawk (+0.5 risk_off)
  - bias = risk_on if score >= 1, risk_off if score <= -1, else neutral
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any
from uuid import UUID

from aat_core.config.constants import AgentName, AgentStatus
from aat_core.contracts.agent import AgentMessage, EvidenceRef, MacroEvent, MacroPayload
from aat_data.gateway import Release

from aat_intel.agents.base import AgentContext, agent_message, degraded_message

AGENT_VERSION = "1.0.0"
MODEL_REF = "macro_fred:v1"
RELEASE_KIND = "fred_series"
REQUIRED_SERIES = ("FEDFUNDS", "CPIAUCSL", "UNRATE")
REQUIRED_CURVE = ("T10Y2Y", "DGS10")


def _history(releases: list[Release]) -> dict[str, list[tuple[date, float, Release]]]:
    out: dict[str, list[tuple[date, float, Release]]] = {}
    for rel in releases:
        sid = rel.payload.get("series_id")
        day_s = rel.payload.get("observation_date")
        val = rel.payload.get("value")
        if not sid or not day_s or not isinstance(val, (int, float)):
            continue
        try:
            day = date.fromisoformat(str(day_s))
        except ValueError:
            continue
        out.setdefault(str(sid), []).append((day, float(val), rel))
    for sid in out:
        # When several vintages exist for the same observation date, keep the
        # one that was actually published/received earliest no later than as_of.
        by_day: dict[date, tuple[date, float, Release]] = {}
        for day, value, rel in out[sid]:
            prev = by_day.get(day)
            if prev is None or (rel.published_at, rel.received_at) > (
                prev[2].published_at,
                prev[2].received_at,
            ):
                by_day[day] = (day, value, rel)
        out[sid] = sorted(by_day.values(), key=lambda item: item[0])
    return out


def _latest(points: list[tuple[date, float, Release]]) -> tuple[date, float, Release] | None:
    return points[-1] if points else None


def _value_on_or_before(
    points: list[tuple[date, float, Release]], cutoff: date
) -> tuple[date, float, Release] | None:
    eligible = [p for p in points if p[0] <= cutoff]
    return eligible[-1] if eligible else None


def _stance(latest: float, prev: float | None) -> str:
    if prev is None:
        return "neutral"
    delta = latest - prev
    if delta >= 0.25:
        return "hawkish"
    if delta <= -0.25:
        return "dovish"
    return "neutral"


def _hook(fed: str, cpi_yoy: float | None) -> float:
    score = 0.0
    if fed == "hawkish":
        score -= 0.5
    elif fed == "dovish":
        score += 0.5
    if cpi_yoy is not None and cpi_yoy > 0.04 and fed != "dovish":
        score -= 0.5
    return score


def compute_macro(
    releases: list[Release],
) -> tuple[dict[str, Any], float, str, list[Release]] | str:
    """Return (payload, confidence, rationale, used_releases) or a degradation reason."""
    hist = _history(releases)
    used: list[Release] = []

    def latest_of(sid: str) -> tuple[date, float, Release] | None:
        point = _latest(hist.get(sid, []))
        if point is not None:
            used.append(point[2])
        return point

    fed = latest_of("FEDFUNDS")
    cpi = latest_of("CPIAUCSL")
    unrate = latest_of("UNRATE")
    curve = latest_of("T10Y2Y")
    if curve is None:
        curve = latest_of("DGS10")
    missing = [
        name
        for name, point in (
            ("FEDFUNDS", fed),
            ("CPIAUCSL", cpi),
            ("UNRATE", unrate),
            ("T10Y2Y/DGS10", curve),
        )
        if point is None
    ]
    if missing:
        return f"missing macro series visible at as_of: {', '.join(missing)}"

    assert fed is not None and cpi is not None and unrate is not None and curve is not None

    fed_hist = hist["FEDFUNDS"]
    fed_prev = _value_on_or_before(fed_hist, fed[0] - timedelta(days=180))
    fed_stance = _stance(fed[1], fed_prev[1] if fed_prev else None)

    policy_stance: dict[str, str] = {"fed": fed_stance}
    key_rates: dict[str, float] = {"fed_funds": round(fed[1], 4)}

    ecb_hist = hist.get("ECBDFR", [])
    ecb = _latest(ecb_hist)
    if ecb is not None:
        used.append(ecb[2])
        ecb_prev = _value_on_or_before(ecb_hist, ecb[0] - timedelta(days=180))
        policy_stance["ecb"] = _stance(ecb[1], ecb_prev[1] if ecb_prev else None)
        key_rates["ecb_rate"] = round(ecb[1], 4)

    cpi_hist = hist["CPIAUCSL"]
    cpi_prev = _value_on_or_before(cpi_hist, cpi[0] - timedelta(days=330))
    cpi_yoy = round(cpi[1] / cpi_prev[1] - 1.0, 6) if cpi_prev and cpi_prev[1] > 0 else None

    unrate_prev = _value_on_or_before(hist["UNRATE"], unrate[0] - timedelta(days=180))
    unrate_change = round(unrate[1] - unrate_prev[1], 4) if unrate_prev else None

    curve_value = round(curve[1], 4)
    key_rates["yield_curve_10y2y"] = curve_value
    us10 = latest_of("DGS10")
    us2 = latest_of("DGS2")
    if us10 is not None:
        key_rates["us_10y"] = round(us10[1], 4)
    if us2 is not None:
        key_rates["us_2y"] = round(us2[1], 4)

    score = 0.0
    if curve_value > 0.5:
        score += 1.0
    elif curve_value < 0.0:
        score -= 1.0
    if unrate_change is not None:
        if unrate_change > 0.3:
            score -= 1.0
        elif unrate_change < -0.3:
            score += 1.0
    score += _hook(fed_stance, cpi_yoy)
    bias = "risk_on" if score >= 1.0 else "risk_off" if score <= -1.0 else "neutral"

    payload: dict[str, Any] = MacroPayload(
        regime_bias=bias,
        policy_stance=policy_stance,
        key_rates=key_rates,
        upcoming_events=[],
    ).model_dump(mode="json")

    coverage = min(1.0, len({r.release_id for r in used}) / 7.0)
    confidence = round(min(0.85, 0.35 + 0.5 * coverage), 4)
    rationale = (
        f"curve={curve_value:.2f} fed={fed_stance} cpi_yoy="
        f"{'n/a' if cpi_yoy is None else f'{cpi_yoy:.3f}'} "
        f"unrate_chg={'n/a' if unrate_change is None else f'{unrate_change:.2f}'} score={score:.1f}"
    )
    return payload, confidence, rationale[:500], used


class MacroAgent:
    name = AgentName.MACRO.value
    version = AGENT_VERSION

    def __call__(self, ctx: AgentContext) -> AgentMessage:
        if ctx.gateway is None:
            return degraded_message(
                agent=AgentName.MACRO,
                version=AGENT_VERSION,
                ctx=ctx,
                reason="no data source",
                horizon="weeks",
            )
        releases = ctx.gateway.get_releases(kind=RELEASE_KIND, as_of=ctx.as_of, instrument_id=None)
        alfred_releases = ctx.gateway.get_releases(kind="alfred_series", as_of=ctx.as_of, instrument_id=None)
        releases = list(releases) + list(alfred_releases)
        if not releases:
            return degraded_message(
                agent=AgentName.MACRO,
                version=AGENT_VERSION,
                ctx=ctx,
                reason="no macro releases visible at as_of",
                horizon="weeks",
            )
        result = compute_macro(releases)
        if isinstance(result, str):
            return degraded_message(
                agent=AgentName.MACRO,
                version=AGENT_VERSION,
                ctx=ctx,
                reason=result,
                horizon="weeks",
            )
        payload, confidence, rationale, used = result
        # Upcoming scheduled events from the macro calendar (visible at as_of).
        calendar = ctx.gateway.get_releases(kind="macro_calendar", as_of=ctx.as_of, instrument_id=None)
        upcoming: list[MacroEvent] = []
        for rel in calendar:
            day = str(rel.payload.get("date") or "")
            name = str(rel.payload.get("name") or "")
            impact = str(rel.payload.get("impact") or "high")
            if not day or not name or impact not in {"high", "medium", "low"}:
                continue
            if day >= ctx.as_of.date().isoformat():
                upcoming.append(MacroEvent(date=day, name=name, impact=impact))
        upcoming.sort(key=lambda e: e.date)
        payload["upcoming_events"] = [e.model_dump(mode="json") for e in upcoming[:5]]
        evidence = [
            EvidenceRef(
                kind="macro_release",
                ref=rel.release_id,
                published_at=rel.published_at,
                note=str(rel.payload.get("series_id")),
            )
            for rel in {r.release_id: r for r in used}.values()
        ]
        return agent_message(
            agent=AgentName.MACRO,
            version=AGENT_VERSION,
            ctx=ctx,
            status=AgentStatus.OK,
            confidence=confidence,
            horizon="weeks",
            payload=payload,
            evidence=evidence,
            rationale=rationale,
            model_ref=MODEL_REF,
            release_ids=[UUID(r.release_id) for r in {x.release_id: x for x in used}.values()],
        )
