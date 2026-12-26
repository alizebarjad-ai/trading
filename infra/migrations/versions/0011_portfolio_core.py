"""Phase 4: portfolio NAV snapshots (docs/06 §4, §8; docs/08 phase 4 portfolio core).

Revision ID: 0011_portfolio_core
Revises: 0010_risk_kernel
"""

from __future__ import annotations

from alembic import op

revision = "0011_portfolio_core"
down_revision = "0010_risk_kernel"
branch_labels = None
depends_on = None

STATEMENTS: list[str] = [
    """
    CREATE TABLE core.portfolio_snapshots (
      snapshot_id     UUID PRIMARY KEY,
      portfolio_id    UUID NOT NULL REFERENCES core.portfolios,
      as_of           TIMESTAMPTZ NOT NULL,
      nav             NUMERIC(20,8) NOT NULL,
      gross_exposure  NUMERIC(20,8) NOT NULL DEFAULT 0,
      source          TEXT NOT NULL,
      created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
      UNIQUE (portfolio_id, as_of)
    )
    """,
    "CREATE INDEX ix_portfolio_snapshots_latest ON core.portfolio_snapshots (portfolio_id, as_of DESC)",
]

DOWNGRADE: list[str] = [
    "DROP TABLE IF EXISTS core.portfolio_snapshots",
]


def upgrade() -> None:
    for stmt in STATEMENTS:
        op.execute(stmt)


def downgrade() -> None:
    for stmt in DOWNGRADE:
        op.execute(stmt)
