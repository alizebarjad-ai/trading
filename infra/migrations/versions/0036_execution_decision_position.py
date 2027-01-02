"""Bind execution decisions to the exact position they reduce.

Revision ID: 0036_execution_decision_position
Revises: 0035_strategy_family_catalogue
"""

from __future__ import annotations

from alembic import op

revision = "0036_execution_decision_position"
down_revision = "0035_strategy_family_catalogue"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE trading.decisions ADD COLUMN position_id UUID "
        "REFERENCES trading.positions(position_id) ON DELETE RESTRICT"
    )
    op.execute(
        "CREATE INDEX ix_decisions_position_id ON trading.decisions(position_id) "
        "WHERE position_id IS NOT NULL"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_decisions_position_id")
    op.execute("ALTER TABLE trading.decisions DROP COLUMN IF EXISTS position_id")
