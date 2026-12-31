"""Persist immutable, fold-scoped out-of-fold predictions.

Revision ID: 0027_oof_predictions
Revises: 0026_model_training_boundaries
"""
from __future__ import annotations

from alembic import op

revision = "0027_oof_predictions"
down_revision = "0026_model_training_boundaries"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE ml.oof_predictions (
          prediction_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
          row_id UUID NOT NULL REFERENCES ml.meta_training_rows(row_id) ON DELETE RESTRICT,
          model_id UUID NOT NULL REFERENCES ml.models(model_id) ON DELETE RESTRICT,
          model_name TEXT NOT NULL,
          fold_id TEXT NOT NULL,
          source_run_id UUID NOT NULL REFERENCES intel.graph_runs(graph_run_id) ON DELETE RESTRICT,
          model_ref TEXT NOT NULL,
          model_artifact_sha256 TEXT NOT NULL,
          source_data_version TEXT NOT NULL,
          trained_until TIMESTAMPTZ NOT NULL,
          prediction_as_of TIMESTAMPTZ NOT NULL,
          prediction_generated_at TIMESTAMPTZ NOT NULL,
          predictions JSONB NOT NULL,
          prediction_sha256 TEXT NOT NULL,
          created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
          CONSTRAINT oof_predictions_row_model_key UNIQUE (row_id, model_name),
          CONSTRAINT oof_predictions_model_name_check CHECK (model_name IN ('direction', 'regime')),
          CONSTRAINT oof_predictions_temporal_check CHECK (
            trained_until < prediction_as_of
            AND prediction_generated_at >= prediction_as_of
          ),
          CONSTRAINT oof_predictions_artifact_hash_check
            CHECK (model_artifact_sha256 ~ '^[0-9a-f]{64}$'),
          CONSTRAINT oof_predictions_payload_hash_check
            CHECK (prediction_sha256 ~ '^[0-9a-f]{64}$'),
          CONSTRAINT oof_predictions_payload_object_check
            CHECK (jsonb_typeof(predictions) = 'object')
        )
        """
    )
    op.execute(
        """
        CREATE INDEX ix_oof_predictions_fold
          ON ml.oof_predictions (fold_id, model_name, prediction_as_of)
        """
    )
    op.execute(
        """
        CREATE INDEX ix_oof_predictions_source_run
          ON ml.oof_predictions (source_run_id)
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS ml.oof_predictions")
