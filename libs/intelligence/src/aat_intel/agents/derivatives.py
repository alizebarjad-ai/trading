"""Read-only derivatives context for crypto instruments."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from aat_core.config.constants import AgentName, AgentStatus
from aat_core.contracts.agent import AgentMessage, DerivativesPayload, EvidenceRef
from aat_data.gateway import DerivativeRecord

from aat_intel.agents.base import AgentContext, AgentCallable, agent_message

AGENT_VERSION = "1.0.0"
MODEL_REF = "bybit_v5_derivatives:1"

FRESHNESS_LIMITS = {
    "funding_rate": timedelta(hours=9),
    "open_interest": timedelta(hours=2),
    "long_short_account_ratio": timedelta(hours=2),
    "orderbook_depth": timedelta(minutes=2),
    "taker_flow": timedelta(minutes=20),
    "liquidation": timedelta(minutes=15),
}


def _fresh(record: DerivativeRecord | None, *, as_of: datetime) -> bool:
    return (
        record is not None
        and record.observed_at <= as_of
        and (as_of - record.observed_at) <= FRESHNESS_LIMITS[record.kind]
    )


def _float(payload: dict[str, Any], key: str) -> float | None:
    value = payload.get(key)
    if value is None:
        return None
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if result == result and abs(result) != float("inf") else None


class DerivativesAgent:
    name = AgentName.DERIVATIVES
    version = AGENT_VERSION

    def __call__(self, ctx: AgentContext) -> AgentMessage:
        if ctx.asset_class != "crypto":
            return agent_message(
                agent=self.name,
                version=self.version,
                ctx=ctx,
                status=AgentStatus.DEGRADED,
                confidence=0.0,
                horizon="intraday",
                payload={},
                rationale="Derivatives context is only configured for crypto instruments.",
            )
        if ctx.gateway is None:
            return agent_message(
                agent=self.name,
                version=self.version,
                ctx=ctx,
                status=AgentStatus.DEGRADED,
                confidence=0.0,
                horizon="intraday",
                payload={},
                rationale="Data gateway is unavailable; derivatives context cannot be read.",
            )

        category = str(ctx.params.get("derivatives_category", "linear"))
        records = ctx.gateway.get_derivative_observations(
            instrument_id=str(ctx.instrument_id),
            as_of=ctx.as_of,
            category=category,
            since=ctx.as_of - timedelta(hours=25),
            limit=1000,
        )
        latest: dict[str, DerivativeRecord] = {}
        for record in records:
            latest.setdefault(record.kind, record)

        coverage = {
            kind: _fresh(latest.get(kind), as_of=ctx.as_of)
            for kind in FRESHNESS_LIMITS
        }
        freshness = {
            kind: (
                max(0.0, (ctx.as_of - record.observed_at).total_seconds())
                if (record := latest.get(kind)) is not None
                else None
            )
            for kind in FRESHNESS_LIMITS
        }
        funding = latest.get("funding_rate") if coverage["funding_rate"] else None
        oi = latest.get("open_interest") if coverage["open_interest"] else None
        ratio = (
            latest.get("long_short_account_ratio")
            if coverage["long_short_account_ratio"]
            else None
        )
        book = latest.get("orderbook_depth") if coverage["orderbook_depth"] else None
        flow = latest.get("taker_flow") if coverage["taker_flow"] else None

        oi_records = [
            record
            for record in records
            if record.kind == "open_interest" and record.value is not None
        ]
        oi_change = None
        oi_window_hours = None
        if oi is not None and len(oi_records) >= 2:
            oldest = oi_records[-1]
            elapsed = (oi.observed_at - oldest.observed_at).total_seconds() / 3600
            if elapsed > 0 and oldest.value is not None and oldest.value > 0 and oi.value is not None:
                oi_change = (oi.value - oldest.value) / oldest.value * 100
                oi_window_hours = elapsed

        liquidation_records = [
            record
            for record in records
            if record.kind == "liquidation"
            and record.observed_at >= ctx.as_of - FRESHNESS_LIMITS["liquidation"]
        ]
        liquidation_buy = sum(
            (_float(record.payload, "size") or 0.0)
            for record in liquidation_records
            if record.payload.get("order_side") == "Buy"
        )
        liquidation_sell = sum(
            (_float(record.payload, "size") or 0.0)
            for record in liquidation_records
            if record.payload.get("order_side") == "Sell"
        )
        coverage["liquidation"] = bool(liquidation_records)
        latest_times = [record.observed_at for record in latest.values() if coverage.get(record.kind)]
        latest_observed = max(latest_times) if latest_times else None
        venue = records[0].venue if records else "bybit"

        payload = DerivativesPayload(
            venue=venue,
            category=category,
            funding_rate=funding.value if funding else None,
            open_interest=oi.value if oi else None,
            open_interest_change_pct=oi_change,
            open_interest_change_window_hours=oi_window_hours,
            long_short_account_ratio=ratio.value if ratio else None,
            orderbook_size_imbalance=(
                book.value if book else None
            ),
            orderbook_notional_imbalance=(
                _float(book.payload, "notional_imbalance") if book else None
            ),
            orderbook_spread_bps=_float(book.payload, "spread_bps") if book else None,
            taker_buy_volume=_float(flow.payload, "buy_volume") if flow else None,
            taker_sell_volume=_float(flow.payload, "sell_volume") if flow else None,
            taker_net_volume=flow.value if flow else None,
            taker_buy_sell_ratio=_float(flow.payload, "buy_sell_ratio") if flow else None,
            liquidation_buy_order_size=liquidation_buy if coverage["liquidation"] else None,
            liquidation_sell_order_size=liquidation_sell if coverage["liquidation"] else None,
            coverage=coverage,
            freshness_seconds=freshness,
            latest_observed_at=latest_observed,
            evidence_count=len(records),
            advisory_only=True,
            directional_vote=None,
        )
        evidence_records = {
            record.observation_id: record
            for record in [*latest.values(), *liquidation_records[-3:]]
        }.values()
        evidence = [
            EvidenceRef(
                kind="derivative_observation",
                ref=record.observation_id,
                published_at=record.observed_at,
                note=f"{record.kind}:{record.venue}/{record.category}",
            )
            for record in evidence_records
        ]
        available = sum(coverage.values())
        status = AgentStatus.OK if available else AgentStatus.DEGRADED
        return agent_message(
            agent=self.name,
            version=self.version,
            ctx=ctx,
            status=status,
            confidence=0.0,
            horizon="intraday",
            payload=payload.model_dump(mode="json"),
            evidence=evidence,
            rationale=(
                f"Read-only derivatives context: {available}/{len(coverage)} metrics are fresh. "
                "This agent emits no directional vote, probability, or trade instruction."
            ),
            model_ref=MODEL_REF,
        )
