"""Phase 2: intel schema with graph runs and agent run records (docs/02 §5).

Revision ID: 0005_intel_runs
Revises: 0004_yahoo_assets
"""

from __future__ import annotations

from alembic import op

revision = "0005_intel_runs"
down_revision = "0004_yahoo_assets"
branch_labels = None
depends_on = None

STATEMENTS: list[str] = [
    "CREATE SCHEMA IF NOT EXISTS intel",
    """
    CREATE TABLE intel.graph_runs (
      graph_run_id     UUID PRIMARY KEY,
      instrument_id    UUID NOT NULL REFERENCES market_data.instruments,
      timeframe        TEXT NOT NULL,
      as_of            TIMESTAMPTZ NOT NULL,
      status           TEXT NOT NULL CHECK (status IN ('ok','degraded','failed')),
      error            TEXT,
      stale_bars       INTEGER,
      chief_message    JSONB,
      created_at       TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    "CREATE INDEX ix_graph_runs_instrument_as_of ON intel.graph_runs (instrument_id, as_of DESC)",
    """
    CREATE TABLE intel.agent_runs (
      run_id           UUID PRIMARY KEY,
      agent            TEXT NOT NULL,
      graph_run_id     UUID NOT NULL,
      as_of            TIMESTAMPTZ NOT NULL,
      input_refs       JSONB NOT NULL,
      output           JSONB NOT NULL,
      schema_version   TEXT NOT NULL,
      model_ref        TEXT,
      status           TEXT NOT NULL CHECK (status IN ('ok','degraded','failed')),
      latency_ms       INTEGER,
      token_cost       NUMERIC(12,6),
      created_at       TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    "CREATE INDEX ix_agent_runs_graph ON intel.agent_runs (graph_run_id)",
]


def upgrade() -> None:
    for stmt in STATEMENTS:
        op.execute(stmt)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS intel.agent_runs")
    op.execute("DROP TABLE IF EXISTS intel.graph_runs")
    op.execute("DROP SCHEMA IF EXISTS intel")
