"""Phase 0 schema: core, market_data (instruments/bars/ingest), audit, ops.

Revision ID: 0001_phase0
Revises:
"""

from __future__ import annotations

from alembic import op

revision = "0001_phase0"
down_revision = None
branch_labels = None
depends_on = None

SCHEMAS = ("core", "market_data", "audit", "ops")

STATEMENTS: list[str] = [
    # ---------- schemas ----------
    *[f"CREATE SCHEMA IF NOT EXISTS {s}" for s in SCHEMAS],
    # ---------- core (docs/02 §2) ----------
    """
    CREATE TABLE core.investors (
      investor_id      UUID PRIMARY KEY,
      kind             TEXT NOT NULL CHECK (kind IN ('self','third_party')),
      display_name     TEXT NOT NULL,
      country          TEXT NOT NULL,
      created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
      kyc_status       TEXT NOT NULL DEFAULT 'not_required'
                       CHECK (kyc_status IN ('not_required','pending','verified','rejected')),
      is_active        BOOLEAN NOT NULL DEFAULT TRUE
    )
    """,
    """
    CREATE TABLE core.portfolios (
      portfolio_id     UUID PRIMARY KEY,
      investor_id      UUID NOT NULL REFERENCES core.investors,
      name             TEXT NOT NULL,
      base_currency    TEXT NOT NULL DEFAULT 'USD',
      mode             TEXT NOT NULL CHECK (mode IN ('backtest','paper','live')),
      status           TEXT NOT NULL CHECK (status IN ('draft','active','suspended','closed')),
      legal_activation BOOLEAN NOT NULL DEFAULT FALSE,
      legal_activation_ref TEXT,
      created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
      CONSTRAINT legal_activation_requires_ref
        CHECK (legal_activation = FALSE OR legal_activation_ref IS NOT NULL)
    )
    """,
    """
    CREATE TABLE core.accounts (
      account_id       UUID PRIMARY KEY,
      portfolio_id     UUID NOT NULL REFERENCES core.portfolios,
      venue            TEXT NOT NULL,
      venue_account_ref TEXT NOT NULL,
      asset_classes    TEXT[] NOT NULL,
      base_currency    TEXT NOT NULL,
      credentials_ref  TEXT NOT NULL,
      status           TEXT NOT NULL CHECK (status IN ('enabled','disabled','read_only')),
      UNIQUE (venue, venue_account_ref)
    )
    """,
    """
    CREATE TABLE core.risk_policies (
      policy_id        UUID PRIMARY KEY,
      portfolio_id     UUID REFERENCES core.portfolios,
      version          INTEGER NOT NULL,
      effective_from   TIMESTAMPTZ NOT NULL,
      params           JSONB NOT NULL,
      approved_by      TEXT NOT NULL,
      created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
      UNIQUE (portfolio_id, version)
    )
    """,
    """
    CREATE TABLE core.users (
      user_id    UUID PRIMARY KEY,
      email      TEXT NOT NULL UNIQUE,
      mfa_enabled BOOLEAN NOT NULL DEFAULT TRUE,
      created_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE TABLE core.role_bindings (
      user_id         UUID NOT NULL REFERENCES core.users,
      role            TEXT NOT NULL CHECK (role IN ('viewer','trader','risk_admin','compliance','admin')),
      scope_portfolio UUID,
      PRIMARY KEY (user_id, role, scope_portfolio)
    )
    """,
    # ---------- market_data (docs/02 §3) ----------
    """
    CREATE TABLE market_data.instruments (
      instrument_id    UUID PRIMARY KEY,
      symbol           TEXT NOT NULL,
      asset_class      TEXT NOT NULL CHECK (asset_class IN ('forex','equity','etf','crypto')),
      venue            TEXT NOT NULL,
      base_ccy         TEXT,
      quote_ccy        TEXT,
      contract_size    NUMERIC(20,8) NOT NULL DEFAULT 1,
      tick_size        NUMERIC(20,8) NOT NULL,
      lot_step         NUMERIC(20,8) NOT NULL DEFAULT 0.00001,
      min_notional     NUMERIC(20,8) NOT NULL DEFAULT 0,
      tradable         BOOLEAN NOT NULL DEFAULT TRUE,
      UNIQUE (symbol, venue)
    )
    """,
    """
    CREATE TABLE market_data.ingest_runs (
      ingest_run_id    UUID PRIMARY KEY,
      dataset          TEXT NOT NULL,
      source           TEXT NOT NULL,
      started_at       TIMESTAMPTZ NOT NULL,
      finished_at      TIMESTAMPTZ,
      rows_written     BIGINT,
      data_version     TEXT NOT NULL,
      status           TEXT NOT NULL CHECK (status IN ('running','success','failed','partial')),
      notes            TEXT
    )
    """,
    """
    CREATE TABLE market_data.bars (
      instrument_id    UUID NOT NULL REFERENCES market_data.instruments,
      timeframe        TEXT NOT NULL,
      ts               TIMESTAMPTZ NOT NULL,
      open NUMERIC(20,8) NOT NULL,
      high NUMERIC(20,8) NOT NULL,
      low  NUMERIC(20,8) NOT NULL,
      close NUMERIC(20,8) NOT NULL,
      volume NUMERIC(24,8),
      source           TEXT NOT NULL,
      ingest_run_id    UUID NOT NULL REFERENCES market_data.ingest_runs,
      PRIMARY KEY (instrument_id, timeframe, ts)
    )
    """,
    "CREATE INDEX ix_bars_ts ON market_data.bars (ts DESC)",
    # ---------- audit (docs/02 §9) ----------
    """
    CREATE TABLE audit.events (
      seq              BIGSERIAL PRIMARY KEY,
      occurred_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
      actor            TEXT NOT NULL,
      action           TEXT NOT NULL,
      subject_type     TEXT NOT NULL,
      subject_id       TEXT NOT NULL,
      payload          JSONB NOT NULL DEFAULT '{}'::jsonb,
      prev_hash        TEXT NOT NULL,
      hash             TEXT NOT NULL
    )
    """,
    "CREATE INDEX ix_audit_subject ON audit.events (subject_type, subject_id)",
    """
    CREATE OR REPLACE FUNCTION audit.forbid_mutation() RETURNS trigger
    LANGUAGE plpgsql AS $$
    BEGIN
      RAISE EXCEPTION 'audit.events is append-only';
    END
    $$
    """,
    "CREATE TRIGGER audit_events_no_update BEFORE UPDATE OR DELETE ON audit.events "
    "FOR EACH ROW EXECUTE FUNCTION audit.forbid_mutation()",
    # ---------- ops ----------
    """
    CREATE TABLE ops.service_heartbeats (
      service          TEXT PRIMARY KEY,
      state            TEXT NOT NULL CHECK (state IN ('up','degraded','down','no_new_orders')),
      instance         TEXT NOT NULL,
      version          TEXT NOT NULL,
      last_heartbeat_at TIMESTAMPTZ NOT NULL,
      detail           JSONB NOT NULL DEFAULT '{}'::jsonb
    )
    """,
    """
    CREATE TABLE ops.outbox (
      outbox_id        BIGSERIAL PRIMARY KEY,
      subject          TEXT NOT NULL,
      payload          JSONB NOT NULL,
      created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
      published_at     TIMESTAMPTZ
    )
    """,
    "CREATE INDEX ix_outbox_unpublished ON ops.outbox (outbox_id) WHERE published_at IS NULL",
    """
    CREATE TABLE ops.backup_drills (
      drill_id         BIGSERIAL PRIMARY KEY,
      performed_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
      success          BOOLEAN NOT NULL,
      notes            TEXT
    )
    """,
]

# TimescaleDB is optional for local runs without the extension; bars still work as a plain table.
HYPERTABLE = [
    "CREATE EXTENSION IF NOT EXISTS timescaledb",
    "SELECT create_hypertable('market_data.bars', 'ts', chunk_time_interval => INTERVAL '7 days', if_not_exists => TRUE)",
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
    # Raw SQL downgrade: drop in dependency order. Data loss is expected here.
    for table in (
        "ops.backup_drills",
        "ops.outbox",
        "ops.service_heartbeats",
        "audit.events",
        "market_data.bars",
        "market_data.ingest_runs",
        "market_data.instruments",
        "core.role_bindings",
        "core.users",
        "core.risk_policies",
        "core.accounts",
        "core.portfolios",
        "core.investors",
    ):
        op.execute(f"DROP TABLE IF EXISTS {table} CASCADE")
    op.execute("DROP FUNCTION IF EXISTS audit.forbid_mutation()")
    for schema in SCHEMAS:
        op.execute(f"DROP SCHEMA IF EXISTS {schema}")
