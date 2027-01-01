"""Integration tests: analysis graph on real stored bars for all three markets + PostgreSQL checkpointer.

Needs a real PostgreSQL: AAT_TEST_DATABASE_URL=postgresql+psycopg://aat:aat@localhost:5432/aat_test
"""

from __future__ import annotations

import math
import os
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from aat_core.config.constants import AgentName, AgentStatus
from aat_core.contracts.agent import (
    CorrelationPayload,
    DirectionalProbabilities,
    MarketRegimePayload,
    TechnicalPayload,
)
from aat_core.db.session import make_engine
from aat_data.canonical import Bar
from aat_data.features import get_features
from aat_data.gateway import DataGateway
from aat_data.ingest import RawCapture, ingest_bars
from aat_intel.graph.checkpoint import postgres_checkpointer
from aat_intel.service import analyze, resolve_instrument, state_payload
from aat_ml.meta_features import MetaMarketContext
from aat_ml.meta_training_data import load_persisted_meta_agent_messages
from aat_ml.registry import activate_model
from aat_ml.train import train_symbol
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, text

from tests.fixtures_news import seed_news
from tests.fixtures_releases import seed_macro_calendar, seed_releases

TEST_DB_URL = os.environ.get("AAT_TEST_DATABASE_URL")

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not TEST_DB_URL, reason="AAT_TEST_DATABASE_URL is not set"),
]

TF = "1h"
AS_OF = datetime(2026, 11, 10, 12, 30, 0, tzinfo=UTC)
N_BARS = 150
SYMBOLS = ("BTC-USD", "EUR-USD", "AAPL")
SYMBOL_VENUES = {"BTC-USD": "bybit", "EUR-USD": "yahoo", "AAPL": "yahoo"}


@pytest.fixture(scope="module")
def engine() -> Iterator[Engine]:
    assert TEST_DB_URL is not None
    os.environ["AAT_MIGRATION_DATABASE_URL"] = TEST_DB_URL
    command.upgrade(Config("infra/migrations/alembic.ini"), "head")
    eng = make_engine(TEST_DB_URL)
    # create LangGraph checkpoint tables if missing, then clean all analysis state
    with postgres_checkpointer(TEST_DB_URL):
        pass
    with eng.begin() as conn:
        conn.execute(
            text(
                "DELETE FROM ml.meta_training_rows; DELETE FROM intel.agent_runs; DELETE FROM intel.graph_runs; "
                "DELETE FROM checkpoints; DELETE FROM checkpoint_writes; DELETE FROM checkpoint_blobs;"
            )
        )
        conn.execute(
            text(
                "DELETE FROM feature_store.feature_values WHERE timeframe = :tf AND feature_set_id IN "
                "(SELECT feature_set_id FROM feature_store.feature_sets WHERE name = 'correlation_v2')"
            ),
            {"tf": TF},
        )
    yield eng
    eng.dispose()


def _bars(step: float) -> list[Bar]:
    """Hourly bars ending at AS_OF (last close == AS_OF)."""
    first_open = AS_OF - timedelta(hours=N_BARS)
    out: list[Bar] = []
    for i in range(N_BARS):
        ts = first_open + timedelta(hours=i + 1)
        price = 100.0 + i * step + 0.05 * math.sin(i)
        out.append(
            Bar(
                ts=ts,
                open=Decimal(str(round(price - step / 2, 6))),
                high=Decimal(str(round(price + 0.3, 6))),
                low=Decimal(str(round(price - 0.3, 6))),
                close=Decimal(str(round(price, 6))),
                volume=Decimal("1000"),
            )
        )
    return out


@pytest.fixture(scope="module")
def seeded(engine: Engine) -> dict[str, str]:
    """Ingest synthetic 1h bars for one instrument of each market; return symbol -> instrument_id."""
    ids: dict[str, str] = {}
    with engine.begin() as conn:
        conn.execute(
            text("DELETE FROM market_data.bars WHERE timeframe = :tf AND ts >= :start"),
            {"tf": TF, "start": AS_OF - timedelta(days=60)},
        )
    for symbol, step in zip(SYMBOLS, (0.4, 0.2, -0.3), strict=True):
        ref = resolve_instrument(engine, symbol, venue=SYMBOL_VENUES[symbol])
        assert ref is not None, symbol
        ids[symbol] = ref.instrument_id
        bars = _bars(step)
        ingest_bars(
            engine,
            source="test",
            venue=ref.venue,
            instrument_id=ref.instrument_id,
            timeframe=TF,
            bars=bars,
            raw_captures=[RawCapture(url="test://synthetic", body=symbol, fetched_at=bars[0].ts)],
            now=bars[-1].ts + timedelta(seconds=1),
        )
    # Real-time arrival: each bar became known at its close time, so an analysis
    # with `as_of` in the middle of the series sees only bars closed by then.
    with engine.begin() as conn:
        conn.execute(text("UPDATE market_data.bars SET received_at = ts WHERE timeframe = :tf"), {"tf": TF})
        conn.execute(text("DELETE FROM ml.evaluations"))
        conn.execute(text("DELETE FROM ml.models"))
    # Train and register HMM + calibrated LightGBM for the seeded instruments so
    # the analysis graph runs with real models.
    for symbol in SYMBOLS:
        ref = resolve_instrument(engine, symbol, venue=SYMBOL_VENUES[symbol])
        assert ref is not None, symbol
        entry = train_symbol(
            engine,
            symbol,
            TF,
            now=AS_OF + timedelta(days=1),
            venue=ref.venue,
        )
        assert "skipped" not in entry["regime_hmm"], entry["regime_hmm"]
        assert "skipped" not in entry["direction_lgbm"], entry["direction_lgbm"]
        # This fixture represents models that have already passed promotion.
        # Production training now writes inactive candidates only.
        activate_model(
            engine,
            model_id=entry["regime_hmm"]["model_id"],
            metrics={
                "n_obs": entry["regime_hmm"]["n_obs"],
                "state_to_regime": entry["regime_hmm"]["state_to_regime"],
            },
        )
        activate_model(
            engine,
            model_id=entry["direction_lgbm"]["model_id"],
            metrics=entry["direction_lgbm"]["metrics"],
        )
    # Macro (FRED), AAPL fundamentals (SEC) and news visible at AS_OF.
    seed_releases(engine, now=AS_OF)
    seed_macro_calendar(engine, now=AS_OF)
    seed_news(engine, now=AS_OF, symbols=list(SYMBOLS))
    return ids


@pytest.mark.parametrize("symbol", SYMBOLS)
def test_analysis_produces_structured_output_for_each_market(
    engine: Engine, seeded: dict[str, str], symbol: str
) -> None:
    instrument_ref = resolve_instrument(engine, symbol, venue=SYMBOL_VENUES[symbol])
    assert instrument_ref is not None
    decision_as_of = AS_OF + timedelta(minutes=1)
    market_context = MetaMarketContext(
        instrument=symbol,
        instrument_id=seeded[symbol],
        asset_class=instrument_ref.asset_class,
        timeframe=TF,
        volatility=0.01,
    )
    source_refs = {
        "volatility": {
            "source": "tests.synthetic_bars.rolling_volatility",
            "observation_id": f"synthetic-volatility:{symbol}:{AS_OF.isoformat()}",
            "venue": instrument_ref.venue,
            "instrument_id": seeded[symbol],
            "unit": "fractional_return",
            "value": 0.01,
            "observed_at": AS_OF,
            "received_at": AS_OF,
            "metadata": {"fixture": "synthetic_bars"},
        }
    }
    report = analyze(
        engine,
        instrument_id=seeded[symbol],
        symbol=symbol,
        venue=SYMBOL_VENUES[symbol],
        timeframe=TF,
        as_of=decision_as_of,
        meta_market_context=market_context,
        meta_source_refs=source_refs,
    )
    assert report.status == AgentStatus.OK.value
    assert report.stale_bars == 0
    assert report.meta_snapshot is not None
    assert report.meta_snapshot.status == "persisted"
    assert report.meta_snapshot.row_id is not None
    assert report.meta_snapshot.snapshot_sha256 is not None
    assert report.meta_advisory is not None
    assert report.meta_advisory.status == "unavailable_no_active_model"
    assert report.meta_advisory.execution_allowed is False
    assert report.strategy_candidates is not None
    session_payload = report.messages[AgentName.SESSION.value].payload["strategy_candidates"]
    candidate_payload = state_payload(report)["strategy_candidates"]
    if session_payload["available"] is True:
        assert report.strategy_candidates.status in {"ready", "empty"}
    else:
        assert report.strategy_candidates.status == "blocked"
    assert candidate_payload["execution_allowed"] is False
    assert all(item["execution_allowed"] is False for item in candidate_payload["candidates"])
    assert report.strategy_runtime is not None
    runtime_payload = state_payload(report)["strategy_runtime"]
    assert runtime_payload["execution_allowed"] is False
    assert all(item["execution_allowed"] is False for item in runtime_payload["candidates"])
    if symbol == "AAPL":
        assert runtime_payload["status"] == "blocked"
        assert runtime_payload["candidate_count"] == 0
    else:
        assert runtime_payload["status"] == "degraded"
        assert runtime_payload["discovered_count"] == 12
    with engine.connect() as conn:
        stored_runtime = (
            conn.execute(
                text(
                    "SELECT status, result FROM intel.strategy_runtime_runs "
                    "WHERE graph_run_id = :graph_run_id"
                ),
                {"graph_run_id": report.graph_run_id},
            )
            .mappings()
            .one()
        )
    assert stored_runtime["status"] == runtime_payload["status"]
    assert stored_runtime["result"]["data_snapshot_hash"] == runtime_payload["data_snapshot_hash"]
    payload = state_payload(report)
    assert payload["meta_snapshot"]["status"] == "persisted"
    assert payload["meta_advisory"]["execution_allowed"] is False
    persisted_messages = load_persisted_meta_agent_messages(
        engine,
        graph_run_id=report.graph_run_id,
        instrument_id=seeded[symbol],
        timeframe=TF,
        as_of=report.as_of,
    )
    assert {message.agent.value for message in persisted_messages} == {
        AgentName.TECHNICAL.value,
        AgentName.MARKET_REGIME.value,
        AgentName.DIRECTION_MODEL.value,
    }
    with engine.connect() as conn:
        stored_snapshot = conn.execute(
            text(
                "SELECT snapshot_sha256 FROM ml.meta_training_rows "
                "WHERE graph_run_id = :graph_run_id AND instrument_id = :instrument_id AND timeframe = :timeframe"
            ),
            {"graph_run_id": report.graph_run_id, "instrument_id": seeded[symbol], "timeframe": TF},
        ).scalar_one()
    assert stored_snapshot == report.meta_snapshot.snapshot_sha256
    expected_agents = {
        AgentName.TECHNICAL.value,
        AgentName.MARKET_REGIME.value,
        AgentName.DIRECTION_MODEL.value,
        AgentName.MACRO.value,
        AgentName.NEWS.value,
        AgentName.EVENT_RISK.value,
        AgentName.PRICE_ACTION.value,
        AgentName.SESSION.value,
        AgentName.SENTIMENT.value,
        AgentName.CORRELATION.value,
    }
    if symbol == "BTC-USD":
        expected_agents.add(AgentName.DERIVATIVES.value)
        assert report.messages[AgentName.DERIVATIVES.value].status is AgentStatus.DEGRADED
        assert report.chief_message is not None
        assert report.chief_message.payload["optional_degraded_agents"] == [AgentName.DERIVATIVES.value]
        assert report.chief_message.payload["derivatives_context"]["status"] == AgentStatus.DEGRADED.value
    if symbol == "AAPL":
        expected_agents.add(AgentName.FUNDAMENTAL.value)
    assert set(report.messages) == expected_agents
    assert report.messages[AgentName.MACRO.value].status is AgentStatus.OK
    assert report.messages[AgentName.NEWS.value].status is AgentStatus.OK
    assert report.messages[AgentName.EVENT_RISK.value].status is AgentStatus.OK
    assert report.messages[AgentName.SENTIMENT.value].status is AgentStatus.OK
    session = report.messages[AgentName.SESSION.value]
    assert session.status is AgentStatus.OK
    assert session.payload["directional_vote_input"] is False
    assert session.payload["provenance"]["future_bars_excluded"] is True
    price_action = report.messages[AgentName.PRICE_ACTION.value]
    assert price_action.status is AgentStatus.OK
    assert price_action.payload["directional_vote_input"] is False
    assert price_action.payload["provenance"]["future_bars_excluded"] is True
    if symbol == "AAPL":
        assert report.messages[AgentName.FUNDAMENTAL.value].status is AgentStatus.OK
    tech = TechnicalPayload.model_validate(report.messages[AgentName.TECHNICAL.value].payload)
    regime_msg = report.messages[AgentName.MARKET_REGIME.value]
    regime = MarketRegimePayload.model_validate(regime_msg.payload)
    assert regime_msg.model_ref is not None and regime_msg.model_ref.startswith("hmm:gaussian:5:v1:")
    dir_msg = report.messages[AgentName.DIRECTION_MODEL.value]
    assert dir_msg.model_ref is not None and dir_msg.model_ref.startswith("lgbm:multiclass:isotonic:v1:")
    DirectionalProbabilities.model_validate(dir_msg.payload)
    corr = CorrelationPayload.model_validate(report.messages[AgentName.CORRELATION.value].payload)
    assert corr.regime_conditioned == regime.regime.value
    assert corr.last_bar_ts == AS_OF
    assert report.chief_message is not None
    chief = report.chief_message
    assert chief.status is AgentStatus.OK
    vote = DirectionalProbabilities.model_validate(chief.payload["summary"])
    assert abs(vote.probability_up + vote.probability_down + vote.probability_flat - 1.0) < 1e-6
    assert chief.payload["direction"] == vote.direction
    assert chief.payload["regime"] == regime.regime.value
    assert "direction_model" in chief.payload["sources"]
    assert chief.payload["model_ref"] == dir_msg.model_ref
    assert chief.payload["event_risk"]["execution_enforced"] is False
    correlation_context = chief.payload["correlation"]
    assert (
        correlation_context["matrix_ref"]
        == report.messages[AgentName.CORRELATION.value].payload["matrix_ref"]
    )
    for pair in correlation_context["top_pairs"]:
        assert pair["a"] in {"BTC-USD", "EUR-USD", "AAPL"}
        assert pair["b"] in {"BTC-USD", "EUR-USD", "AAPL"}
        assert pair["a_instrument_id"] in seeded.values()
        assert pair["b_instrument_id"] in seeded.values()
        assert pair["a_venue"] in {"bybit", "yahoo"}
        assert pair["b_venue"] in {"bybit", "yahoo"}
    if symbol == "BTC-USD":
        assert tech.trend_direction == "up"
    if symbol == "AAPL":
        assert tech.trend_direction == "down"


def test_run_is_persisted_and_checkpointed_in_postgres(engine: Engine, seeded: dict[str, str]) -> None:
    report = analyze(
        engine,
        instrument_id=seeded["EUR-USD"],
        symbol="EUR-USD",
        timeframe=TF,
        as_of=AS_OF + timedelta(minutes=1),
    )
    with engine.connect() as conn:
        run = conn.execute(
            text("SELECT status, stale_bars, chief_message FROM intel.graph_runs WHERE graph_run_id = :id"),
            {"id": report.graph_run_id},
        ).one()
        agent_rows = conn.execute(
            text(
                "SELECT agent, status, latency_ms, message_envelope FROM intel.agent_runs "
                "WHERE graph_run_id = :id ORDER BY agent"
            ),
            {"id": report.graph_run_id},
        ).all()
        checkpoints = conn.execute(
            text("SELECT count(*) FROM checkpoints WHERE thread_id = :t"), {"t": report.graph_run_id}
        ).scalar_one()
        steps = conn.execute(
            text("SELECT count(DISTINCT checkpoint_id) FROM checkpoints WHERE thread_id = :t"),
            {"t": report.graph_run_id},
        ).scalar_one()
    assert run.status == "ok"
    assert run.stale_bars == 0
    assert run.chief_message["payload"]["direction"] in {"up", "down", "flat"}
    assert [(r[0], r[1]) for r in agent_rows] == [
        (AgentName.CORRELATION.value, "ok"),
        (AgentName.DIRECTION_MODEL.value, "ok"),
        (AgentName.EVENT_RISK.value, "ok"),
        (AgentName.MACRO.value, "ok"),
        (AgentName.MARKET_REGIME.value, "ok"),
        (AgentName.NEWS.value, "ok"),
        (AgentName.PRICE_ACTION.value, "ok"),
        (AgentName.SENTIMENT.value, "ok"),
        (AgentName.SESSION.value, "ok"),
        (AgentName.TECHNICAL.value, "ok"),
    ]
    # Latency is recorded for every agent run.
    assert all(r.latency_ms is not None and r.latency_ms >= 0 for r in agent_rows)
    assert all(r.message_envelope is not None for r in agent_rows)
    technical_envelope = next(r.message_envelope for r in agent_rows if r.agent == AgentName.TECHNICAL.value)
    assert technical_envelope["confidence"] == report.messages[AgentName.TECHNICAL.value].confidence
    assert technical_envelope["horizon"] == report.messages[AgentName.TECHNICAL.value].horizon
    assert "evidence" in technical_envelope and "agent_version" in technical_envelope
    with engine.connect() as conn:
        snapshots = (
            conn.execute(
                text(
                    "SELECT market_context, source_refs FROM ml.meta_training_rows "
                    "WHERE graph_run_id = :graph_run_id"
                ),
                {"graph_run_id": report.graph_run_id},
            )
            .mappings()
            .all()
        )
    assert len(snapshots) == 1
    assert snapshots[0]["market_context"]["volatility"] >= 0
    assert "volatility" in snapshots[0]["source_refs"]
    assert snapshots[0]["source_refs"]["volatility"]["instrument_id"] == seeded["EUR-USD"]
    assert snapshots[0]["market_context"]["liquidity"] is None
    assert snapshots[0]["market_context"]["transaction_cost"] is None

    restored = load_persisted_meta_agent_messages(
        engine,
        graph_run_id=report.graph_run_id,
        instrument_id=seeded["EUR-USD"],
        timeframe=TF,
        as_of=report.as_of,
    )
    assert [message.agent.value for message in restored] == [
        AgentName.TECHNICAL.value,
        AgentName.MARKET_REGIME.value,
        AgentName.DIRECTION_MODEL.value,
    ]
    assert all(
        message.model_dump(mode="json") == report.messages[message.agent.value].model_dump(mode="json")
        for message in restored
    )
    assert report.latencies[AgentName.TECHNICAL.value] >= 0
    # one checkpoint per super-step: freshness gate, fan-out, chief -> at least 3
    assert checkpoints >= 3
    assert steps >= 3


def test_correlation_matrix_is_stored_in_feature_store(engine: Engine, seeded: dict[str, str]) -> None:
    report = analyze(
        engine,
        instrument_id=seeded["BTC-USD"],
        symbol="BTC-USD",
        timeframe=TF,
        as_of=AS_OF + timedelta(minutes=1),
    )
    corr = CorrelationPayload.model_validate(report.messages[AgentName.CORRELATION.value].payload)
    assert report.chief_message is not None
    assert report.chief_message.payload["correlation"]["matrix_ref"] == corr.matrix_ref
    assert set(corr.instrument_ids.values()) == set(seeded.values())
    assert set(corr.instrument_symbols) == set(corr.instruments)
    assert set(corr.instrument_venues) == set(corr.instruments)
    for instrument_key in corr.instruments:
        rows = get_features(
            engine,
            instrument_id=corr.instrument_ids[instrument_key],
            timeframe=TF,
            as_of=AS_OF + timedelta(minutes=5),
            name="correlation_v2",
            version=2,
        )
        matching = [r for r in rows if r["ts"].astimezone(UTC) == AS_OF]
        assert len(matching) == 1
        stored = matching[0]["values"]
        for other_key in corr.instruments:
            if other_key != instrument_key:
                assert stored[f"corr:{other_key}"] == corr.matrix[instrument_key][other_key]


def test_freshness_gate_from_real_data(engine: Engine, seeded: dict[str, str]) -> None:
    # 5 hours after the last bar closed: stale_bars >= 5 > 2 -> run fails, no analysis
    stale_as_of = AS_OF + timedelta(hours=5, minutes=1)
    report = analyze(
        engine, instrument_id=seeded["BTC-USD"], symbol="BTC-USD", timeframe=TF, as_of=stale_as_of
    )
    assert report.status == AgentStatus.FAILED.value
    assert "DATA_STALE" in (report.error or "")
    assert report.stale_bars == 5
    assert report.messages == {}
    # ... and the failure is recorded for traceability
    with engine.connect() as conn:
        row = conn.execute(
            text("SELECT status, error FROM intel.graph_runs WHERE graph_run_id = :id"),
            {"id": report.graph_run_id},
        ).one()
    assert row.status == "failed" and "DATA_STALE" in row.error

    # unknown instrument/timeframe with no bars at all also fails
    gw = DataGateway(engine)
    assert gw.latest_bar_ts(instrument_id=seeded["BTC-USD"], timeframe="4h", as_of=AS_OF) is None
    empty = analyze(engine, instrument_id=seeded["BTC-USD"], symbol="BTC-USD", timeframe="4h", as_of=AS_OF)
    assert empty.status == AgentStatus.FAILED.value and "DATA_STALE" in (empty.error or "")


def test_analysis_does_not_see_bars_after_as_of(engine: Engine, seeded: dict[str, str]) -> None:
    """No look-ahead: an earlier as_of never reads the later bars, so the run is stale and fails."""
    early_as_of = AS_OF - timedelta(hours=10)
    report = analyze(engine, instrument_id=seeded["AAPL"], symbol="AAPL", timeframe=TF, as_of=early_as_of)
    assert report.stale_bars == 0  # a bar closed exactly at early_as_of exists
    # the technical message must only use bars up to early_as_of
    tech = report.messages[AgentName.TECHNICAL.value]
    assert tech.status is AgentStatus.OK
    assert all(ev.published_at is not None and ev.published_at <= early_as_of for ev in tech.evidence)
