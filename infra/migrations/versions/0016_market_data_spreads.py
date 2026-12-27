"""Phase 6: market data spreads for risk context.

Revision ID: 0016_market_data_spreads
Revises: 0015_risk_reservations
"""

from __future__ import annotations

from alembic import op

revision = "0016_market_data_spreads"
down_revision = "0015_risk_reservations"
branch_labels = None
depends_on = None

STATEMENTS: list[str] = [
    """
    CREATE TABLE market_data.spreads (
      spread_id     UUID PRIMARY KEY DEFAULT gen_random_uuid(),
      instrument_id UUID NOT NULL REFERENCES market_data.instruments(instrument_id),
      ts            TIMESTAMPTZ NOT NULL,
      bid           NUMERIC(24,8),
      ask           NUMERIC(24,8),
      spread_bps    NUMERIC(12,4),
      received_at   TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    "CREATE INDEX ix_market_data_spreads_instrument_ts ON market_data.spreads (instrument_id, ts)",
]

DOWNGRADE: list[str] = [
    "DROP TABLE IF EXISTS market_data.spreads",
]


def upgrade() -> None:
    for stmt in STATEMENTS:
        op.execute(stmt)


def downgrade() -> None:
    for stmt in DOWNGRADE:
        op.execute(stmt)