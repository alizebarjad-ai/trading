"""Phase 4: venue connectivity reports for the Risk Kernel (docs/06 §6, §7).

Revision ID: 0012_risk_connectivity
Revises: 0011_portfolio_core
"""

from __future__ import annotations

from alembic import op

revision = "0012_risk_connectivity"
down_revision = "0011_portfolio_core"
branch_labels = None
depends_on = None

STATEMENTS: list[str] = [
    """
    CREATE TABLE risk.connectivity_status (
      venue       TEXT PRIMARY KEY,
      connected   BOOLEAN NOT NULL,
      reported_at TIMESTAMPTZ NOT NULL,
      detail      JSONB NOT NULL DEFAULT '{}'::jsonb
    )
    """,
]

DOWNGRADE: list[str] = [
    "DROP TABLE IF EXISTS risk.connectivity_status",
]


def upgrade() -> None:
    for stmt in STATEMENTS:
        op.execute(stmt)


def downgrade() -> None:
    for stmt in DOWNGRADE:
        op.execute(stmt)
