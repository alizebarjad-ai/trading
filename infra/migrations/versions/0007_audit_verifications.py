"""Phase 0: audit chain verification checkpoints (docs/02 §9).

Revision ID: 0007_audit_verifications
Revises: 0006_ml_models
"""

from __future__ import annotations

from alembic import op

revision = "0007_audit_verifications"
down_revision = "0006_ml_models"
branch_labels = None
depends_on = None

STATEMENTS: list[str] = [
    """
    CREATE TABLE audit.chain_verifications (
      verification_id BIGSERIAL PRIMARY KEY,
      verified_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
      from_seq        BIGINT NOT NULL,
      from_hash       TEXT NOT NULL,
      to_seq          BIGINT NOT NULL,
      to_hash         TEXT NOT NULL,
      events_verified BIGINT NOT NULL,
      ok              BOOLEAN NOT NULL,
      broken_seqs     JSONB NOT NULL DEFAULT '[]'::jsonb
    )
    """,
    "CREATE INDEX ix_audit_chain_verifications_ok ON audit.chain_verifications (verification_id DESC) "
    "WHERE ok",
    "CREATE TRIGGER audit_chain_verifications_no_update BEFORE UPDATE OR DELETE "
    "ON audit.chain_verifications FOR EACH ROW EXECUTE FUNCTION audit.forbid_mutation()",
]


def upgrade() -> None:
    for stmt in STATEMENTS:
        op.execute(stmt)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS audit.chain_verifications")
