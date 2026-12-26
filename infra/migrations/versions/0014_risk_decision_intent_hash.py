"""Phase 5: store intent_hash on risk decisions (docs/06 §1).

Revision ID: 0014_risk_decision_intent_hash
Revises: 0013_trading_execution
"""

from __future__ import annotations

from alembic import op

revision = "0014_risk_decision_intent_hash"
down_revision = "0013_trading_execution"
branch_labels = None
depends_on = None

STATEMENTS: list[str] = [
    "ALTER TABLE risk.risk_decisions ADD COLUMN IF NOT EXISTS intent_hash TEXT",
]

DOWNGRADE: list[str] = [
    "ALTER TABLE risk.risk_decisions DROP COLUMN IF EXISTS intent_hash",
]


def upgrade() -> None:
    for stmt in STATEMENTS:
        op.execute(stmt)


def downgrade() -> None:
    for stmt in DOWNGRADE:
        op.execute(stmt)
