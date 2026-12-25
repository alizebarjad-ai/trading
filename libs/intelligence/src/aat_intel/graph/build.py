"""LangGraph analysis graph (docs/04 §4).

Phase 0 scope:
  data_freshness_check ──► fan-out(technical_agent, market_regime_agent)
                        ──► chief_intelligence_agent (fan-in) ──► END

Stale data fails the run (no analysis). Degraded agents do not produce signals;
the chief message is marked degraded and carries no direction. Order execution
is not a graph node: the graph only emits messages/events.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Annotated, Any, TypedDict, cast
from uuid import uuid4

from aat_core.config.constants import (
    MAX_BAR_STALENESS_BARS,
    AgentName,
    AgentStatus,
)
from aat_core.contracts.agent import AgentMessage, InputRefs
from aat_core.contracts.common import utc_now
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph

from aat_intel.agents.base import AgentCallable, AgentContext

CHIEF_AGENT_VERSION = "0.1.0"


def _merge_messages(
    left: dict[str, AgentMessage] | None, right: dict[str, AgentMessage] | None
) -> dict[str, AgentMessage]:
    merged: dict[str, AgentMessage] = dict(left or {})
    merged.update(right or {})
    return merged


class GraphState(TypedDict, total=False):
    graph_run_id: str
    instrument_id: str
    as_of: str
    timeframe: str
    stale_bars: int | None
    messages: Annotated[dict[str, AgentMessage], _merge_messages]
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


def _chief_message(
    ctx: AgentContext, agents: list[AgentCallable], results: dict[str, AgentMessage]
) -> AgentMessage:
    degraded = sorted(name for name, msg in results.items() if msg.status is not AgentStatus.OK)
    failed = sorted(name for name, msg in results.items() if msg.status is AgentStatus.FAILED)
    any_ok = len(degraded) < len(results) and not failed
    if not any_ok:
        status = AgentStatus.DEGRADED if not failed else AgentStatus.FAILED
        payload: dict[str, Any] = {"direction": None, "degraded_agents": degraded}
    else:
        # Aggregation of real agent outputs is Phase 2 work. With any degraded
        # agent the chief never emits a numeric direction here.
        status = AgentStatus.DEGRADED
        payload = {"direction": None, "degraded_agents": degraded}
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
        confidence=0.0,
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
                msg = a(ctx)
                return {"messages": {a.name: msg}}

            return node

        builder.add_node(node_name, make_node(agent))
    builder.add_conditional_edges("data_freshness_check", route_after_freshness)

    def chief(state: GraphState) -> GraphState:
        results = state.get("messages", {})
        msg = _chief_message(ctx, agents, results)
        return {"chief_message": msg, "status": msg.status.value}

    builder.add_node("chief_intelligence_agent", chief)
    for target in targets:
        builder.add_edge(target, "chief_intelligence_agent")
    builder.add_edge("chief_intelligence_agent", END)

    compiled = builder.compile(checkpointer=checkpointer or MemorySaver())
    return AnalysisGraph(compiled)


def default_analysis_graph(ctx: AgentContext, *, checkpointer: Any | None = None) -> AnalysisGraph:
    """Phase 0 wiring. Phase 2 replaces stubs with real agents from the registry."""
    from aat_intel.agents.stubs import StubRegimeAgent, StubTechnicalAgent

    return build_graph([StubTechnicalAgent(), StubRegimeAgent()], ctx, checkpointer=checkpointer)
