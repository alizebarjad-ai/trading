"""Phase 5: trading schema for execution (docs/02 §7, docs/05).

Revision ID: 0013_trading_execution
Revises: 0012_risk_connectivity
"""

from __future__ import annotations

from alembic import op

revision = "0013_trading_execution"
down_revision = "0012_risk_connectivity"
branch_labels = None
depends_on = None

STATEMENTS: list[str] = [
    """
    CREATE TABLE trading.decisions (
      decision_id      UUID PRIMARY KEY,
      strategy_id      UUID NOT NULL,
      strategy_version INTEGER NOT NULL,
      portfolio_id     UUID NOT NULL,
      instrument_id    UUID NOT NULL,
      side             TEXT NOT NULL CHECK (side IN ('buy','sell')),
      intent_type      TEXT NOT NULL CHECK (intent_type IN ('entry','exit','reduce','flatten')),
      signal_bar_ts    TIMESTAMPTZ NOT NULL,
      idempotency_key  TEXT NOT NULL UNIQUE,
      signal           JSONB NOT NULL DEFAULT '{}'::jsonb,
      risk_decision_id UUID NOT NULL,
      quantity         NUMERIC(24,8),
      entry_ref_price  NUMERIC(20,8),
      stop_price       NUMERIC(20,8),
      take_profit      NUMERIC(20,8),
      as_of            TIMESTAMPTZ NOT NULL,
      created_at       TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE TABLE trading.orders (
      order_id         UUID PRIMARY KEY,
      decision_id      UUID NOT NULL REFERENCES trading.decisions,
      account_id       UUID NOT NULL,
      venue_order_id   TEXT,
      symbol           TEXT NOT NULL,
      side             TEXT NOT NULL CHECK (side IN ('buy','sell')),
      order_type       TEXT NOT NULL CHECK (order_type IN ('market','limit','stop','stop_limit')),
      quantity         NUMERIC(24,8) NOT NULL,
      filled_quantity  NUMERIC(24,8) NOT NULL DEFAULT 0,
      limit_price      NUMERIC(20,8),
      stop_price       NUMERIC(20,8),
      time_in_force    TEXT NOT NULL DEFAULT 'GTC',
      reduce_only      BOOLEAN NOT NULL DEFAULT FALSE,
      state            TEXT NOT NULL,
      state_version    INTEGER NOT NULL DEFAULT 1,
      sent_at          TIMESTAMPTZ,
      acked_at         TIMESTAMPTZ,
      closed_at        TIMESTAMPTZ,
      UNIQUE (account_id, venue_order_id)
    )
    """,
    "CREATE UNIQUE INDEX ux_orders_decision_entry ON trading.orders (decision_id) WHERE reduce_only = FALSE",
    "CREATE INDEX ix_orders_account_state ON trading.orders (account_id, state)",
    """
    CREATE TABLE trading.order_events (
      event_id         BIGSERIAL PRIMARY KEY,
      order_id         UUID NOT NULL REFERENCES trading.orders,
      seq              INTEGER NOT NULL,
      event_type       TEXT NOT NULL,
      payload          JSONB NOT NULL DEFAULT '{}'::jsonb,
      occurred_at      TIMESTAMPTZ NOT NULL,
      recorded_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
      UNIQUE (order_id, seq)
    )
    """,
    """
    CREATE TABLE trading.fills (
      fill_id          UUID PRIMARY KEY,
      order_id         UUID NOT NULL REFERENCES trading.orders,
      venue_fill_id    TEXT NOT NULL,
      quantity         NUMERIC(24,8) NOT NULL,
      price            NUMERIC(20,8) NOT NULL,
      fee              NUMERIC(20,8) NOT NULL DEFAULT 0,
      fee_currency     TEXT NOT NULL,
      slippage_bps     NUMERIC(10,4),
      filled_at        TIMESTAMPTZ NOT NULL,
      UNIQUE (order_id, venue_fill_id)
    )
    """,
    """
    CREATE TABLE trading.positions (
      position_id       UUID PRIMARY KEY,
      portfolio_id      UUID NOT NULL,
      account_id        UUID NOT NULL,
      instrument_id     UUID NOT NULL,
      strategy_id       UUID NOT NULL,
      strategy_version  INTEGER NOT NULL,
      side              TEXT NOT NULL CHECK (side IN ('long','short')),
      quantity          NUMERIC(24,8) NOT NULL,
      avg_entry_price   NUMERIC(20,8) NOT NULL,
      stop_price        NUMERIC(20,8) NOT NULL,
      take_profit_price NUMERIC(20,8),
      trailing_config   JSONB,
      state             TEXT NOT NULL,
      opened_at         TIMESTAMPTZ NOT NULL,
      closed_at         TIMESTAMPTZ,
      realized_pnl      NUMERIC(20,8) NOT NULL DEFAULT 0
    )
    """,
    "CREATE UNIQUE INDEX ux_positions_open ON trading.positions "
    "(account_id, instrument_id, strategy_id, strategy_version) WHERE state NOT IN ('CLOSED')",
    "CREATE INDEX ix_positions_portfolio_open ON trading.positions (portfolio_id) WHERE state <> 'CLOSED'",
    "CREATE OR REPLACE FUNCTION trading.forbid_mutation() RETURNS trigger LANGUAGE plpgsql AS $$ "
    "BEGIN RAISE EXCEPTION 'trading.% is append-only', TG_TABLE_NAME; END $$",
    "CREATE TRIGGER order_events_no_update BEFORE UPDATE OR DELETE ON trading.order_events "
    "FOR EACH ROW EXECUTE FUNCTION trading.forbid_mutation()",
    "CREATE TRIGGER fills_no_update BEFORE UPDATE OR DELETE ON trading.fills "
    "FOR EACH ROW EXECUTE FUNCTION trading.forbid_mutation()",
    """
    CREATE TABLE ops.reconciliation_issues (
      issue_id     BIGSERIAL PRIMARY KEY,
      detected_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
      account_id   UUID NOT NULL,
      venue        TEXT NOT NULL,
      issue_type   TEXT NOT NULL,
      subject_id   TEXT NOT NULL,
      severity     TEXT NOT NULL CHECK (severity IN ('P1','P2')),
      detail       JSONB NOT NULL DEFAULT '{}'::jsonb,
      resolved_at  TIMESTAMPTZ,
      resolved_by  TEXT
    )
    """,
    "CREATE INDEX ix_recon_issues_open ON ops.reconciliation_issues (account_id) WHERE resolved_at IS NULL",
]

DOWNGRADE: list[str] = [
    "DROP TABLE IF EXISTS ops.reconciliation_issues",
    "DROP TABLE IF EXISTS trading.positions",
    "DROP TABLE IF EXISTS trading.fills",
    "DROP TABLE IF EXISTS trading.order_events",
    "DROP TABLE IF EXISTS trading.orders",
    "DROP TABLE IF EXISTS trading.decisions",
    "DROP FUNCTION IF EXISTS trading.forbid_mutation()",
    "DROP SCHEMA IF EXISTS trading",
]


def upgrade() -> None:
    op.execute("CREATE SCHEMA IF NOT EXISTS trading")
    for stmt in STATEMENTS:
        op.execute(stmt)


def downgrade() -> None:
    for stmt in DOWNGRADE:
        op.execute(stmt)
