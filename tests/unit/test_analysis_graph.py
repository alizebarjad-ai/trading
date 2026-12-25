"""Phase 0 graph tests: data freshness gate and degraded flow (docs/04 §4)."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

from aat_core.config.constants import AgentName, AgentStatus
from aat_intel.agents.base import AgentContext
from aat_intel.graph.build import default_analysis_graph

AS_OF = datetime(2026, 12, 24, 15, 0, 5, tzinfo=UTC)


def make_ctx(stale_bars: int | None) -> AgentContext:
    return AgentContext(
        graph_run_id=uuid4(),
        instrument_id=uuid4(),
        timeframe="1h",
        as_of=AS_OF,
        stale_bars=stale_bars,
    )


def test_fresh_data_runs_all_agents_and_marks_chief_degraded() -> None:
    ctx = make_ctx(stale_bars=0)
    graph = default_analysis_graph(ctx)
    result = graph.invoke(
        {"graph_run_id": str(ctx.graph_run_id), "stale_bars": 0}, thread_id=str(ctx.graph_run_id)
    )

    messages = result["messages"]
    assert set(messages) == {AgentName.TECHNICAL.value, AgentName.MARKET_REGIME.value}
    assert all(m.status is AgentStatus.DEGRADED for m in messages.values())
    assert all(m.agent_version == "0.0.0-stub" for m in messages.values())

    chief = result["chief_message"]
    assert chief is not None
    assert chief.status is AgentStatus.DEGRADED
    # No direction is emitted while analysis models are stubs.
    assert chief.payload["direction"] is None
    assert chief.payload["degraded_agents"] == sorted(messages)
    assert len(chief.input_refs.upstream_message_ids) == 2


def test_stale_or_missing_data_fails_run_without_analysis() -> None:
    for stale in (None, 3, 100):
        ctx = make_ctx(stale_bars=stale)
        graph = default_analysis_graph(ctx)
        result = graph.invoke(
            {"graph_run_id": str(ctx.graph_run_id), "stale_bars": stale}, thread_id=str(ctx.graph_run_id)
        )
        assert result["status"] == AgentStatus.FAILED.value
        assert "DATA_STALE" in (result.get("error") or "")
        assert not result.get("messages")
        assert result.get("chief_message") is None
