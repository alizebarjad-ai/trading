"""Integration tests against a real PostgreSQL database (docs/02, docs/08 §3).

Run with: AAT_TEST_DATABASE_URL=postgresql+psycopg://aat:aat@localhost:5432/aat_test uv run pytest tests/integration
Skipped when the variable is not set.
"""

from __future__ import annotations

import os
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from aat_api.main import create_app
from aat_api.repository import SqlCommandCenterRepository
from aat_api.settings import Settings
from aat_data.gateway import DataGateway
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.exc import IntegrityError, ProgrammingError

TEST_DB_URL = os.environ.get("AAT_TEST_DATABASE_URL")

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not TEST_DB_URL, reason="AAT_TEST_DATABASE_URL is not set"),
]


@pytest.fixture(scope="module")
def engine() -> Engine:
    assert TEST_DB_URL is not None
    cfg = Config("infra/migrations/alembic.ini")
    os.environ["AAT_MIGRATION_DATABASE_URL"] = TEST_DB_URL
    command.upgrade(cfg, "head")
    from aat_core.db.session import make_engine

    eng = make_engine(TEST_DB_URL)
    yield eng
    eng.dispose()


def _insert_investor_portfolio(conn: object) -> tuple[str, str]:
    from sqlalchemy.engine import Connection

    assert isinstance(conn, Connection)
    investor_id, portfolio_id = str(uuid4()), str(uuid4())
    conn.execute(
        text(
            "INSERT INTO core.investors (investor_id, kind, display_name, country) VALUES (:i, 'self', 'Test', 'DE')"
        ),
        {"i": investor_id},
    )
    conn.execute(
        text(
            "INSERT INTO core.portfolios (portfolio_id, investor_id, name, mode, status) "
            "VALUES (:p, :i, 'Personal', 'paper', 'draft')"
        ),
        {"p": portfolio_id, "i": investor_id},
    )
    return investor_id, portfolio_id


def test_schema_and_tables_exist(engine: Engine) -> None:
    with engine.connect() as conn:
        rev = conn.execute(text("SELECT version_num FROM alembic_version")).scalar()
        tables = {
            f"{r[0]}.{r[1]}"
            for r in conn.execute(text("SELECT table_schema, table_name FROM information_schema.tables"))
        }
        agent_columns = {
            r[0]
            for r in conn.execute(
                text(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema = 'intel' AND table_name = 'agent_runs'"
                )
            )
        }
        spread_columns = {
            r[0]
            for r in conn.execute(
                text(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema = 'market_data' AND table_name = 'spreads'"
                )
            )
        }
        decision_columns = {
            r[0]
            for r in conn.execute(
                text(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema = 'trading' AND table_name = 'decisions'"
                )
            )
        }
        fill_columns = {
            r[0]
            for r in conn.execute(
                text(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema = 'trading' AND table_name = 'fills'"
                )
            )
        }
        position_columns = {
            r[0]
            for r in conn.execute(
                text(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema = 'trading' AND table_name = 'positions'"
                )
            )
        }
    assert rev == "0038_trade_outcome_learning"
    assert {
        "market_data.derivatives_observations",
        "market_data.order_book_snapshots",
    } <= tables
    assert {
        "market_data.instrument_specs",
        "market_data.instrument_costs",
        "market_data.liquidity_observations",
    } <= tables
    assert "message_envelope" in agent_columns
    assert {"source", "version"} <= spread_columns
    assert {"position_id", "meta_training_row_id", "meta_inference_id"} <= decision_columns
    assert {"fee_reported", "received_at"} <= fill_columns
    assert "entry_decision_id" in position_columns
    assert {
        "core.investors",
        "core.portfolios",
        "core.accounts",
        "core.risk_policies",
        "core.users",
        "core.role_bindings",
        "market_data.instruments",
        "market_data.bars",
        "market_data.ingest_runs",
        "audit.events",
        "audit.chain_verifications",
        "ops.service_heartbeats",
        "ops.outbox",
        "ops.backup_drills",
        "market_data.raw_payloads",
        "market_data.releases",
        "feature_store.feature_sets",
        "feature_store.feature_values",
        "intel.graph_runs",
        "intel.agent_runs",
        "intel.news_items",
        "intel.news_analysis",
        "intel.event_impact_stats",
        "ops.llm_usage",
        "ml.models",
        "ml.evaluations",
        "ml.meta_training_rows",
        "ml.meta_training_labels",
        "ml.oof_predictions",
        "ml.oof_prediction_batches",
        "ml.meta_inference_logs",
        "ml.trade_outcome_attributions",
        "ml.trade_learning_proposals",
        "trading.position_fill_links",
        "trading.position_cost_events",
        "trading.position_cost_coverage",
        "strategy.strategies",
        "strategy.strategy_versions",
        "strategy.backtest_runs",
        "strategy.validation_reports",
        "strategy.deployments",
        "core.portfolio_snapshots",
        "risk.risk_decisions",
        "risk.daily_state",
        "risk.kill_switch",
        "risk.connectivity_status",
        "trading.decisions",
        "trading.orders",
        "trading.order_events",
        "trading.fills",
        "trading.positions",
        "ops.reconciliation_issues",
    } <= tables


def test_spread_source_provenance_round_trips_through_gateway(engine: Engine) -> None:
    instrument_id = str(uuid4())
    symbol = f"TEST-SPREAD-{uuid4().hex[:8]}"
    observed_at = datetime.now(UTC)
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO market_data.instruments "
                "(instrument_id, symbol, asset_class, venue, base_ccy, quote_ccy, "
                "contract_size, tick_size, lot_step, min_notional, tradable, venue_symbol) "
                "VALUES (:id, :symbol, 'forex', 'forexer', 'EUR', 'USD', "
                "100000, 0.00001, 0.01, 0, FALSE, :venue_symbol)"
            ),
            {"id": instrument_id, "symbol": symbol, "venue_symbol": symbol},
        )
        conn.execute(
            text(
                "INSERT INTO market_data.spreads "
                "(instrument_id, ts, bid, ask, spread_bps, received_at, source, version) "
                "VALUES (:id, :ts, 1.1, 1.1002, 1.818, :received, 'forexer_mt5_ticks', 1)"
            ),
            {"id": instrument_id, "ts": observed_at, "received": observed_at},
        )

    try:
        spread = DataGateway(engine).get_spread(
            instrument_id=instrument_id,
            as_of=observed_at,
        )
        assert spread is not None
        assert spread.source == "forexer_mt5_ticks"
        assert spread.version == 1
        assert spread.instrument_id == instrument_id
        assert spread.ts == observed_at
    finally:
        with engine.begin() as conn:
            conn.execute(
                text("DELETE FROM market_data.spreads WHERE instrument_id = :id"), {"id": instrument_id}
            )
            conn.execute(
                text("DELETE FROM market_data.instruments WHERE instrument_id = :id"),
                {"id": instrument_id},
            )


def test_gold_asset_class_is_accepted_by_database(engine: Engine) -> None:
    instrument_id, strategy_id = str(uuid4()), str(uuid4())
    with engine.connect() as conn:
        transaction = conn.begin()
        conn.execute(
            text(
                "INSERT INTO market_data.instruments "
                "(instrument_id, symbol, asset_class, venue, base_ccy, quote_ccy, "
                "contract_size, tick_size, lot_step, min_notional, tradable, venue_symbol) "
                "VALUES (:id, 'XAU-USD', 'gold', 'oanda-demo', 'XAU', 'USD', "
                "100, 0.001, 0.001, 0, FALSE, 'XAU_USD')"
            ),
            {"id": instrument_id},
        )
        conn.execute(
            text(
                "INSERT INTO strategy.strategies "
                "(strategy_id, name, family, asset_class, origin) "
                "VALUES (:id, 'gold-schema-smoke', 'trend_following', 'gold', 'human')"
            ),
            {"id": strategy_id},
        )
        transaction.rollback()


def test_upgrade_is_idempotent(engine: Engine) -> None:
    cfg = Config("infra/migrations/alembic.ini")
    os.environ["AAT_MIGRATION_DATABASE_URL"] = TEST_DB_URL or ""
    command.upgrade(cfg, "head")


def test_legal_activation_requires_reference(engine: Engine) -> None:
    with engine.begin() as conn:
        _, portfolio_id = _insert_investor_portfolio(conn)
    with pytest.raises(IntegrityError), engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE core.portfolios SET legal_activation = TRUE, legal_activation_ref = NULL "
                "WHERE portfolio_id = :p"
            ),
            {"p": portfolio_id},
        )


def test_audit_events_are_append_only(engine: Engine) -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO audit.events (actor, action, subject_type, subject_id, payload, prev_hash, hash) "
                "VALUES ('test', 'test.event', 'order', 'o-1', '{}'::jsonb, repeat('0',64), repeat('a',64))"
            )
        )
    with pytest.raises(ProgrammingError), engine.begin() as conn:
        conn.execute(text("UPDATE audit.events SET actor = 'tampered' WHERE actor = 'test'"))
    with pytest.raises(ProgrammingError), engine.begin() as conn:
        conn.execute(text("DELETE FROM audit.events WHERE actor = 'test'"))


def test_api_status_reads_real_database(engine: Engine) -> None:
    now = datetime.now(UTC)
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO ops.service_heartbeats (service, state, instance, version, last_heartbeat_at, detail) "
                "VALUES (:s, 'up', 'test-1', '0.1.0', :t, '{}'::jsonb) "
                "ON CONFLICT (service) DO UPDATE SET last_heartbeat_at = EXCLUDED.last_heartbeat_at"
            ),
            {"s": f"pytest-{uuid4().hex[:6]}", "t": now},
        )
    settings = Settings(AAT_ENV="paper", DATABASE_URL=TEST_DB_URL)  # type: ignore[call-arg]
    client = TestClient(create_app(settings, SqlCommandCenterRepository(engine)))
    status = client.get("/api/v1/status")
    assert status.status_code == 200
    body = status.json()
    assert body["database"]["reachable"] is True
    assert body["database"]["schema_revision"] == "0038_trade_outcome_learning"
    assert any(s["service"].startswith("pytest-") for s in body["services"])
    assert body["kill_switch"] is None

    overview = client.get("/api/v1/overview").json()
    assert overview["investors"] >= 1
    assert overview["active_strategies"] is None
    assert "forex" not in overview["markets"] or overview["markets"]["forex"]["instruments"] >= 0


def test_liquidity_gateway_is_point_in_time_and_requires_verified_source(engine: Engine) -> None:
    from datetime import timedelta

    instrument_id = str(uuid4())
    symbol = f"TEST-LIQ-{uuid4().hex[:8]}"
    now = datetime.now(UTC)
    visible_at = now - timedelta(minutes=5)
    visible_received = now - timedelta(minutes=4)
    future_received = now + timedelta(minutes=1)
    try:
        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO market_data.instruments "
                    "(instrument_id, symbol, asset_class, venue, base_ccy, quote_ccy, "
                    "contract_size, tick_size, lot_step, min_notional, tradable, venue_symbol) "
                    "VALUES (:id, :symbol, 'forex', 'forexer', 'EUR', 'USD', "
                    "100000, 0.00001, 0.01, 0, FALSE, :venue_symbol)"
                ),
                {"id": instrument_id, "symbol": symbol, "venue_symbol": symbol},
            )
            conn.execute(
                text(
                    "INSERT INTO market_data.liquidity_observations "
                    "(instrument_id, venue, source, methodology, score, unit, observed_at, "
                    "received_at, source_version, verified, metadata) "
                    "VALUES (:id, 'forexer', 'broker_depth_feed', 'top_of_book_depth_v1', "
                    "0.72, 'normalized_score_0_1', :observed, :received, 1, TRUE, "
                    "CAST(:metadata AS jsonb))"
                ),
                {
                    "id": instrument_id,
                    "observed": visible_at,
                    "received": visible_received,
                    "metadata": '{"levels":5}',
                },
            )
            conn.execute(
                text(
                    "INSERT INTO market_data.liquidity_observations "
                    "(instrument_id, venue, source, methodology, score, unit, observed_at, "
                    "received_at, source_version, verified) "
                    "VALUES (:id, 'forexer', 'broker_depth_feed', 'top_of_book_depth_v1', "
                    "0.95, 'normalized_score_0_1', :observed, :received, 1, TRUE)"
                ),
                {"id": instrument_id, "observed": now - timedelta(minutes=1), "received": future_received},
            )
            conn.execute(
                text(
                    "INSERT INTO market_data.liquidity_observations "
                    "(instrument_id, venue, source, methodology, score, unit, observed_at, "
                    "received_at, source_version, verified) "
                    "VALUES (:id, 'forexer', 'unverified_feed', 'unknown_v1', "
                    "0.99, 'normalized_score_0_1', :observed, :received, 1, FALSE)"
                ),
                {
                    "id": instrument_id,
                    "observed": now - timedelta(seconds=30),
                    "received": now - timedelta(seconds=20),
                },
            )

        observation = DataGateway(engine).get_liquidity_observation(
            instrument_id=instrument_id,
            venue="FOREXER",
            as_of=now,
        )
        assert observation is not None
        assert float(observation.score) == pytest.approx(0.72)
        assert observation.source == "broker_depth_feed"
        assert observation.methodology == "top_of_book_depth_v1"
        assert observation.observed_at == visible_at
        assert observation.received_at == visible_received
    finally:
        with engine.begin() as conn:
            conn.execute(
                text("DELETE FROM market_data.liquidity_observations WHERE instrument_id = :id"),
                {"id": instrument_id},
            )
            conn.execute(
                text("DELETE FROM market_data.instruments WHERE instrument_id = :id"),
                {"id": instrument_id},
            )
