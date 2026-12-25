"""Phase 1 data layer: raw payloads, received_at on bars, releases, feature store, crypto seeds.

Revision ID: 0002_phase1
Revises: 0001_phase0
"""

from __future__ import annotations

from alembic import op

revision = "0002_phase1"
down_revision = "0001_phase0"
branch_labels = None
depends_on = None

BTC_USD = "0194a0b1-0000-7000-8000-000000000001"
ETH_USD = "0194a0e7-0000-7000-8000-000000000002"

STATEMENTS: list[str] = [
    "CREATE SCHEMA IF NOT EXISTS feature_store",
    # --- bars: when the platform learned about the bar (no-lookahead filter) ---
    "ALTER TABLE market_data.bars ADD COLUMN received_at TIMESTAMPTZ NOT NULL DEFAULT now()",
    "CREATE INDEX ix_bars_instrument_tf_ts_received ON market_data.bars (instrument_id, timeframe, ts, received_at)",
    # --- raw layer: immutable source payload (docs/08 layer 1) ---
    """
    CREATE TABLE market_data.raw_payloads (
      payload_id       UUID PRIMARY KEY,
      source           TEXT NOT NULL,
      dataset          TEXT NOT NULL,
      url              TEXT NOT NULL,
      fetched_at       TIMESTAMPTZ NOT NULL,
      content_hash     TEXT NOT NULL,
      body             TEXT NOT NULL,
      ingest_run_id    UUID NOT NULL REFERENCES market_data.ingest_runs
    )
    """,
    "CREATE INDEX ix_raw_payloads_dataset_fetched ON market_data.raw_payloads (dataset, fetched_at DESC)",
    # --- venue symbol mapping ---
    "ALTER TABLE market_data.instruments ADD COLUMN venue_symbol TEXT",
    # --- fund/economic releases with real publish time (docs/02 §3) ---
    """
    CREATE TABLE market_data.releases (
      release_id       UUID PRIMARY KEY,
      instrument_id    UUID REFERENCES market_data.instruments,
      kind             TEXT NOT NULL,
      published_at     TIMESTAMPTZ NOT NULL,
      received_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
      source           TEXT NOT NULL,
      source_url       TEXT,
      payload          JSONB NOT NULL,
      content_hash     TEXT NOT NULL
    )
    """,
    "CREATE INDEX ix_releases_published ON market_data.releases (published_at)",
    # --- feature store (docs/02 §4) ---
    """
    CREATE TABLE feature_store.feature_sets (
      feature_set_id   UUID PRIMARY KEY,
      name             TEXT NOT NULL,
      version          INTEGER NOT NULL,
      definition_hash  TEXT NOT NULL,
      created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
      UNIQUE (name, version)
    )
    """,
    """
    CREATE TABLE feature_store.feature_values (
      feature_set_id   UUID NOT NULL REFERENCES feature_store.feature_sets,
      instrument_id    UUID NOT NULL REFERENCES market_data.instruments,
      ts               TIMESTAMPTZ NOT NULL,
      as_of            TIMESTAMPTZ NOT NULL,
      values           JSONB NOT NULL,
      PRIMARY KEY (feature_set_id, instrument_id, ts)
    )
    """,
    "CREATE INDEX ix_feature_values_ts ON feature_store.feature_values (ts DESC)",
    # --- initial crypto instruments (spot only, Bybit public market data) ---
    f"""
    INSERT INTO market_data.instruments
      (instrument_id, symbol, asset_class, venue, base_ccy, quote_ccy,
       contract_size, tick_size, lot_step, min_notional, tradable, venue_symbol)
    VALUES
      ('{BTC_USD}', 'BTC-USD', 'crypto', 'bybit', 'BTC', 'USD', 1, 0.01, 0.00001, 10, TRUE, 'BTCUSDT'),
      ('{ETH_USD}', 'ETH-USD', 'crypto', 'bybit', 'ETH', 'USD', 1, 0.01, 0.00001, 10, TRUE, 'ETHUSDT')
    ON CONFLICT (instrument_id) DO NOTHING
    """,
]

HYPERTABLE = [
    "SELECT create_hypertable('feature_store.feature_values', 'ts', chunk_time_interval => INTERVAL '30 days', if_not_exists => TRUE)",
]


def upgrade() -> None:
    for stmt in STATEMENTS:
        op.execute(stmt)
    bind = op.get_bind()
    ext = bind.exec_driver_sql("SELECT 1 FROM pg_available_extensions WHERE name = 'timescaledb'").scalar()
    if ext:
        for stmt in HYPERTABLE:
            bind.exec_driver_sql(stmt)


def downgrade() -> None:
    op.execute("DELETE FROM market_data.instruments WHERE instrument_id IN "
               f"('{BTC_USD}', '{ETH_USD}')")
    op.execute("DROP TABLE IF EXISTS feature_store.feature_values")
    op.execute("DROP TABLE IF EXISTS feature_store.feature_sets")
    op.execute("DROP SCHEMA IF EXISTS feature_store")
    op.execute("DROP TABLE IF EXISTS market_data.releases")
    op.execute("ALTER TABLE market_data.instruments DROP COLUMN IF EXISTS venue_symbol")
    op.execute("DROP TABLE IF EXISTS market_data.raw_payloads")
    op.execute("DROP INDEX IF EXISTS ix_bars_instrument_tf_ts_received")
    op.execute("ALTER TABLE market_data.bars DROP COLUMN IF EXISTS received_at")
