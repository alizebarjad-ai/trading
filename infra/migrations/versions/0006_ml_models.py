"""Phase 2: ml schema with versioned models and evaluation reports (Brier, calibration).

Revision ID: 0006_ml_models
Revises: 0005_intel_runs
"""

from __future__ import annotations

from alembic import op

revision = "0006_ml_models"
down_revision = "0005_intel_runs"
branch_labels = None
depends_on = None

STATEMENTS: list[str] = [
    "CREATE SCHEMA IF NOT EXISTS ml",
    """
    CREATE TABLE ml.models (
      model_id      UUID PRIMARY KEY,
      name          TEXT NOT NULL,
      version       INTEGER NOT NULL,
      purpose       TEXT NOT NULL,
      model_ref     TEXT NOT NULL,
      trained_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
      instrument_id UUID REFERENCES market_data.instruments,
      timeframe     TEXT,
      params        JSONB NOT NULL DEFAULT '{}'::jsonb,
      artifact      BYTEA NOT NULL,
      active        BOOLEAN NOT NULL DEFAULT TRUE,
      UNIQUE (name, version)
    )
    """,
    "CREATE INDEX ix_ml_models_lookup ON ml.models (name, instrument_id, timeframe) WHERE active",
    """
    CREATE TABLE ml.evaluations (
      evaluation_id  UUID PRIMARY KEY,
      model_id       UUID NOT NULL REFERENCES ml.models,
      evaluated_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
      n_train        INTEGER,
      n_calibration  INTEGER,
      n_test         INTEGER,
      metrics        JSONB NOT NULL,
      report         JSONB NOT NULL
    )
    """,
    "CREATE INDEX ix_ml_evaluations_model ON ml.evaluations (model_id, evaluated_at DESC)",
]


def upgrade() -> None:
    for stmt in STATEMENTS:
        op.execute(stmt)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS ml.evaluations")
    op.execute("DROP TABLE IF EXISTS ml.models")
    op.execute("DROP SCHEMA IF EXISTS ml")
