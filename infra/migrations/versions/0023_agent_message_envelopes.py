"""Persist complete AgentMessage envelopes for point-in-time replay.

Revision ID: 0023_agent_message_envelopes
Revises: 0022_meta_training_rows
"""
from __future__ import annotations

from alembic import op

revision = "0023_agent_message_envelopes"
down_revision = "0022_meta_training_rows"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE intel.agent_runs "
        "ADD COLUMN message_envelope JSONB"
    )
    op.execute(
        "COMMENT ON COLUMN intel.agent_runs.message_envelope IS "
        "'Complete AgentMessage contract as emitted; NULL for legacy rows that cannot be reconstructed safely'"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE intel.agent_runs DROP COLUMN IF EXISTS message_envelope")
