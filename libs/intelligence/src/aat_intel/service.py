"""Analysis service: run the LangGraph analysis for one instrument on real stored data.

Flow (docs/04 §4):
  resolve instrument -> measure data freshness at `as_of` -> run graph with
  PostgreSQL checkpointer (thread_id = graph_run_id) -> persist the run and each
  agent message (`intel.graph_runs`, `intel.agent_runs`).
"""

from __future__ import annotations

import json
import logging
import math
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from aat_core.config.constants import TIMEFRAME_SECONDS, AgentName, AgentStatus
from aat_core.contracts.agent import AgentMessage, CorrelationPayload
from aat_core.contracts.common import utc_now
from aat_data.canonical import bars_data_version, to_utc
from aat_data.features import FeatureRow, write_feature_rows
from aat_data.gateway import DataGateway
from aat_ml.features import feature_frame
from aat_ml.meta_features import MetaMarketContext
from aat_ml.meta_inference import persist_meta_inference_log, predict_meta_advisory
from aat_ml.meta_training_data import persist_meta_training_snapshot
from aat_ml.registry import ModelStore, load_active_model, load_meta_learner_candidate
from aat_strategy_runtime import (
    StrategyMarketProfile,
    StrategyRuntimeBatch,
    blocked_strategy_runtime,
    evaluate_strategy_runtime,
)
from sqlalchemy import Engine, text

from aat_intel.agents.base import AgentContext
from aat_intel.graph.build import AnalysisGraph, GraphState, default_analysis_graph
from aat_intel.graph.checkpoint import postgres_checkpointer
from aat_intel.strategy_candidates import StrategyCandidateBatch, build_session_candidates

CORRELATION_FEATURE_SET = "correlation_v2"
CORRELATION_FEATURE_VERSION = 2
CORRELATION_DEFINITIONS = {
    "corr": "Pearson correlation of 1-bar returns over common bars; keys are venue:symbol:instrument_id",
}


@dataclass(frozen=True)
class InstrumentRef:
    instrument_id: str
    symbol: str
    venue: str
    asset_class: str


@dataclass(frozen=True)
class MetaSnapshotReport:
    status: str
    row_id: str | None = None
    snapshot_sha256: str | None = None
    reason: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "row_id": self.row_id,
            "snapshot_sha256": self.snapshot_sha256,
            "reason": self.reason,
        }


@dataclass(frozen=True)
class MetaAdvisoryReport:
    status: str
    output: dict[str, Any] | None = None
    reason: str | None = None
    inference_log_id: str | None = None
    execution_allowed: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "output": self.output,
            "reason": self.reason,
            "inference_log_id": self.inference_log_id,
            "execution_allowed": self.execution_allowed,
            "decision_authority": "advisory_only",
        }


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
    latencies: dict[str, int]
    strategy_candidates: StrategyCandidateBatch | None = None
    strategy_runtime: StrategyRuntimeBatch | None = None
    meta_snapshot: MetaSnapshotReport | None = None
    meta_advisory: MetaAdvisoryReport | None = None


def resolve_instrument(engine: Engine, symbol: str, *, venue: str | None = None) -> InstrumentRef | None:
    """Resolve one canonical instrument; ambiguous symbols require an explicit venue."""
    clauses = ["upper(symbol) = upper(:symbol)"]
    params: dict[str, str] = {"symbol": symbol.strip()}
    if venue is not None:
        clauses.append("lower(venue) = lower(:venue)")
        params["venue"] = venue.strip()
    with engine.connect() as conn:
        rows = (
            conn.execute(
                text(
                    "SELECT instrument_id, symbol, venue, asset_class "
                    f"FROM market_data.instruments WHERE {' AND '.join(clauses)} "
                    "ORDER BY lower(venue), instrument_id"
                ),
                params,
            )
            .mappings()
            .all()
        )
    if not rows:
        return None
    if len(rows) != 1:
        venues = sorted({str(row["venue"]) for row in rows})
        raise ValueError(f"ambiguous instrument {symbol!r}: venues={venues}; pass an explicit venue")
    row = rows[0]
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
                    "(run_id, agent, graph_run_id, as_of, input_refs, output, schema_version, model_ref, "
                    "status, latency_ms, message_envelope) "
                    "VALUES (:id, :agent, :graph, :as_of, CAST(:refs AS jsonb), CAST(:out AS jsonb), "
                    ":sv, :model, :status, :latency, CAST(:envelope AS jsonb)) "
                    "ON CONFLICT (run_id) DO NOTHING"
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
                    "latency": report.latencies.get(msg.agent.value),
                    "envelope": json.dumps(msg.model_dump(mode="json")),
                },
            )


def _persist_correlation(engine: Engine, report: RunReport, timeframe: str) -> None:
    """Store the correlation matrix from the correlation_agent into feature_store."""
    msg = report.messages.get(AgentName.CORRELATION.value)
    if msg is None or msg.status is not AgentStatus.OK:
        return
    payload = CorrelationPayload.model_validate(msg.payload)
    instrument_keys = payload.instruments
    for instrument_key in instrument_keys:
        instrument_id = payload.instrument_ids.get(instrument_key)
        if instrument_id is None:
            logging.getLogger("aat.intel.correlation").warning(
                "skip correlation feature for %s: canonical instrument_id is absent",
                instrument_key,
            )
            continue
        values = {
            f"corr:{other}": payload.matrix[instrument_key][other]
            for other in instrument_keys
            if other != instrument_key
        }
        write_feature_rows(
            engine,
            name=CORRELATION_FEATURE_SET,
            version=CORRELATION_FEATURE_VERSION,
            definitions=CORRELATION_DEFINITIONS,
            instrument_id=instrument_id,
            timeframe=timeframe,
            rows=[FeatureRow(ts=payload.last_bar_ts, values=values)],
            as_of=report.as_of,
        )


def _instrument_venue(engine: Engine, instrument_id: str) -> str | None:
    """Read the canonical venue for an exact instrument ID."""
    with engine.connect() as conn:
        value = conn.execute(
            text("SELECT venue FROM market_data.instruments WHERE instrument_id = :i"),
            {"i": instrument_id},
        ).scalar()
    return str(value) if value is not None else None


def _instrument_asset_class(engine: Engine, instrument_id: str) -> str | None:
    with engine.connect() as conn:
        value = conn.execute(
            text("SELECT asset_class FROM market_data.instruments WHERE instrument_id = :i"),
            {"i": instrument_id},
        ).scalar()
    return str(value) if value is not None else None


def _strategy_runtime_source_refs(
    engine: Engine,
    *,
    instrument_id: str,
    timeframe: str,
    start: datetime,
    as_of: datetime,
) -> tuple[dict[str, Any], ...]:
    """Return exact source/ingest lineage for the bars consumed by the strategy runtime."""
    with engine.connect() as conn:
        rows = (
            conn.execute(
                text(
                    """
                    SELECT source, ingest_run_id, min(ts) AS first_ts, max(ts) AS last_ts,
                           max(received_at) AS received_at, count(*) AS row_count
                    FROM market_data.bars
                    WHERE instrument_id = :instrument_id
                      AND timeframe = :timeframe
                      AND ts >= :start AND ts <= :as_of
                      AND received_at <= :as_of
                    GROUP BY source, ingest_run_id
                    ORDER BY source, ingest_run_id
                    """
                ),
                {
                    "instrument_id": instrument_id,
                    "timeframe": timeframe,
                    "start": start,
                    "as_of": as_of,
                },
            )
            .mappings()
            .all()
        )
    return tuple(
        {
            "source": str(row["source"]) if row["source"] is not None else None,
            "ingest_run_id": str(row["ingest_run_id"]) if row["ingest_run_id"] is not None else None,
            "first_ts": to_utc(row["first_ts"]),
            "last_ts": to_utc(row["last_ts"]),
            "received_at": to_utc(row["received_at"]),
            "row_count": int(row["row_count"]),
        }
        for row in rows
    )


def _persist_strategy_runtime(engine: Engine, report: RunReport, instrument_id: str) -> None:
    """Persist the immutable analytical runtime result beside its graph run."""
    batch = report.strategy_runtime
    if batch is None:
        return
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO intel.strategy_runtime_runs "
                "(graph_run_id, instrument_id, timeframe, as_of, runtime_version, status, data_ts, "
                "data_snapshot_hash, discovered_count, candidate_count, result) "
                "VALUES (:graph_run_id, :instrument_id, :timeframe, :as_of, :runtime_version, :status, "
                ":data_ts, :data_snapshot_hash, :discovered_count, :candidate_count, CAST(:result AS jsonb)) "
                "ON CONFLICT (graph_run_id) DO NOTHING"
            ),
            {
                "graph_run_id": report.graph_run_id,
                "instrument_id": instrument_id,
                "timeframe": report.timeframe,
                "as_of": report.as_of,
                "runtime_version": batch.runtime_version,
                "status": batch.status,
                "data_ts": batch.data_ts,
                "data_snapshot_hash": batch.data_snapshot_hash,
                "discovered_count": batch.discovered_count,
                "candidate_count": len(batch.candidates),
                "result": json.dumps(batch.as_dict()),
            },
        )


def _build_meta_snapshot_inputs(
    engine: Engine,
    gateway: DataGateway,
    *,
    instrument_id: str,
    symbol: str,
    timeframe: str,
    asset_class: str | None,
    as_of: datetime,
) -> tuple[MetaMarketContext, dict[str, Any]] | None:
    """Build provenance-backed market features from already stored, visible bars.

    Volatility is a 20-return realised standard deviation over 21 closed bars.
    Liquidity and spread are included only when verified/point-in-time observations
    already exist. Transaction cost remains unknown unless a normalized fractional
    observation is available; broker contract metadata is not converted into a
    fabricated return estimate.
    """
    if asset_class is None:
        return None
    bars = gateway.get_bars(instrument_id=instrument_id, timeframe=timeframe, as_of=as_of)
    if len(bars) < 21:
        return None
    window = bars[-21:]
    frame = feature_frame(window)
    volatility_value = frame["vol_20"][-1]
    if volatility_value is None:
        return None
    volatility = float(volatility_value)
    if not math.isfinite(volatility) or volatility < 0:
        return None

    with engine.connect() as conn:
        instrument = (
            conn.execute(
                text(
                    "SELECT venue FROM market_data.instruments "
                    "WHERE instrument_id = :instrument_id AND symbol = :symbol"
                ),
                {"instrument_id": instrument_id, "symbol": symbol},
            )
            .mappings()
            .first()
        )
        provenance_rows = (
            conn.execute(
                text(
                    """
                    SELECT ts, source, ingest_run_id, received_at
                    FROM market_data.bars
                    WHERE instrument_id = :instrument_id
                      AND timeframe = :timeframe
                      AND ts <= :as_of
                      AND received_at <= :as_of
                    ORDER BY ts DESC
                    LIMIT 21
                    """
                ),
                {"instrument_id": instrument_id, "timeframe": timeframe, "as_of": as_of},
            )
            .mappings()
            .all()
        )
    if instrument is None or len(provenance_rows) != len(window):
        return None
    provenance_rows = list(reversed(provenance_rows))
    if tuple(to_utc(row["ts"]) for row in provenance_rows) != tuple(bar.ts for bar in window):
        return None
    received_at = max(to_utc(row["received_at"]) for row in provenance_rows)
    observed_at = window[-1].ts
    if observed_at > received_at or received_at > as_of:
        return None
    venue = str(instrument["venue"])
    data_version = bars_data_version(window)
    source_refs: dict[str, Any] = {
        "volatility": {
            "source": "market_data.bars.rolling_volatility",
            "observation_id": data_version,
            "venue": venue,
            "instrument_id": instrument_id,
            "unit": "fractional_return",
            "value": volatility,
            "observed_at": observed_at,
            "received_at": received_at,
            "metadata": {
                "window_returns": 20,
                "window_start": window[0].ts.isoformat(),
                "window_end": window[-1].ts.isoformat(),
                "ingest_run_ids": sorted({str(row["ingest_run_id"]) for row in provenance_rows}),
                "sources": sorted({str(row["source"]) for row in provenance_rows}),
            },
        }
    }
    market = MetaMarketContext(
        instrument=symbol,
        instrument_id=instrument_id,
        asset_class=asset_class,
        timeframe=timeframe,
        volatility=volatility,
    )

    try:
        liquidity = gateway.get_liquidity_observation(
            instrument_id=instrument_id,
            venue=venue,
            as_of=as_of,
        )
        if liquidity is not None:
            market = MetaMarketContext(
                instrument=symbol,
                instrument_id=instrument_id,
                asset_class=asset_class,
                timeframe=timeframe,
                volatility=volatility,
                liquidity=float(liquidity.score),
            )
            source_refs["liquidity"] = {
                "source": liquidity.source,
                "observation_id": liquidity.observation_id,
                "venue": liquidity.venue,
                "instrument_id": liquidity.instrument_id,
                "unit": liquidity.unit,
                "value": float(liquidity.score),
                "observed_at": liquidity.observed_at,
                "received_at": liquidity.received_at,
                "metadata": {
                    "methodology": liquidity.methodology,
                    "source_version": liquidity.source_version,
                    **liquidity.metadata,
                },
            }
    except Exception:
        logging.getLogger("aat.intel.meta_snapshot").warning(
            "optional liquidity observation unavailable for %s", instrument_id, exc_info=True
        )

    try:
        spread = gateway.get_spread(instrument_id=instrument_id, as_of=as_of)
        if (
            spread is not None
            and spread.spread_bps is not None
            and spread.ts >= as_of - timedelta(seconds=2 * TIMEFRAME_SECONDS[timeframe])
        ):
            spread_value = float(spread.spread_bps) / 10_000.0
            if math.isfinite(spread_value) and spread_value >= 0:
                market = MetaMarketContext(
                    instrument=symbol,
                    instrument_id=instrument_id,
                    asset_class=asset_class,
                    timeframe=timeframe,
                    volatility=volatility,
                    liquidity=market.liquidity,
                    spread=spread_value,
                )
                source_refs["spread"] = {
                    "source": spread.source or "market_data.spreads",
                    "observation_id": spread.spread_id or f"{spread.ts.isoformat()}:{spread.version or 0}",
                    "venue": venue,
                    "instrument_id": instrument_id,
                    "unit": "fractional_return",
                    "value": spread_value,
                    "observed_at": spread.ts,
                    "received_at": spread.received_at,
                    "metadata": {"spread_bps": str(spread.spread_bps), "version": spread.version},
                }
    except Exception:
        logging.getLogger("aat.intel.meta_snapshot").warning(
            "optional spread observation unavailable for %s", instrument_id, exc_info=True
        )
    return market, source_refs


def analyze(
    engine: Engine,
    *,
    instrument_id: str,
    symbol: str,
    timeframe: str,
    as_of: datetime | None = None,
    persist: bool = True,
    graph: AnalysisGraph | None = None,
    asset_class: str | None = None,
    venue: str | None = None,
    meta_market_context: MetaMarketContext | None = None,
    meta_source_refs: dict[str, Any] | None = None,
) -> RunReport:
    """Run one analysis on stored data visible at `as_of` and persist it.

    `graph` lets tests inject a pre-built graph (e.g. with another checkpointer);
    by default the graph is built with the PostgreSQL checkpointer.
    """
    if timeframe not in TIMEFRAME_SECONDS:
        raise ValueError(f"unsupported timeframe {timeframe!r}")
    if (meta_market_context is None) != (meta_source_refs is None):
        raise ValueError("meta_market_context and meta_source_refs must be supplied together")
    if meta_market_context is not None and (
        meta_market_context.instrument_id != instrument_id
        or meta_market_context.instrument != symbol
        or meta_market_context.timeframe != timeframe
    ):
        raise ValueError("MetaMarketContext scope must match the analysis instrument and timeframe")
    now_utc = (as_of or utc_now()).astimezone(UTC)
    gateway = DataGateway(engine)
    stale = stale_bars(gateway=gateway, instrument_id=instrument_id, timeframe=timeframe, as_of=now_utc)
    run_id = uuid4()
    resolved_asset_class = asset_class or _instrument_asset_class(engine, instrument_id)
    resolved_venue = _instrument_venue(engine, instrument_id)
    if (
        venue is not None
        and resolved_venue is not None
        and venue.strip().casefold() != resolved_venue.strip().casefold()
    ):
        raise ValueError(f"venue mismatch for instrument {instrument_id}: expected {resolved_venue!r}")
    ctx = AgentContext(
        graph_run_id=run_id,
        instrument_id=UUID(instrument_id),
        timeframe=timeframe,
        as_of=now_utc,
        stale_bars=stale,
        gateway=gateway,
        model_store=ModelStore(engine),
        asset_class=resolved_asset_class,
        symbol=symbol,
        venue=resolved_venue,
    )

    def _run(g: AnalysisGraph) -> GraphState:
        return g.invoke({"graph_run_id": str(run_id), "stale_bars": stale}, thread_id=str(run_id))

    if graph is not None:
        state = _run(graph)
    else:
        conninfo = engine.url.render_as_string(hide_password=False)
        with postgres_checkpointer(conninfo) as saver:
            state = _run(default_analysis_graph(ctx, checkpointer=saver))

    chief = state.get("chief_message")
    messages: dict[str, AgentMessage] = dict(state.get("messages") or {})
    candidate_batch = build_session_candidates(
        session_message=messages.get(AgentName.SESSION.value),
        price_action_message=messages.get(AgentName.PRICE_ACTION.value),
        instrument_id=instrument_id,
        symbol=symbol,
        venue=venue,
        asset_class=resolved_asset_class,
        timeframe=timeframe,
        as_of=now_utc,
    )
    runtime_batch: StrategyRuntimeBatch | None = None
    if resolved_asset_class is not None and resolved_venue is not None:
        profile = StrategyMarketProfile(
            instrument_id=instrument_id,
            symbol=symbol,
            venue=resolved_venue,
            asset_class=resolved_asset_class,
            timeframe=timeframe,
        )
        if str(state.get("status", AgentStatus.FAILED.value)) != AgentStatus.OK.value:
            runtime_batch = blocked_strategy_runtime(
                profile,
                as_of=now_utc,
                reason="analysis graph did not complete successfully",
            )
        else:
            runtime_bars = tuple(
                gateway.get_bars(
                    instrument_id=instrument_id,
                    timeframe=timeframe,
                    as_of=now_utc,
                )[-5000:]
            )
            if not runtime_bars:
                runtime_batch = blocked_strategy_runtime(
                    profile,
                    as_of=now_utc,
                    reason="no point-in-time closed bars are available for strategy runtime",
                )
            else:
                runtime_source_refs = _strategy_runtime_source_refs(
                    engine,
                    instrument_id=instrument_id,
                    timeframe=timeframe,
                    start=runtime_bars[0].ts,
                    as_of=now_utc,
                )
                session_message = messages.get(AgentName.SESSION.value)
                session_context = (
                    session_message.payload
                    if session_message is not None and session_message.status is AgentStatus.OK
                    else None
                )
                runtime_batch = evaluate_strategy_runtime(
                    profile,
                    runtime_bars,
                    as_of=now_utc,
                    source_refs=runtime_source_refs,
                    session_context=session_context,
                )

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
        latencies=dict(state.get("latencies") or {}),
        strategy_candidates=candidate_batch,
        strategy_runtime=runtime_batch,
    )
    meta_snapshot = MetaSnapshotReport(
        status="not_attempted",
        reason="analysis persistence is disabled" if not persist else None,
    )
    meta_advisory = MetaAdvisoryReport(
        status="not_attempted",
        reason="analysis persistence is disabled" if not persist else None,
    )
    market_context: MetaMarketContext | None = None
    snapshot_messages: list[AgentMessage] = []
    meta_model_id: str | None = None
    meta_model_ref: str | None = None
    meta_learner = None
    if persist:
        _persist(engine, report, instrument_id, timeframe)
        _persist_strategy_runtime(engine, report, instrument_id)
        _persist_correlation(engine, report, timeframe)
        if report.status != AgentStatus.OK.value:
            meta_snapshot = MetaSnapshotReport(
                status="skipped", reason="analysis graph did not complete successfully"
            )
            meta_advisory = MetaAdvisoryReport(
                status="skipped", reason="no successful graph snapshot is available"
            )
        else:
            required_messages = (
                AgentName.TECHNICAL.value,
                AgentName.MARKET_REGIME.value,
                AgentName.DIRECTION_MODEL.value,
            )
            snapshot_messages = [
                report.messages[name] for name in required_messages if name in report.messages
            ]
            if len(snapshot_messages) != len(required_messages):
                meta_snapshot = MetaSnapshotReport(
                    status="skipped", reason="one or more required base-agent envelopes are missing"
                )
                meta_advisory = MetaAdvisoryReport(
                    status="skipped", reason="required base-agent envelopes are missing"
                )
            else:
                try:
                    snapshot_inputs = (
                        (meta_market_context, meta_source_refs or {})
                        if meta_market_context is not None
                        else _build_meta_snapshot_inputs(
                            engine,
                            gateway,
                            instrument_id=instrument_id,
                            symbol=symbol,
                            timeframe=timeframe,
                            asset_class=resolved_asset_class,
                            as_of=now_utc,
                        )
                    )
                    if snapshot_inputs is None:
                        meta_snapshot = MetaSnapshotReport(
                            status="skipped",
                            reason="point-in-time volatility/source observations are unavailable",
                        )
                        meta_advisory = MetaAdvisoryReport(
                            status="skipped", reason="no trusted MetaLearner snapshot was persisted"
                        )
                    else:
                        market_context, source_refs = snapshot_inputs
                        try:
                            persisted_snapshot = persist_meta_training_snapshot(
                                engine,
                                messages=snapshot_messages,
                                market=market_context,
                                source_refs=source_refs,
                            )
                            meta_snapshot = MetaSnapshotReport(
                                status="persisted",
                                row_id=persisted_snapshot.row_id,
                                snapshot_sha256=persisted_snapshot.snapshot_sha256,
                            )
                        except Exception as exc:
                            logging.getLogger("aat.intel.meta_snapshot").exception(
                                "MetaLearner snapshot persistence failed for graph run %s",
                                report.graph_run_id,
                            )
                            meta_snapshot = MetaSnapshotReport(
                                status="failed", reason=f"{type(exc).__name__}: {exc}"
                            )
                            meta_advisory = MetaAdvisoryReport(
                                status="skipped", reason="trusted MetaLearner snapshot persistence failed"
                            )

                        if meta_snapshot.status == "persisted":
                            try:
                                active_model = load_active_model(
                                    engine,
                                    name="meta_learner",
                                    instrument_id=instrument_id,
                                    timeframe=timeframe,
                                )
                                if active_model is None:
                                    meta_advisory = MetaAdvisoryReport(
                                        status="unavailable_no_active_model",
                                        reason="no active MetaLearner exists for this instrument/timeframe",
                                    )
                                else:
                                    active_record, _artifact = active_model
                                    meta_model_id = str(active_record.model_id)
                                    meta_model_ref = active_record.model_ref
                                    if (
                                        active_record.instrument_id != instrument_id
                                        or active_record.timeframe != timeframe
                                    ):
                                        meta_advisory = MetaAdvisoryReport(
                                            status="unavailable_scope_mismatch",
                                            reason=(
                                                "active MetaLearner is not scoped to this exact instrument/timeframe"
                                            ),
                                        )
                                    else:
                                        record, meta_learner = load_meta_learner_candidate(
                                            engine, model_id=active_record.model_id
                                        )
                                        meta_model_id = str(record.model_id)
                                        meta_model_ref = record.model_ref
                                        prediction = predict_meta_advisory(
                                            record=record,
                                            learner=meta_learner,
                                            messages=snapshot_messages,
                                            market=market_context,
                                        )
                                        meta_advisory = MetaAdvisoryReport(
                                            status="available",
                                            output=asdict(prediction),
                                        )
                            except Exception as exc:
                                logging.getLogger("aat.intel.meta_advisory").exception(
                                    "MetaLearner advisory inference failed for graph run %s",
                                    report.graph_run_id,
                                )
                                meta_advisory = MetaAdvisoryReport(
                                    status="failed", reason=f"{type(exc).__name__}: {exc}"
                                )
                except Exception as exc:
                    logging.getLogger("aat.intel.meta_snapshot").exception(
                        "MetaLearner snapshot assembly failed for graph run %s",
                        report.graph_run_id,
                    )
                    meta_snapshot = MetaSnapshotReport(status="failed", reason=f"{type(exc).__name__}: {exc}")
                    meta_advisory = MetaAdvisoryReport(
                        status="skipped", reason="trusted MetaLearner snapshot assembly failed"
                    )
    if meta_snapshot.status == "persisted" and meta_snapshot.row_id and market_context is not None:
        try:
            inference_log_id = persist_meta_inference_log(
                engine,
                row_id=meta_snapshot.row_id,
                graph_run_id=report.graph_run_id,
                status=meta_advisory.status,
                messages=snapshot_messages,
                market=market_context,
                model_id=meta_model_id,
                model_ref=meta_model_ref,
                learner=meta_learner,
                output=meta_advisory.output,
            )
            meta_advisory = replace(meta_advisory, inference_log_id=inference_log_id)
        except Exception:
            logging.getLogger("aat.intel.meta_advisory").exception(
                "MetaLearner inference audit persistence failed for graph run %s",
                report.graph_run_id,
            )
            meta_advisory = MetaAdvisoryReport(
                status="failed",
                reason="advisory inference audit persistence failed",
            )
    report = replace(report, meta_snapshot=meta_snapshot, meta_advisory=meta_advisory)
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
        "strategy_candidates": (
            report.strategy_candidates.as_dict() if report.strategy_candidates is not None else None
        ),
        "strategy_runtime": (
            report.strategy_runtime.as_dict() if report.strategy_runtime is not None else None
        ),
        "meta_snapshot": report.meta_snapshot.as_dict() if report.meta_snapshot is not None else None,
        "meta_advisory": report.meta_advisory.as_dict() if report.meta_advisory is not None else None,
    }


def utc_now_iso() -> str:
    return datetime.now(UTC).isoformat()
