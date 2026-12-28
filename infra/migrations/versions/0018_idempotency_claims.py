"""Phase 6: persistent idempotency claims for the Signal Coordinator.

Revision ID: 0018_idempotency_claims
Revises: 0017_symbol_normalization
"""

from __future__ import annotations

from alembic import op

revision = "0018_idempotency_claims"
down_revision = "0017_symbol_normalization"
branch_labels = None
depends_on = None

STATEMENTS: list[str] = [
    """
    CREATE TABLE trading.idempotency_claims (
      claim_key   TEXT PRIMARY KEY,
      claimed_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
      released    BOOLEAN NOT NULL DEFAULT FALSE
    )
    """,
]

DOWNGRADE: list[str] = [
    "DROP TABLE IF EXISTS trading.idempotency_claims",
]


def upgrade() -> None:
    for stmt in STATEMENTS:
        op.execute(stmt)


def downgrade() -> None:
    for stmt in DOWNGRADE:
        op.execute(stmt)
