"""LangGraph analysis graph (docs/04 §4).

  data_freshness_check ──► fan-out(technical_agent, market_regime_agent)
                        ──► chief_intelligence_agent (fan-in) ──► END

Stale data fails the run (no analysis). Degraded agents do not produce signals;
the chief message is then marked degraded and carries no direction. The chief
emits numeric directional probabilities only from the trained direction model;
technical and regime labels remain explanatory context.

Order execution is not a graph node: the graph only emits messages/events.
Checkpoints go to the checkpointer passed to `build_graph` (PostgreSQL in
production runs, in-memory in unit tests).
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import replace
from typing import Annotated, Any, TypedDict, cast
from uuid import uuid4

from aat_core.config.constants import (
    MAX_BAR_STALENESS_BARS,
    AgentName,
    AgentStatus,
)
from aat_core.contracts.agent import AgentMessage, DirectionalProbabilities, InputRefs
from aat_core.contracts.common import utc_now
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph

from aat_intel.agents.base import AgentCallable, AgentContext

CHIEF_AGENT_VERSION = "0.4.0"


def _merge_messages(
    left: dict[str, AgentMessage] | None, right: dict[str, AgentMessage] | None
) -> dict[str, AgentMessage]:
    merged: dict[str, AgentMessage] = dict(left or {})
    merged.update(right or {})
    return merged


def _merge_latencies(left: dict[str, int] | None, right: dict[str, int] | None) -> dict[str, int]:
    merged: dict[str, int] = dict(left or {})
    merged.update(right or {})
    return merged


class GraphState(TypedDict, total=False):
    graph_run_id: str
    instrument_id: str
    as_of: str
    timeframe: str
    stale_bars: int | None
    messages: Annotated[dict[str, AgentMessage], _merge_messages]
    latencies: Annotated[dict[str, int], _merge_latencies]
    status: str
    error: str | None
    chief_message: AgentMessage | None


class AnalysisGraph:
    """Compiled graph for one analysis run context. Build with `build_graph`."""

    def __init__(self, compiled: Any) -> None:
        self._compiled = compiled

    def invoke(self, initial: dict[str, Any], *, thread_id: str) -> GraphState:
        config = {"configurable": {"thread_id": thread_id}}
        return cast(GraphState, self._compiled.invoke(initial, config=config))

    def get_state(self, *, thread_id: str) -> GraphState | None:
        """Read the last checkpointed state of a thread (proves checkpoints persist)."""
        config = {"configurable": {"thread_id": thread_id}}
        snapshot = self._compiled.get_state(config)
        values = getattr(snapshot, "values", None)
        return cast(GraphState | None, values) if values else None


def _technical_regime_context(results: dict[str, AgentMessage]) -> dict[str, Any] | None:
    """Expose technical/regime observations without converting heuristics into probabilities."""
    tech = results.get(AgentName.TECHNICAL.value)
    regime = results.get(AgentName.MARKET_REGIME.value)
    if tech is None or regime is None:
        return None
    if tech.status is not AgentStatus.OK or regime.status is not AgentStatus.OK:
        return None
    trend = str(tech.payload.get("trend_direction", ""))
    regime_name = str(regime.payload.get("regime", ""))
    if trend not in {"up", "down", "sideways"} or not regime_name:
        return None
    regime_bias = {"bull": "up", "bear": "down"}.get(regime_name)
    conflict = (
        {"technical": trend, "regime": regime_name}
        if regime_bias is not None and trend in {"up", "down"} and trend != regime_bias
        else None
    )
    return {
        "trend_direction": trend,
        "regime": regime_name,
        "regime_model_ref": regime.payload.get("model_ref"),
        "conflict": conflict,
        "directional_probability_contribution": False,
    }


def _vote(results: dict[str, AgentMessage]) -> dict[str, Any] | None:
    """Use only the trained/calibrated direction model for numeric probabilities.

    Technical and regime agents remain explanatory context. Their categorical
    labels and confidence scores are not probabilities and must never be blended
    through hand-authored lookup tables into an execution-relevant vote.
    """
    model = results.get(AgentName.DIRECTION_MODEL.value)
    if (
        model is None
        or model.status is not AgentStatus.OK
        or not isinstance(model.model_ref, str)
        or not model.model_ref.strip()
    ):
        return None
    try:
        vote = DirectionalProbabilities.model_validate(
            {
                "direction": model.payload["direction"],
                "probability_up": model.payload["probability_up"],
                "probability_down": model.payload["probability_down"],
                "probability_flat": model.payload["probability_flat"],
                "confidence": model.payload["confidence"],
            }
        )
    except Exception:
        return None

    conflicts: list[dict[str, str]] = []
    context = _technical_regime_context(results)
    if context is not None:
        model_direction = vote.direction
        trend = context["trend_direction"]
        if trend in {"up", "down"} and trend != model_direction:
            conflicts.append({"direction_model": model_direction, "technical": trend})
        regime_bias = {"bull": "up", "bear": "down"}.get(context["regime"])
        if regime_bias is not None and regime_bias != model_direction:
            conflicts.append({"direction_model": model_direction, "regime": context["regime"]})

    return {
        **vote.model_dump(mode="json"),
        "summary": vote.model_dump(mode="json"),
        "conflicts": conflicts,
        "regime": context["regime"] if context is not None else None,
        "technical_context": context,
        "model_ref": model.model_ref,
        "sources": ["direction_model"],
        "probability_status": "calibrated_model_output",
        "probability_confidence": vote.confidence,
        "decision_confidence": vote.confidence,
    }


def _chief_message(
    ctx: AgentContext, agents: list[AgentCallable], results: dict[str, AgentMessage]
) -> AgentMessage:
    degraded = sorted(name for name, msg in results.items() if msg.status is not AgentStatus.OK)
    failed = sorted(name for name, msg in results.items() if msg.status is AgentStatus.FAILED)
    # The vote needs technical + regime. Auxiliary agents (correlation) add context;
    # if one of them is degraded the chief keeps the vote but flags the run as degraded.
    vote = _vote(results) if results else None

    if vote is not None:
        payload = {**vote, "degraded_agents": degraded}
    else:
        payload = {
            "direction": None,
            "degraded_agents": degraded,
            "probability_status": "unavailable_no_valid_calibrated_direction_model",
            "technical_context": _technical_regime_context(results),
        }
    corr = results.get(AgentName.CORRELATION.value)
    if corr is not None and corr.status is AgentStatus.OK:
        symbols = corr.payload.get("instrument_symbols", {})
        venues = corr.payload.get("instrument_venues", {})
        instrument_ids = corr.payload.get("instrument_ids", {})

        def pair_identity(key: str, side: str) -> dict[str, Any]:
            return {
                side: symbols.get(key, key),
                f"{side}_venue": venues.get(key),
                f"{side}_instrument_id": instrument_ids.get(key),
            }

        top_pairs = []
        for pair in corr.payload.get("top_pairs", [])[:1]:
            top_pairs.append(
                {
                    **pair_identity(str(pair["a"]), "a"),
                    **pair_identity(str(pair["b"]), "b"),
                    "correlation": pair["correlation"],
                }
            )
        change_alerts = []
        for alert in corr.payload.get("change_alerts", []):
            change_alerts.append(
                {
                    **pair_identity(str(alert["a"]), "a"),
                    **pair_identity(str(alert["b"]), "b"),
                    "short_correlation": alert["short_correlation"],
                    "long_correlation": alert["long_correlation"],
                    "delta": alert["delta"],
                }
            )
        payload["correlation"] = {
            "matrix_ref": corr.payload.get("matrix_ref"),
            "regime_conditioned": corr.payload.get("regime_conditioned"),
            "top_pairs": top_pairs,
            "change_alerts": change_alerts,
            "cross_market": corr.payload.get("cross_market", {}),
        }
    # Macro and fundamental agents add context to the chief summary.
    macro = results.get(AgentName.MACRO.value)
    if macro is not None and macro.status is AgentStatus.OK:
        payload["macro"] = {
            "regime_bias": macro.payload.get("regime_bias"),
            "policy_stance": macro.payload.get("policy_stance", {}),
            "key_rates": macro.payload.get("key_rates", {}),
            "asset_context": macro.payload.get("asset_context", {}),
        }
        bias = macro.payload.get("regime_bias")
        direction = payload.get("direction")
        if ctx.symbol == "XAU-USD":
            macro_conflict = (bias == "risk_off" and direction == "down") or (
                bias == "risk_on" and direction == "up"
            )
        elif ctx.symbol in {"EUR-USD", "GBP-USD", "USD-JPY"}:
            # Broad risk-on/off is not a reliable directional vote for an FX pair.
            macro_conflict = False
        else:
            macro_conflict = (bias == "risk_off" and direction == "up") or (
                bias == "risk_on" and direction == "down"
            )
        if macro_conflict:
            conflicts = list(payload.get("conflicts", []))
            conflicts.append({"macro": str(bias), "direction": str(direction)})
            payload["conflicts"] = conflicts
    fundamental = results.get(AgentName.FUNDAMENTAL.value)
    if fundamental is not None and fundamental.status is AgentStatus.OK:
        payload["fundamental"] = {
            "valuation": fundamental.payload.get("valuation", {}),
            "growth": fundamental.payload.get("growth", {}),
            "debt": fundamental.payload.get("debt", {}),
            "cash_flow": fundamental.payload.get("cash_flow", {}),
            "sector_rank": fundamental.payload.get("sector_rank"),
        }
    event_risk = results.get(AgentName.EVENT_RISK.value)
    if event_risk is not None and event_risk.status is AgentStatus.OK:
        payload["event_risk"] = {
            "policy_version": event_risk.payload.get("policy_version"),
            "state": event_risk.payload.get("state"),
            "new_entries_allowed": event_risk.payload.get("new_entries_allowed"),
            "execution_enforced": event_risk.payload.get("execution_enforced", False),
            "next_event": event_risk.payload.get("next_event"),
            "relevant_events": event_risk.payload.get("relevant_events", []),
            "position_management": event_risk.payload.get("position_management"),
        }
    news = results.get(AgentName.NEWS.value)
    if news is not None and news.status is AgentStatus.OK:
        events = news.payload.get("events", [])
        contradictions = news.payload.get("contradictions", [])
        weighted = [
            (float(e.get("sentiment", 0.0)), float(e.get("importance", 0.0)))
            for e in events
            if isinstance(e, dict)
        ]
        weight_sum = sum(weight for _, weight in weighted)
        news_score = sum(score * weight for score, weight in weighted) / weight_sum if weight_sum > 0 else 0.0
        payload["news"] = {
            "event_count": len(events),
            "contradictions": contradictions,
            "top_event": events[0] if events else None,
            "importance_weighted_sentiment": round(news_score, 4),
        }
        payload["news"]["sentiment_tone"] = (
            "positive" if news_score >= 0.25 else "negative" if news_score <= -0.25 else "mixed_or_neutral"
        )
        payload["news"]["is_directional_signal"] = False
        if contradictions:
            # docs/04 §6: contradicting important news lowers chief confidence.
            payload["decision_confidence"] = round(
                float(payload.get("decision_confidence", payload.get("confidence", 0.0))) * 0.9,
                6,
            )
    price_action = results.get(AgentName.PRICE_ACTION.value)
    if price_action is not None and price_action.status is AgentStatus.OK:
        payload["price_action"] = {
            "schema_version": price_action.payload.get("schema_version"),
            "structure": price_action.payload.get("structure"),
            "latest_break": price_action.payload.get("latest_break"),
            "liquidity_sweeps": price_action.payload.get("liquidity_sweeps", []),
            "equal_levels": price_action.payload.get("equal_levels", []),
            "fair_value_gaps": price_action.payload.get("fair_value_gaps", []),
            "order_block": price_action.payload.get("order_block"),
            "supply_demand_zones": price_action.payload.get("supply_demand_zones", []),
            "candle_patterns": price_action.payload.get("candle_patterns", []),
            "directional_vote_input": False,
        }
    session = results.get(AgentName.SESSION.value)
    if session is not None and session.status is AgentStatus.OK:
        payload["sessions"] = {
            "schema_version": session.payload.get("schema_version"),
            "current_trading_day": session.payload.get("current_trading_day"),
            "active_sessions": session.payload.get("active_sessions", []),
            "session_overlaps": session.payload.get("session_overlaps", {}),
            "session_levels": session.payload.get("session_levels", {}),
            "current_day_range": session.payload.get("current_day_range"),
            "previous_day": session.payload.get("previous_day"),
            "adr": session.payload.get("adr"),
            "adr_samples": session.payload.get("adr_samples", 0),
            "adr_consumed_fraction": session.payload.get("adr_consumed_fraction"),
            "remaining_adr": session.payload.get("remaining_adr"),
            "session_detail_available": session.payload.get("session_detail_available", False),
            "directional_vote_input": False,
        }
    sentiment = results.get(AgentName.SENTIMENT.value)
    if sentiment is not None and sentiment.status is AgentStatus.OK:
        payload["sentiment"] = {
            "score": sentiment.payload.get("score"),
            "dispersion": sentiment.payload.get("dispersion"),
            "anomaly": sentiment.payload.get("anomaly"),
        }
    derivatives = results.get(AgentName.DERIVATIVES.value)
    if derivatives is not None and derivatives.status is AgentStatus.OK:
        payload["derivatives"] = {
            "venue": derivatives.payload.get("venue"),
            "category": derivatives.payload.get("category"),
            "funding_rate": derivatives.payload.get("funding_rate"),
            "open_interest": derivatives.payload.get("open_interest"),
            "open_interest_change_pct": derivatives.payload.get("open_interest_change_pct"),
            "open_interest_change_window_hours": derivatives.payload.get(
                "open_interest_change_window_hours"
            ),
            "long_short_account_ratio": derivatives.payload.get("long_short_account_ratio"),
            "orderbook_size_imbalance": derivatives.payload.get("orderbook_size_imbalance"),
            "orderbook_notional_imbalance": derivatives.payload.get("orderbook_notional_imbalance"),
            "orderbook_spread_bps": derivatives.payload.get("orderbook_spread_bps"),
            "taker_buy_volume": derivatives.payload.get("taker_buy_volume"),
            "taker_sell_volume": derivatives.payload.get("taker_sell_volume"),
            "taker_net_volume": derivatives.payload.get("taker_net_volume"),
            "liquidation_buy_order_size": derivatives.payload.get("liquidation_buy_order_size"),
            "liquidation_sell_order_size": derivatives.payload.get("liquidation_sell_order_size"),
            "coverage": derivatives.payload.get("coverage", {}),
            "latest_observed_at": derivatives.payload.get("latest_observed_at"),
            "advisory_only": True,
            "directional_vote_input": False,
        }
    status = (
        AgentStatus.FAILED
        if failed
        else AgentStatus.OK
        if vote is not None and not degraded
        else AgentStatus.DEGRADED
    )
    return AgentMessage(
        message_id=uuid4(),
        graph_run_id=ctx.graph_run_id,
        agent=AgentName.CHIEF_INTELLIGENCE,
        agent_version=CHIEF_AGENT_VERSION,
        as_of=ctx.as_of,
        status=status,
        input_refs=InputRefs(
            as_of=ctx.as_of,
            upstream_message_ids=[m.message_id for m in results.values()],
        ),
        confidence=float(payload.get("decision_confidence", payload.get("confidence", 0.0))),
        horizon="days",
        payload=payload,
        rationale=None,
        created_at=utc_now(),
    )


def build_graph(
    agents: list[AgentCallable],
    ctx: AgentContext,
    *,
    checkpointer: Any | None = None,
    correlation_agent: AgentCallable | None = None,
) -> AnalysisGraph:
    if not agents:
        raise ValueError("at least one analysis agent is required")

    def data_freshness_check(state: GraphState) -> GraphState:
        stale = state.get("stale_bars")
        if stale is None or stale > MAX_BAR_STALENESS_BARS:
            return {
                "status": AgentStatus.FAILED.value,
                "error": f"DATA_STALE: stale_bars={stale} max={MAX_BAR_STALENESS_BARS}",
            }
        return {"status": "running", "error": None}

    def route_after_freshness(state: GraphState) -> list[str] | str:
        # Returning the list fans out to every agent node in parallel.
        return list(targets) if state.get("status") == "running" else END

    builder: Any = StateGraph(GraphState)
    builder.add_node("data_freshness_check", data_freshness_check)
    builder.add_edge(START, "data_freshness_check")
    targets: list[str] = []
    for agent in agents:
        node_name = agent.name
        targets.append(node_name)

        def make_node(a: AgentCallable) -> Callable[[GraphState], GraphState]:
            def node(state: GraphState) -> GraphState:
                started = time.perf_counter()
                msg = a(ctx)
                latency_ms = int((time.perf_counter() - started) * 1000)
                return {"messages": {a.name: msg}, "latencies": {a.name: latency_ms}}

            return node

        builder.add_node(node_name, make_node(agent))
    builder.add_conditional_edges("data_freshness_check", route_after_freshness)

    def chief(state: GraphState) -> GraphState:
        results = state.get("messages", {})
        msg = _chief_message(ctx, agents, results)
        return {"chief_message": msg, "status": msg.status.value}

    builder.add_node("chief_intelligence_agent", chief)
    if correlation_agent is not None:
        corr_name = correlation_agent.name

        def corr_node(state: GraphState) -> GraphState:
            upstream = dict(state.get("messages") or {})
            started = time.perf_counter()
            msg = correlation_agent(replace(ctx, upstream=upstream))
            latency_ms = int((time.perf_counter() - started) * 1000)
            return {"messages": {corr_name: msg}, "latencies": {corr_name: latency_ms}}

        builder.add_node(corr_name, corr_node)
        for target in targets:
            builder.add_edge(target, corr_name)
        builder.add_edge(corr_name, "chief_intelligence_agent")
    else:
        for target in targets:
            builder.add_edge(target, "chief_intelligence_agent")
    builder.add_edge("chief_intelligence_agent", END)

    compiled = builder.compile(checkpointer=checkpointer or MemorySaver())
    return AnalysisGraph(compiled)


def default_agents(asset_class: str | None = None) -> list[AgentCallable]:
    """Phase 2 wired agents.

    technical, regime (HMM), direction model (LightGBM) and macro (FRED) run for
    every asset class; fundamental (SEC) is added for equities and derivatives
    context (Bybit linear) for crypto only (docs/04 §4).
    """
    from aat_intel.agents.derivatives import DerivativesAgent
    from aat_intel.agents.direction import DirectionModelAgent
    from aat_intel.agents.event_risk import EventRiskAgent
    from aat_intel.agents.fundamental import FundamentalAgent
    from aat_intel.agents.macro import MacroAgent
    from aat_intel.agents.news import NewsAgent
    from aat_intel.agents.price_action import PriceActionAgent
    from aat_intel.agents.regime import MarketRegimeAgent
    from aat_intel.agents.sentiment import SentimentAgent
    from aat_intel.agents.session import SessionAgent
    from aat_intel.agents.technical import TechnicalAgent

    agents: list[AgentCallable] = [
        TechnicalAgent(),
        PriceActionAgent(),
        SessionAgent(),
        MarketRegimeAgent(),
        DirectionModelAgent(),
        MacroAgent(),
        NewsAgent(),
        EventRiskAgent(),
        SentimentAgent(),
    ]
    if asset_class == "equity":
        agents.append(FundamentalAgent())
    if asset_class == "crypto":
        agents.append(DerivativesAgent())
    return agents


def default_analysis_graph(ctx: AgentContext, *, checkpointer: Any | None = None) -> AnalysisGraph:
    """Phase 2 wiring: real agents read stored bars/releases through `ctx.gateway`."""
    from aat_intel.agents.correlation import CorrelationAgent

    return build_graph(
        default_agents(ctx.asset_class),
        ctx,
        checkpointer=checkpointer,
        correlation_agent=CorrelationAgent(),
    )
