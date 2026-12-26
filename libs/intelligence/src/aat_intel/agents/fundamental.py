"""Fundamental agent: deterministic read of SEC XBRL facts for US equities.

Reads the newest `sec_fundamentals` release visible at `ctx.as_of` for the
instrument. US equities only: other asset classes degrade with a clear reason.
Computes TTM revenue growth, TTM diluted EPS, book value per share, the Graham
number as fair value, margin of safety versus the last close, liabilities,
debt-to-equity and operating cash flow. A metric missing from the filing is
null; nothing is fabricated. `sector_rank` stays null until peer data exists.
"""

from __future__ import annotations

import math
from datetime import date
from decimal import Decimal
from typing import Any
from uuid import UUID

from aat_core.config.constants import AgentName, AgentStatus
from aat_core.contracts.agent import (
    AgentMessage,
    EvidenceRef,
    FundamentalPayload,
    ValuationInfo,
)

from aat_intel.agents.base import AgentContext, agent_message, degraded_message, load_bars

AGENT_VERSION = "1.0.0"
MODEL_REF = "sec_fundamentals:v1"
RELEASE_KIND = "sec_fundamentals"
MIN_METRICS = 3


def _r(value: float | None, digits: int = 6) -> float | None:
    return None if value is None else round(value, digits)


def _points(metrics: dict[str, Any], name: str) -> list[dict[str, Any]]:
    raw = metrics.get(name) or []
    pts = [p for p in raw if isinstance(p, dict) and isinstance(p.get("val"), (int, float))]
    pts.sort(key=lambda p: (str(p.get("end") or ""), str(p.get("filed") or "")))
    return pts


def _span_days(p: dict[str, Any]) -> int | None:
    start, end = p.get("start"), p.get("end")
    if not start or not end:
        return None
    try:
        return (date.fromisoformat(str(end)) - date.fromisoformat(str(start))).days
    except ValueError:
        return None


def _latest_instant(pts: list[dict[str, Any]]) -> dict[str, Any] | None:
    instants = [p for p in pts if p.get("start") in (None, "")]
    return instants[-1] if instants else None


def _annual(pts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = [p for p in pts if (_span_days(p) or 0) >= 300]
    dedup: dict[str, dict[str, Any]] = {}
    for p in out:
        dedup[str(p["end"])] = p  # newest filed wins
    return [dedup[k] for k in sorted(dedup)]


def _quarterly(pts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = [p for p in pts if 60 <= (_span_days(p) or 0) <= 120]
    dedup: dict[str, dict[str, Any]] = {}
    for p in out:
        dedup[str(p["end"])] = p
    return [dedup[k] for k in sorted(dedup)]


def _ttm(pts: list[dict[str, Any]]) -> tuple[float | None, float | None]:
    """Return (latest value, previous-year value).

    Uses TTM sums of 4 quarters only when two full years of quarters exist (8
    points). Otherwise falls back to the two latest annual values from 10-K
    filings, because Q4 is often reported only inside the annual filing.
    """
    quarters = _quarterly(pts)
    if len(quarters) >= 8:
        latest = sum(float(p["val"]) for p in quarters[-4:])
        prev = sum(float(p["val"]) for p in quarters[-8:-4])
        return latest, prev
    annual = _annual(pts)
    if annual:
        latest_a = float(annual[-1]["val"])
        prev_a: float | None = float(annual[-2]["val"]) if len(annual) >= 2 else None
        return latest_a, prev_a
    if len(quarters) >= 4:
        return sum(float(p["val"]) for p in quarters[-4:]), None
    return None, None


def _yoy(latest: float | None, prev: float | None) -> float | None:
    if latest is None or prev is None or prev == 0:
        return None
    return (latest - prev) / abs(prev)


def _peer_score(payload: dict[str, Any]) -> float | None:
    """Composite fundamental score for sector ranking (growth positive, leverage negative)."""
    result = compute_fundamentals(payload, None)
    if isinstance(result, str):
        return None
    data = result[0]
    revenue_yoy = data["growth"].get("revenue_yoy")
    eps_yoy = data["growth"].get("eps_yoy")
    debt_to_equity = data["debt"].get("debt_to_equity")
    if revenue_yoy is None and eps_yoy is None:
        return None
    return 0.4 * float(revenue_yoy or 0.0) + 0.4 * float(eps_yoy or 0.0) - 0.2 * float(debt_to_equity or 0.0)


def _sector_rank(gateway: Any, ctx: AgentContext, latest_payload: dict[str, Any]) -> int | None:
    """Rank among synced peers in the same sector by `_peer_score` (1 = best)."""
    sector = latest_payload.get("sector")
    if not sector or gateway is None:
        return None
    peers = [r for r in gateway.get_latest_releases(kind=RELEASE_KIND, as_of=ctx.as_of)]
    same_sector: dict[str, float] = {}
    for rel in peers:
        if rel.payload.get("sector") != sector:
            continue
        score = _peer_score(rel.payload)
        if score is None:
            continue
        key = str(rel.payload.get("symbol") or rel.instrument_id)
        same_sector[key] = score
    own_symbol = latest_payload.get("symbol")
    own_key = str(own_symbol or ctx.instrument_id)
    if own_key not in same_sector or len(same_sector) < 2:
        return None
    own_score = same_sector[own_key]
    return 1 + sum(1 for s in same_sector.values() if s > own_score)


def compute_fundamentals(
    payload: dict[str, Any], price: Decimal | None
) -> tuple[dict[str, Any], float, str] | str:
    metrics: dict[str, Any] = payload.get("metrics") or {}
    if len(metrics) < MIN_METRICS:
        return f"insufficient SEC metrics: {len(metrics)} (need {MIN_METRICS})"

    revenue_ttm, revenue_prev = _ttm(_points(metrics, "revenue"))
    eps_ttm, eps_prev = _ttm(_points(metrics, "eps_diluted"))
    ocf_ttm, _ = _ttm(_points(metrics, "operating_cash_flow"))
    equity_pt = _latest_instant(_points(metrics, "equity"))
    liabilities_pt = _latest_instant(_points(metrics, "liabilities"))
    shares_pt = _latest_instant(_points(metrics, "shares_outstanding"))

    equity = float(equity_pt["val"]) if equity_pt else None
    liabilities = float(liabilities_pt["val"]) if liabilities_pt else None
    shares = float(shares_pt["val"]) if shares_pt and float(shares_pt["val"]) > 0 else None
    bvps = equity / shares if equity is not None and shares else None

    fair_value: float | None = None
    if eps_ttm is not None and eps_ttm > 0 and bvps is not None and bvps > 0:
        fair_value = math.sqrt(22.5 * eps_ttm * bvps)
    margin: float | None = None
    if fair_value is not None and fair_value > 0 and price is not None:
        margin = (fair_value - float(price)) / fair_value

    revenue_yoy = _yoy(revenue_ttm, revenue_prev)
    eps_yoy = _yoy(eps_ttm, eps_prev)
    debt_to_equity = (
        liabilities / equity if liabilities is not None and equity is not None and equity > 0 else None
    )

    result_payload: dict[str, Any] = FundamentalPayload(
        valuation=ValuationInfo(
            fair_value=None if fair_value is None else Decimal(str(round(fair_value, 4))),
            margin_of_safety=_r(margin, 4),
        ),
        growth={"revenue_yoy": _r(revenue_yoy, 4), "eps_yoy": _r(eps_yoy, 4)},
        debt={
            "total_liabilities": _r(liabilities, 2),
            "equity": _r(equity, 2),
            "debt_to_equity": _r(debt_to_equity, 4),
        },
        cash_flow={"operating_cash_flow_ttm": _r(ocf_ttm, 2)},
        sector_rank=None,
    ).model_dump(mode="json")

    present = sum(
        value is not None for value in (eps_ttm, bvps, revenue_yoy, liabilities, ocf_ttm, fair_value)
    )
    coverage = present / 6.0
    confidence = round(min(0.9, 0.25 + 0.65 * coverage), 4)
    rationale = (
        f"eps_ttm={'n/a' if eps_ttm is None else f'{eps_ttm:.2f}'} "
        f"rev_yoy={'n/a' if revenue_yoy is None else f'{revenue_yoy:.3f}'} "
        f"bvps={'n/a' if bvps is None else f'{bvps:.2f}'} "
        f"fair_value={'n/a' if fair_value is None else f'{fair_value:.2f}'} "
        f"sector_rank=n/a"
    )
    return result_payload, confidence, rationale[:500]


class FundamentalAgent:
    name = AgentName.FUNDAMENTAL.value
    version = AGENT_VERSION

    def __call__(self, ctx: AgentContext) -> AgentMessage:
        if ctx.asset_class != "equity":
            return degraded_message(
                agent=AgentName.FUNDAMENTAL,
                version=AGENT_VERSION,
                ctx=ctx,
                reason=f"fundamental analysis is available for equities only (asset_class={ctx.asset_class})",
                horizon="months",
            )
        if ctx.gateway is None:
            return degraded_message(
                agent=AgentName.FUNDAMENTAL,
                version=AGENT_VERSION,
                ctx=ctx,
                reason="no data source",
                horizon="months",
            )
        releases = ctx.gateway.get_releases(
            kind=RELEASE_KIND, as_of=ctx.as_of, instrument_id=str(ctx.instrument_id)
        )
        if not releases:
            return degraded_message(
                agent=AgentName.FUNDAMENTAL,
                version=AGENT_VERSION,
                ctx=ctx,
                reason="no SEC fundamentals visible at as_of",
                horizon="months",
            )
        latest = releases[-1]
        bars = load_bars(ctx, count=5)
        price = bars[-1].close if bars else None
        result = compute_fundamentals(latest.payload, price)
        if isinstance(result, str):
            return degraded_message(
                agent=AgentName.FUNDAMENTAL,
                version=AGENT_VERSION,
                ctx=ctx,
                reason=result,
                horizon="months",
            )
        payload, confidence, rationale = result

        rank = _sector_rank(ctx.gateway, ctx, latest.payload)
        if rank is not None:
            payload["sector_rank"] = rank
            rationale = f"{rationale} sector_rank={rank}"[:500]
        age_days = (ctx.as_of - latest.published_at).days
        if age_days > 200:
            confidence = round(max(0.05, confidence * 0.6), 4)
        filed = latest.payload.get("latest_filed")
        evidence = [
            EvidenceRef(
                kind="filing",
                ref=latest.release_id,
                published_at=latest.published_at,
                note=f"SEC companyfacts {latest.payload.get('symbol')}, filed {filed}"[:200],
            )
        ]
        return agent_message(
            agent=AgentName.FUNDAMENTAL,
            version=AGENT_VERSION,
            ctx=ctx,
            status=AgentStatus.OK,
            confidence=confidence,
            horizon="months",
            payload=payload,
            evidence=evidence,
            rationale=rationale,
            model_ref=MODEL_REF,
            release_ids=[UUID(latest.release_id)],
        )
