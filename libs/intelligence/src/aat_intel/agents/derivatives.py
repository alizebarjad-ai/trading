"""Bybit derivatives context agent. Evidence-only; never emits a trade direction."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from aat_core.config.constants import AgentName, AgentStatus
from aat_core.contracts.agent import AgentMessage, EvidenceRef

from aat_intel.agents.base import AgentContext, agent_message, degraded_message

AGENT_VERSION = "1.1.0"
MODEL_REF = "bybit_derivatives_context:v2"
SUPPORTED_DERIVATIVE_VENUES = {"bybit_linear", "bybit_inverse"}
ORDERBOOK_MAX_AGE_SECONDS = 300
TAKER_FLOW_MAX_AGE_SECONDS = 300
LIQUIDATION_WINDOW = timedelta(hours=1)


class DerivativesAgent:
    """Summarize already-stored, point-in-time Bybit derivatives observations."""

    name = AgentName.DERIVATIVES.value
    version = AGENT_VERSION

    def __call__(self, ctx: AgentContext) -> AgentMessage:
        if ctx.gateway is None:
            return degraded_message(
                agent=AgentName.DERIVATIVES,
                version=AGENT_VERSION,
                ctx=ctx,
                reason="no point-in-time derivatives data source",
            )
        if (ctx.asset_class or "").casefold() != "crypto" or not ctx.symbol:
            return degraded_message(
                agent=AgentName.DERIVATIVES,
                version=AGENT_VERSION,
                ctx=ctx,
                reason="derivatives context is currently supported only for identified crypto instruments",
            )
        if (ctx.venue or "").strip().casefold() not in {"bybit", "bybit_spot"}:
            return degraded_message(
                agent=AgentName.DERIVATIVES,
                version=AGENT_VERSION,
                ctx=ctx,
                reason="Bybit derivatives context requires a Bybit spot analysis venue",
            )

        candidates = [
            item
            for item in ctx.gateway.list_instruments()
            if item.symbol.strip().upper() == ctx.symbol.strip().upper()
            and item.venue.strip().casefold() in SUPPORTED_DERIVATIVE_VENUES
        ]
        if len(candidates) != 1:
            return degraded_message(
                agent=AgentName.DERIVATIVES,
                version=AGENT_VERSION,
                ctx=ctx,
                reason=(
                    "expected exactly one explicitly seeded Bybit derivative instrument "
                    f"for {ctx.symbol}; found {len(candidates)}"
                ),
            )

        instrument = candidates[0]
        observations = ctx.gateway.get_derivative_observations(
            instrument_id=instrument.instrument_id,
            venue=instrument.venue,
            as_of=ctx.as_of,
            limit=250,
        )
        latest: dict[str, Any] = {}
        for item in observations:
            latest.setdefault(item.kind, item)

        start = ctx.as_of - LIQUIDATION_WINDOW
        liquidations = ctx.gateway.get_derivative_observations(
            instrument_id=instrument.instrument_id,
            venue=instrument.venue,
            as_of=ctx.as_of,
            kind="liquidation",
            start=start,
            end=ctx.as_of,
            limit=250,
        )
        snapshot = ctx.gateway.get_order_book_snapshot(
            instrument_id=instrument.instrument_id,
            venue=instrument.venue,
            as_of=ctx.as_of,
            max_age_seconds=ORDERBOOK_MAX_AGE_SECONDS,
        )
        if not latest and not liquidations and snapshot is None:
            return degraded_message(
                agent=AgentName.DERIVATIVES,
                version=AGENT_VERSION,
                ctx=ctx,
                reason="no visible Bybit derivatives observations or fresh order-book snapshot",
            )

        def observation_payload(kind: str) -> dict[str, Any] | None:
            item = latest.get(kind)
            if item is None:
                return None
            return {
                "value": str(item.value) if item.value is not None else None,
                "unit": item.unit,
                "observed_at": item.observed_at.isoformat(),
                "received_at": item.received_at.isoformat(),
                "source": item.source,
                "source_version": item.source_version,
                "metadata": item.metadata,
            }

        liquidation_sides: dict[str, int] = {"Buy": 0, "Sell": 0}
        for item in liquidations:
            if item.side in liquidation_sides:
                liquidation_sides[item.side] += 1

        evidence: list[EvidenceRef] = []
        for kind, item in latest.items():
            evidence.append(
                EvidenceRef(
                    kind="derivatives_observation",
                    ref=item.observation_id,
                    published_at=item.observed_at,
                    note=f"{kind}; unit={item.unit}"[:200],
                )
            )
        if snapshot is not None:
            evidence.append(
                EvidenceRef(
                    kind="order_book_snapshot",
                    ref=snapshot.snapshot_id,
                    published_at=snapshot.observed_at,
                    note=f"Bybit order-book snapshot; age-limited to {ORDERBOOK_MAX_AGE_SECONDS}s",
                )
            )
        if liquidations:
            evidence.append(
                EvidenceRef(
                    kind="liquidation_window",
                    ref=f"{instrument.instrument_id}:{start.isoformat()}:{ctx.as_of.isoformat()}",
                    published_at=max(item.observed_at for item in liquidations),
                    note=f"{len(liquidations)} liquidation events in trailing 1h",
                )
            )

        taker_flow_item = latest.get("taker_flow_imbalance")
        taker_flow_age_seconds = (
            (ctx.as_of - taker_flow_item.observed_at).total_seconds()
            if taker_flow_item is not None
            else None
        )
        taker_flow_fresh = (
            taker_flow_age_seconds is not None
            and 0 <= taker_flow_age_seconds <= TAKER_FLOW_MAX_AGE_SECONDS
        )
        taker_flow_payload = (
            {
                "status": "fresh" if taker_flow_fresh else "stale",
                "value": str(taker_flow_item.value)
                if taker_flow_fresh and taker_flow_item is not None and taker_flow_item.value is not None
                else None,
                "unit": taker_flow_item.unit,
                "observed_at": taker_flow_item.observed_at.isoformat(),
                "received_at": taker_flow_item.received_at.isoformat(),
                "age_seconds": round(taker_flow_age_seconds, 3)
                if taker_flow_age_seconds is not None
                else None,
                "source": taker_flow_item.source,
                "source_version": taker_flow_item.source_version,
                "metadata": taker_flow_item.metadata,
            }
            if taker_flow_item is not None
            else {"status": "missing", "value": None}
        )
        taker_flow_coverage_item = taker_flow_item if taker_flow_fresh else None
        coverage = sum(
            value is not None
            for value in (
                observation_payload("funding_rate"),
                observation_payload("open_interest"),
                observation_payload("long_short_ratio"),
                snapshot,
                taker_flow_coverage_item,
            )
        )
        payload = {
            "instrument_id": instrument.instrument_id,
            "symbol": instrument.symbol,
            "venue": instrument.venue,
            "funding": observation_payload("funding_rate"),
            "open_interest": observation_payload("open_interest"),
            "long_short_accounts": observation_payload("long_short_ratio"),
            "taker_flow": taker_flow_payload,
            "liquidations_1h": {
                "event_count": len(liquidations),
                "position_side_counts": liquidation_sides,
                "semantics": "Bybit Buy/Sell position-side labels; not aggressor trade side",
            },
            "order_book": (
                {
                    "observed_at": snapshot.observed_at.isoformat(),
                    "received_at": snapshot.received_at.isoformat(),
                    "bid_depth_quote": str(snapshot.bid_depth_quote),
                    "ask_depth_quote": str(snapshot.ask_depth_quote),
                    "imbalance": str(snapshot.imbalance),
                    "spread_bps": str(snapshot.spread_bps) if snapshot.spread_bps is not None else None,
                    "source": snapshot.source,
                    "source_version": snapshot.source_version,
                }
                if snapshot is not None
                else None
            ),
            "coverage": coverage,
            "coverage_required": 5,
            "is_trade_signal": False,
            "execution_authority": "none",
            "semantics": {
                "visibility": "observed_at_and_received_at_must_be_at_or_before_as_of",
                "order_book": "latest immutable snapshot; rejected when older than 300 seconds",
                "liquidations": "trailing one-hour count; no inferred aggressor direction",
                "taker_flow": (
                    "latest Bybit public-trade page; side is taker side; not a fixed-time volume window; "
                    f"sample freshness limit {TAKER_FLOW_MAX_AGE_SECONDS}s"
                ),
            },
        }
        return agent_message(
            agent=AgentName.DERIVATIVES,
            version=AGENT_VERSION,
            ctx=ctx,
            status=AgentStatus.OK,
            confidence=round(coverage / 5.0, 4),
            horizon="intraday",
            payload=payload,
            evidence=evidence,
            rationale=f"Bybit derivatives evidence coverage {coverage}/5; advisory context only",
            model_ref=MODEL_REF,
        )
