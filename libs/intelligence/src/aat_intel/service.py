"""Analysis service: run the LangGraph analysis for one instrument on real stored data.

Flow (docs/04 §4):
  resolve instrument -> measure data freshness at `as_of` -> run graph with
  PostgreSQL checkpointer (thread_id = graph_run_id) -> persist the run and each
  agent message (`intel.graph_runs`, `intel.agent_runs`).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

from aat_core.config.constants import TIMEFRAME_SECONDS, AgentStatus
from aat_core.contracts.agent import AgentMessage
from aat_core.contracts.common import utc_now
from aat_data.gateway import DataGateway
from sqlalchemy import Engine, text

from aat_intel.agents.base import AgentContext
from aat_intel.graph.build import AnalysisGraph, GraphState, build_graph, default_agents
from aat_intel.graph.checkpoint import postgres_checkpointer


@dataclass(frozen=True)
class InstrumentRef:
    instrument_id: str
    symbol: str
    venue: str
    asset_class: str


@dataclass(frozen=True)
class RunReport:
    graph_run_id: str
    symbol: str
    timeframe: str
    as_of: datetime
    stale_bars: int | None
    status: str
    error: str | None
    chief_message: AgentMessage | None
    messages: dict[str, AgentMessage]


def resolve_instrument(engine: Engine, symbol: str) -> InstrumentRef | None:
    with engine.connect() as conn:
        row = (
            conn.execute(
                text(
                    "SELECT instrument_id, symbol, venue, asset_class "
                    "FROM market_data.instruments WHERE symbol = :s LIMIT 1"
                ),
                {"s": symbol},
            )
            .mappings()
            .first()
        )
    if row is None:
        return None
    return InstrumentRef(
        instrument_id=str(row["instrument_id"]),
        symbol=str(row["symbol"]),
        venue=str(row["venue"]),
        asset_class=str(row["asset_class"]),
    )


def stale_bars(gateway: DataGateway, *, instrument_id: str, timeframe: str, as_of: datetime) -> int | None:
    """How many whole bars have closed at `as_of` after the newest visible bar.

    None means no bar is visible at all (the run fails the freshness gate).
    """
    latest = gateway.latest_bar_ts(instrument_id=instrument_id, timeframe=timeframe, as_of=as_of)
    if latest is None:
        return None
    step = TIMEFRAME_SECONDS.get(timeframe)
    if step is None:
        raise ValueError(f"unsupported timeframe {timeframe!r}")
    delta_s = max(0.0, (as_of - latest).total_seconds())
    return int(delta_s // step)


def _persist(engine: Engine, report: RunReport, instrument_id: str, timeframe: str) -> None:
    chief_json = (
        json.dumps(report.chief_message.model_dump(mode="json")) if report.chief_message is not None else None
    )
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO intel.graph_runs "
                "(graph_run_id, instrument_id, timeframe, as_of, status, error, stale_bars, chief_message) "
                "VALUES (:id, :i, :tf, :as_of, :status, :error, :stale, CAST(:chief AS jsonb)) "
                "ON CONFLICT (graph_run_id) DO NOTHING"
            ),
            {
                "id": report.graph_run_id,
                "i": instrument_id,
                "tf": timeframe,
                "as_of": report.as_of,
                "status": report.status,
                "error": report.error,
                "stale": report.stale_bars,
                "chief": chief_json,
            },
        )
        for msg in report.messages.values():
            conn.execute(
                text(
                    "INSERT INTO intel.agent_runs "
                    "(run_id, agent, graph_run_id, as_of, input_refs, output, schema_version, model_ref, status) "
                    "VALUES (:id, :agent, :graph, :as_of, CAST(:refs AS jsonb), CAST(:out AS jsonb), "
                    ":sv, :model, :status) ON CONFLICT (run_id) DO NOTHING"
                ),
                {
                    "id": str(msg.message_id),
                    "agent": msg.agent.value,
                    "graph": report.graph_run_id,
                    "as_of": msg.as_of,
                    "refs": json.dumps(msg.input_refs.model_dump(mode="json")),
                    "out": json.dumps(msg.payload),
                    "sv": msg.schema_version,
                    "model": msg.model_ref,
                    "status": msg.status.value,
                },
            )


def analyze(
    engine: Engine,
    *,
    instrument_id: str,
    symbol: str,
    timeframe: str,
    as_of: datetime | None = None,
    persist: bool = True,
    graph: AnalysisGraph | None = None,
) -> RunReport:
    """Run one analysis on stored data visible at `as_of` and persist it.

    `graph` lets tests inject a pre-built graph (e.g. with another checkpointer);
    by default the graph is built with the PostgreSQL checkpointer.
    """
    if timeframe not in TIMEFRAME_SECONDS:
        raise ValueError(f"unsupported timeframe {timeframe!r}")
    now_utc = (as_of or utc_now()).astimezone(UTC)
    gateway = DataGateway(engine)
    stale = stale_bars(gateway=gateway, instrument_id=instrument_id, timeframe=timeframe, as_of=now_utc)
    run_id = uuid4()
    ctx = AgentContext(
        graph_run_id=run_id,
        instrument_id=UUID(instrument_id),
        timeframe=timeframe,
        as_of=now_utc,
        stale_bars=stale,
        gateway=gateway,
    )

    def _run(g: AnalysisGraph) -> GraphState:
        return g.invoke({"graph_run_id": str(run_id), "stale_bars": stale}, thread_id=str(run_id))

    if graph is not None:
        state = _run(graph)
    else:
        conninfo = engine.url.render_as_string(hide_password=False)
        with postgres_checkpointer(conninfo) as saver:
            state = _run(build_graph(default_agents(), ctx, checkpointer=saver))

    chief = state.get("chief_message")
    messages: dict[str, AgentMessage] = dict(state.get("messages") or {})
    report = RunReport(
        graph_run_id=str(run_id),
        symbol=symbol,
        timeframe=timeframe,
        as_of=now_utc,
        stale_bars=stale,
        status=str(state.get("status", AgentStatus.FAILED.value)),
        error=state.get("error"),
        chief_message=chief,
        messages=messages,
    )
    if persist:
        _persist(engine, report, instrument_id, timeframe)
    return report


def state_payload(report: RunReport) -> dict[str, Any]:
    """Compact JSON-friendly view of a report for CLI/API output."""
    chief = report.chief_message
    return {
        "graph_run_id": report.graph_run_id,
        "symbol": report.symbol,
        "timeframe": report.timeframe,
        "as_of": report.as_of.isoformat(),
        "stale_bars": report.stale_bars,
        "status": report.status,
        "error": report.error,
        "chief": chief.payload if chief is not None else None,
        "agents": {name: msg.status.value for name, msg in report.messages.items()},
    }


def utc_now_iso() -> str:
    return datetime.now(UTC).isoformat()
