"""Phase 0 placeholder agents.

They intentionally return status=degraded with an empty payload: the real
technical/regime models arrive in Phase 2. The graph must carry degraded
messages downstream without converting them into trade signals.
"""

from __future__ import annotations

from uuid import uuid5

from aat_core.config.constants import AgentName, AgentStatus
from aat_core.contracts.agent import AgentMessage, InputRefs
from aat_core.contracts.common import utc_now

from aat_intel.agents.base import AgentContext

_NAMESPACE = uuid5(  # fixed namespace so message ids are deterministic per run+agent
    uuid5(__import__("uuid").NAMESPACE_URL, "https://aat.local/agents/stubs"),
    "messages",
)


def _stub_message(agent: AgentName, ctx: AgentContext) -> AgentMessage:
    return AgentMessage(
        message_id=uuid5(_NAMESPACE, f"{ctx.graph_run_id}:{agent.value}"),
        graph_run_id=ctx.graph_run_id,
        agent=agent,
        agent_version="0.0.0-stub",
        as_of=ctx.as_of,
        status=AgentStatus.DEGRADED,
        input_refs=InputRefs(as_of=ctx.as_of),
        confidence=0.0,
        horizon="days",
        payload={},
        rationale="Phase 0 stub: model not implemented yet.",
        model_ref=None,
        created_at=utc_now(),
    )


class StubTechnicalAgent:
    name = AgentName.TECHNICAL.value
    version = "0.0.0-stub"

    def __call__(self, ctx: AgentContext) -> AgentMessage:
        return _stub_message(AgentName.TECHNICAL, ctx)


class StubRegimeAgent:
    name = AgentName.MARKET_REGIME.value
    version = "0.0.0-stub"

    def __call__(self, ctx: AgentContext) -> AgentMessage:
        return _stub_message(AgentName.MARKET_REGIME, ctx)
