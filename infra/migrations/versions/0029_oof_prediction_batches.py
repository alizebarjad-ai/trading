"""Persist exact feature inputs for reproducible OOF prediction verification.

Revision ID: 0029_oof_prediction_batches
Revises: 0028_meta_training_labels
"""
from __future__ import annotations

from alembic import op

revision = "0029_oof_prediction_batches"
down_revision = "0028_meta_training_labels"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE ml.oof_prediction_batches (
          batch_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
          fold_id TEXT NOT NULL,
          source_run_id UUID NOT NULL REFERENCES intel.graph_runs(graph_run_id) ON DELETE RESTRICT,
          source_data_version TEXT NOT NULL,
          direction_model_id UUID NOT NULL REFERENCES ml.models(model_id) ON DELETE RESTRICT,
          regime_model_id UUID NOT NULL REFERENCES ml.models(model_id) ON DELETE RESTRICT,
          prediction_generated_at TIMESTAMPTZ NOT NULL,
          batch_payload JSONB NOT NULL,
          batch_sha256 TEXT NOT NULL,
          created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
          CONSTRAINT oof_prediction_batches_fold_source_key
            UNIQUE (fold_id, source_run_id, source_data_version),
          CONSTRAINT oof_prediction_batches_models_check
            CHECK (direction_model_id <> regime_model_id),
          CONSTRAINT oof_prediction_batches_hash_check
            CHECK (batch_sha256 ~ '^[0-9a-f]{64}$'),
          CONSTRAINT oof_prediction_batches_payload_check
            CHECK (jsonb_typeof(batch_payload) = 'object')
        )
        """
    )
    op.execute(
        """
        CREATE INDEX ix_oof_prediction_batches_models
          ON ml.oof_prediction_batches (direction_model_id, regime_model_id)
        """
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION ml.forbid_oof_prediction_batch_mutation()
        RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          RAISE EXCEPTION 'ml.oof_prediction_batches is append-only';
        END
        $$
        """
    )
    op.execute(
        """
        CREATE TRIGGER oof_prediction_batches_no_update_delete
        BEFORE UPDATE OR DELETE ON ml.oof_prediction_batches
        FOR EACH ROW EXECUTE FUNCTION ml.forbid_oof_prediction_batch_mutation()
        """
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS oof_prediction_batches_no_update_delete ON ml.oof_prediction_batches")
    op.execute("DROP FUNCTION IF EXISTS ml.forbid_oof_prediction_batch_mutation()")
    op.execute("DROP TABLE IF EXISTS ml.oof_prediction_batches")
