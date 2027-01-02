"""Persist immutable MetaLearner advisory inference audit records.

Revision ID: 0037_meta_inference_logs
Revises: 0036_execution_decision_position
"""
from __future__ import annotations

from alembic import op

revision = "0037_meta_inference_logs"
down_revision = "0036_execution_decision_position"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE ml.meta_inference_logs (
          inference_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
          row_id UUID NOT NULL
            REFERENCES ml.meta_training_rows(row_id) ON DELETE RESTRICT,
          graph_run_id UUID NOT NULL
            REFERENCES intel.graph_runs(graph_run_id) ON DELETE RESTRICT,
          status TEXT NOT NULL,
          model_id UUID REFERENCES ml.models(model_id) ON DELETE RESTRICT,
          model_ref TEXT,
          feature_schema_sha256 TEXT NOT NULL,
          feature_row_sha256 TEXT NOT NULL,
          feature_vector_sha256 TEXT,
          output JSONB,
          reason_code TEXT,
          inference_key TEXT NOT NULL,
          log_sha256 TEXT NOT NULL,
          created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
          CONSTRAINT meta_inference_row_key UNIQUE (row_id, inference_key),
          CONSTRAINT meta_inference_status_check
            CHECK (status IN (
              'available', 'unavailable_no_active_model',
              'unavailable_scope_mismatch', 'failed'
            )),
          CONSTRAINT meta_inference_model_identity_check
            CHECK ((model_id IS NULL) = (model_ref IS NULL)),
          CONSTRAINT meta_inference_output_check
            CHECK (
              (status = 'available' AND model_id IS NOT NULL AND output IS NOT NULL AND reason_code IS NULL)
              OR
              (status <> 'available' AND output IS NULL AND reason_code IS NOT NULL)
            ),
          CONSTRAINT meta_inference_hashes_check
            CHECK (
              feature_schema_sha256 ~ '^[0-9a-f]{64}$'
              AND feature_row_sha256 ~ '^[0-9a-f]{64}$'
              AND (feature_vector_sha256 IS NULL OR feature_vector_sha256 ~ '^[0-9a-f]{64}
            ),
          CONSTRAINT meta_inference_output_object_check
            CHECK (output IS NULL OR jsonb_typeof(output) = 'object')
        )
        """
    )
    op.execute(
        """
        CREATE INDEX ix_meta_inference_logs_graph
          ON ml.meta_inference_logs (graph_run_id, created_at DESC)
        """
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION ml.forbid_meta_inference_log_mutation()
        RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          RAISE EXCEPTION 'ml.meta_inference_logs is append-only';
        END
        $$
        """
    )
    op.execute(
        """
        CREATE TRIGGER meta_inference_logs_no_update_delete
        BEFORE UPDATE OR DELETE ON ml.meta_inference_logs
        FOR EACH ROW EXECUTE FUNCTION ml.forbid_meta_inference_log_mutation()
        """
    )


def downgrade() -> None:
    op.execute(
        "DROP TRIGGER IF EXISTS meta_inference_logs_no_update_delete ON ml.meta_inference_logs"
    )
    op.execute("DROP FUNCTION IF EXISTS ml.forbid_meta_inference_log_mutation()")
    op.execute("DROP TABLE IF EXISTS ml.meta_inference_logs")
)
              AND log_sha256 ~ '^[0-9a-f]{64}
            ),
          CONSTRAINT meta_inference_output_object_check
            CHECK (output IS NULL OR jsonb_typeof(output) = 'object')
        )
        """
    )
    op.execute(
        """
        CREATE INDEX ix_meta_inference_logs_graph
          ON ml.meta_inference_logs (graph_run_id, created_at DESC)
        """
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION ml.forbid_meta_inference_log_mutation()
        RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          RAISE EXCEPTION 'ml.meta_inference_logs is append-only';
        END
        $$
        """
    )
    op.execute(
        """
        CREATE TRIGGER meta_inference_logs_no_update_delete
        BEFORE UPDATE OR DELETE ON ml.meta_inference_logs
        FOR EACH ROW EXECUTE FUNCTION ml.forbid_meta_inference_log_mutation()
        """
    )


def downgrade() -> None:
    op.execute(
        "DROP TRIGGER IF EXISTS meta_inference_logs_no_update_delete ON ml.meta_inference_logs"
    )
    op.execute("DROP FUNCTION IF EXISTS ml.forbid_meta_inference_log_mutation()")
    op.execute("DROP TABLE IF EXISTS ml.meta_inference_logs")

            ),
          CONSTRAINT meta_inference_output_object_check
            CHECK (output IS NULL OR jsonb_typeof(output) = 'object')
        )
        """
    )
    op.execute(
        """
        CREATE INDEX ix_meta_inference_logs_graph
          ON ml.meta_inference_logs (graph_run_id, created_at DESC)
        """
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION ml.forbid_meta_inference_log_mutation()
        RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          RAISE EXCEPTION 'ml.meta_inference_logs is append-only';
        END
        $$
        """
    )
    op.execute(
        """
        CREATE TRIGGER meta_inference_logs_no_update_delete
        BEFORE UPDATE OR DELETE ON ml.meta_inference_logs
        FOR EACH ROW EXECUTE FUNCTION ml.forbid_meta_inference_log_mutation()
        """
    )


def downgrade() -> None:
    op.execute(
        "DROP TRIGGER IF EXISTS meta_inference_logs_no_update_delete ON ml.meta_inference_logs"
    )
    op.execute("DROP FUNCTION IF EXISTS ml.forbid_meta_inference_log_mutation()")
    op.execute("DROP TABLE IF EXISTS ml.meta_inference_logs")
