from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

from aat_data.gateway import Release
from aat_intel.agents.gold_fundamentals import build_gold_fundamental_context


def _release(
    kind: str,
    metric: str,
    value: float,
    *,
    published_at: datetime,
    period_end: str = "2026-Q3",
    unit: str = "tonnes",
) -> Release:
    return Release(
        release_id=str(uuid4()),
        instrument_id=None,
        kind=kind,
        published_at=published_at,
        received_at=published_at,
        source="licensed_provider",
        source_url="https://provider.invalid/observation",
        payload={
            "metric": metric,
            "period_start": "2026-07-01",
            "period_end": period_end,
            "value": value,
            "unit": unit,
            "provider": "licensed_provider",
            "source_observation_id": f"{metric}-{period_end}",
            "methodology": "provider_reported",
        },
    )


def test_gold_fundamental_context_preserves_etf_and_supply_demand_lineage() -> None:
    published = datetime(2026, 10, 30, tzinfo=UTC)
    etf = _release(
        "gold_etf_flow",
        "global_etf_net_flow",
        42.5,
        published_at=published,
        unit="tonnes",
    )
    central_bank = _release(
        "gold_supply_demand",
        "central_bank_net_purchases",
        180.0,
        published_at=published,
    )
    context, used = build_gold_fundamental_context([etf, central_bank])
    assert context["status"] == "available"
    assert context["etf_flows"][0]["value"] == 42.5
    assert context["supply_demand"][0]["metric"] == "central_bank_net_purchases"
    assert context["is_trade_signal"] is False
    assert set(used) == {etf, central_bank}


def test_gold_fundamental_context_uses_latest_visible_revision_per_metric_period() -> None:
    old = _release(
        "gold_etf_flow",
        "global_etf_net_flow",
        12.0,
        published_at=datetime(2026, 10, 1, tzinfo=UTC),
    )
    revised = _release(
        "gold_etf_flow",
        "global_etf_net_flow",
        19.0,
        published_at=datetime(2026, 10, 5, tzinfo=UTC),
    )
    context, used = build_gold_fundamental_context([old, revised])
    assert context["etf_flows"][0]["value"] == 19.0
    assert used == [revised]


def test_gold_fundamental_context_rejects_missing_lineage_and_invalid_values() -> None:
    valid = _release(
        "gold_supply_demand",
        "mine_production",
        900.0,
        published_at=datetime(2026, 10, 1, tzinfo=UTC),
    )
    invalid_payload = dict(valid.payload)
    invalid_payload["source_observation_id"] = ""
    invalid = Release(
        release_id=str(uuid4()),
        instrument_id=None,
        kind="gold_supply_demand",
        published_at=valid.published_at,
        received_at=valid.received_at,
        source=valid.source,
        source_url=valid.source_url,
        payload=invalid_payload,
    )
    context, used = build_gold_fundamental_context([invalid])
    assert context["status"] == "unavailable"
    assert context["supply_demand"] == []
    assert used == []
