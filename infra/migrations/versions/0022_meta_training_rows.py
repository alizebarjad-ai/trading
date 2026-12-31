"""Persist point-in-time MetaLearner training snapshots.

Revision ID: 0022_meta_training_rows
Revises: 0021_news_sentiment_confidence
"""
from __future__ import annotations

from alembic import op

revision = "0022_meta_training_rows"
down_revision = "0021_news_sentiment_confidence"
branch_labels = None
depends_on = None

STATEMENTS = [
    """
    CREATE TABLE ml.meta_training_rows (
      row_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
      graph_run_id UUID NOT NULL REFERENCES intel.graph_runs(graph_run_id),
      instrument_id UUID NOT NULL REFERENCES market_data.instruments(instrument_id),
      instrument TEXT NOT NULL,
      asset_class TEXT NOT NULL,
      timeframe TEXT NOT NULL,
      as_of TIMESTAMPTZ NOT NULL,
      agent_messages JSONB NOT NULL,
      market_context JSONB NOT NULL,
      feature_row JSONB NOT NULL,
      source_refs JSONB NOT NULL,
      snapshot_sha256 TEXT NOT NULL,
      label SMALLINT,
      label_end_at TIMESTAMPTZ,
      oof_eligible BOOLEAN,
      created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
      CONSTRAINT meta_training_rows_label_check CHECK (label IS NULL OR label IN (0, 1)),
      CONSTRAINT meta_training_rows_label_window_check
        CHECK (label_end_at IS NULL OR label_end_at >= as_of),
      CONSTRAINT meta_training_rows_oof_label_check
        CHECK (label IS NULL OR oof_eligible IS NOT NULL),
      CONSTRAINT meta_training_rows_snapshot_key
        UNIQUE (graph_run_id, instrument_id, timeframe),
      CONSTRAINT meta_training_rows_hash_check
        CHECK (snapshot_sha256 ~ '^[0-9a-f]{64}$')
    )
    """,
    """
    CREATE INDEX ix_meta_training_rows_scope_asof
      ON ml.meta_training_rows (instrument_id, timeframe, as_of)
    """,
    """
    CREATE INDEX ix_meta_training_rows_unlabeled
      ON ml.meta_training_rows (as_of)
      WHERE label IS NULL
    """,
]

def upgrade() -> None:
    for statement in STATEMENTS:
        op.execute(statement)

def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS ml.meta_training_rows")
