"""Persist immutable, policy-versioned MetaLearner outcome labels.

Revision ID: 0028_meta_training_labels
Revises: 0027_oof_predictions
"""
from __future__ import annotations

from alembic import op

revision = "0028_meta_training_labels"
down_revision = "0027_oof_predictions"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE ml.meta_training_labels (
          label_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
          row_id UUID NOT NULL REFERENCES ml.meta_training_rows(row_id) ON DELETE RESTRICT,
          policy_name TEXT NOT NULL,
          policy_version INTEGER NOT NULL,
          policy_sha256 TEXT NOT NULL,
          horizon_seconds INTEGER NOT NULL,
          entry_at TIMESTAMPTZ NOT NULL,
          exit_at TIMESTAMPTZ NOT NULL,
          entry_price NUMERIC(28,12) NOT NULL,
          exit_price NUMERIC(28,12) NOT NULL,
          side TEXT NOT NULL,
          gross_return NUMERIC(20,12) NOT NULL,
          cost_return NUMERIC(20,12),
          net_return NUMERIC(20,12),
          success_threshold NUMERIC(20,12) NOT NULL,
          cost_complete BOOLEAN NOT NULL,
          label SMALLINT,
          label_end_at TIMESTAMPTZ NOT NULL,
          outcome_refs JSONB NOT NULL,
          source_data_version TEXT NOT NULL,
          created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
          CONSTRAINT meta_training_labels_policy_key
            UNIQUE (row_id, policy_name, policy_version),
          CONSTRAINT meta_training_labels_policy_hash_check
            CHECK (policy_sha256 ~ '^[0-9a-f]{64}$'),
          CONSTRAINT meta_training_labels_horizon_check
            CHECK (horizon_seconds > 0),
          CONSTRAINT meta_training_labels_window_check
            CHECK (entry_at > exit_at - make_interval(secs => horizon_seconds)
              AND exit_at > entry_at AND label_end_at = exit_at),
          CONSTRAINT meta_training_labels_prices_check
            CHECK (entry_price > 0 AND exit_price > 0),
          CONSTRAINT meta_training_labels_side_check
            CHECK (side IN ('long', 'short')),
          CONSTRAINT meta_training_labels_return_check
            CHECK (
              (cost_complete = FALSE AND cost_return IS NULL AND net_return IS NULL AND label IS NULL)
              OR
              (cost_complete = TRUE AND cost_return IS NOT NULL AND net_return IS NOT NULL
                AND abs(net_return - (gross_return - cost_return)) <= 0.000000000001
                AND label IS NOT NULL AND label IN (0, 1))
            ),
          CONSTRAINT meta_training_labels_label_check CHECK (label IS NULL OR label IN (0, 1)),
          CONSTRAINT meta_training_labels_refs_check CHECK (jsonb_typeof(outcome_refs) = 'object')
        )
        """
    )
    op.execute(
        """
        CREATE INDEX ix_meta_training_labels_row
          ON ml.meta_training_labels (row_id, policy_name, policy_version)
        """
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION ml.forbid_meta_training_label_mutation()
        RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          RAISE EXCEPTION 'ml.meta_training_labels is append-only';
        END
        $$
        """
    )
    op.execute(
        """
        CREATE TRIGGER meta_training_labels_no_update_delete
        BEFORE UPDATE OR DELETE ON ml.meta_training_labels
        FOR EACH ROW EXECUTE FUNCTION ml.forbid_meta_training_label_mutation()
        """
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS meta_training_labels_no_update_delete ON ml.meta_training_labels")
    op.execute("DROP FUNCTION IF EXISTS ml.forbid_meta_training_label_mutation()")
    op.execute("DROP TABLE IF EXISTS ml.meta_training_labels")
