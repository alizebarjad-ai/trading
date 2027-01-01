"""Point-in-time, provider-neutral gold ETF and physical supply/demand context.

The module consumes normalized persisted releases only. It never fetches data,
converts units, estimates missing values, or turns raw flows into a trade signal.
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from datetime import timezone
from typing import Any

from aat_data.gateway import Release


def _valid_timestamp(value: Any) -> bool:
    return value.tzinfo is not None and value.utcoffset() is not None


def _normalize(releases: Iterable[Release], expected_kind: str) -> list[dict[str, Any]]:
    latest: dict[tuple[str, str], tuple[tuple[Any, Any, str], dict[str, Any], Release]] = {}
    for release in releases:
        if release.kind != expected_kind:
            continue
        payload = release.payload
        metric = str(payload.get("metric") or "").strip()
        period_start = str(payload.get("period_start") or "").strip()
        period_end = str(payload.get("period_end") or "").strip()
        unit = str(payload.get("unit") or "").strip()
        provider = str(payload.get("provider") or release.source or "").strip()
        observation_id = str(payload.get("source_observation_id") or "").strip()
        methodology = str(payload.get("methodology") or "").strip()
        value = payload.get("value")
        if (
            not metric
            or not period_start
            or not period_end
            or not unit
            or not provider
            or not observation_id
            or not methodology
            or isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(float(value))
            or not _valid_timestamp(release.published_at)
            or not _valid_timestamp(release.received_at)
        ):
            continue
        normalized = {
            "metric": metric,
            "period_start": period_start,
            "period_end": period_end,
            "value": float(value),
            "unit": unit,
            "provider": provider,
            "source_observation_id": observation_id,
            "methodology": methodology,
            "revision_id": str(payload.get("revision_id") or "") or None,
            "published_at": release.published_at.astimezone(timezone.utc).isoformat(),
            "received_at": release.received_at.astimezone(timezone.utc).isoformat(),
            "source": release.source,
            "source_url": release.source_url,
            "release_id": release.release_id,
        }
        key = (metric, period_end)
        rank = (release.published_at, release.received_at, release.release_id)
        current = latest.get(key)
        if current is None or rank > current[0]:
            latest[key] = (rank, normalized, release)
    selected = sorted(latest.values(), key=lambda item: (item[1]["period_end"], item[1]["metric"]))
    return [item[1] for item in selected]


def build_gold_fundamental_context(releases: list[Release]) -> tuple[dict[str, Any], list[Release]]:
    """Return normalized ETF and physical-market observations plus exact lineage."""
    etf = _normalize(releases, "gold_etf_flow")
    supply = _normalize(releases, "gold_supply_demand")
    selected_ids = {
        row["release_id"] for row in [*etf, *supply]
    }
    used = [release for release in releases if release.release_id in selected_ids]
    return (
        {
            "etf_flows": etf,
            "supply_demand": supply,
            "coverage": {
                "etf_metrics": len(etf),
                "supply_demand_metrics": len(supply),
            },
            "status": "available" if etf or supply else "unavailable",
            "limitations": [
                "No provider is implied to be connected; only persisted, configured observations appear.",
                "Values retain provider units and methodology and are not aggregated across incompatible units.",
                "Missing, malformed or non-finite observations are omitted rather than imputed.",
                "ETF flows and physical supply/demand are context evidence, not directional signals.",
            ],
            "is_trade_signal": False,
        },
        used,
    )
