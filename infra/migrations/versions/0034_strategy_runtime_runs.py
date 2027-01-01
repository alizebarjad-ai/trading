"""Persist point-in-time analytical strategy runtime results.

Revision ID: 0034_strategy_runtime_runs
Revises: 0033_taker_flow_kind
"""

from __future__ import annotations

from alembic import op

revision = "0034_strategy_runtime_runs"
down_revision = "0033_taker_flow_kind"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE intel.strategy_runtime_runs (
          graph_run_id UUID PRIMARY KEY REFERENCES intel.graph_runs(graph_run_id) ON DELETE CASCADE,
          instrument_id UUID NOT NULL REFERENCES market_data.instruments(instrument_id),
          timeframe TEXT NOT NULL,
          as_of TIMESTAMPTZ NOT NULL,
          runtime_version TEXT NOT NULL,
          status TEXT NOT NULL CHECK (status IN ('ready', 'degraded', 'blocked')),
          data_ts TIMESTAMPTZ,
          data_snapshot_hash CHAR(64),
          discovered_count INTEGER NOT NULL CHECK (discovered_count >= 0),
          candidate_count INTEGER NOT NULL CHECK (
            candidate_count >= 0 AND candidate_count <= discovered_count
          ),
          result JSONB NOT NULL,
          created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
          CHECK (
            data_snapshot_hash IS NULL
            OR data_snapshot_hash ~ '^[0-9a-f]{64}$'
          )
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_strategy_runtime_instrument_as_of "
        "ON intel.strategy_runtime_runs (instrument_id, as_of DESC)"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS intel.ix_strategy_runtime_instrument_as_of")
    op.execute("DROP TABLE IF EXISTS intel.strategy_runtime_runs")
