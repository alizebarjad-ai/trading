"""Phase 5: atomic risk reservations for approved orders.

Revision ID: 0015_risk_reservations
Revises: 0014_risk_decision_intent_hash
"""

from __future__ import annotations

from alembic import op

revision = "0015_risk_reservations"
down_revision = "0014_risk_decision_intent_hash"
branch_labels = None
depends_on = None

STATEMENTS: list[str] = [
    """
    CREATE TABLE risk.risk_reservations (
      reservation_id   UUID PRIMARY KEY,
      portfolio_id     UUID NOT NULL,
      account_id       UUID NOT NULL,
      decision_ref     TEXT NOT NULL UNIQUE,
      risk_decision_id UUID NOT NULL,
      instrument_id    UUID NOT NULL,
      quantity         NUMERIC(24,8) NOT NULL,
      reserved_risk    NUMERIC(20,8) NOT NULL,
      status           TEXT NOT NULL CHECK (status IN ('active','released','consumed')),
      reason           TEXT,
      created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
      released_at      TIMESTAMPTZ
    )
    """,
    "CREATE INDEX ix_risk_reservations_portfolio_active ON risk.risk_reservations (portfolio_id, status)",
    "CREATE INDEX ix_risk_reservations_decision ON risk.risk_reservations (decision_ref)",
]

DOWNGRADE: list[str] = [
    "DROP TABLE IF EXISTS risk.risk_reservations",
]


def upgrade() -> None:
    for stmt in STATEMENTS:
        op.execute(stmt)


def downgrade() -> None:
    for stmt in DOWNGRADE:
        op.execute(stmt)
