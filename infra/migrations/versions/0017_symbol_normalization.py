"""Phase 4 follow-up: canonical symbol normalization in risk policies.

Revision ID: 0017_symbol_normalization
Revises: 0016_market_data_spreads
"""

from __future__ import annotations

import json
from typing import Any

from alembic import op
from sqlalchemy import text

revision = "0017_symbol_normalization"
down_revision = "0016_market_data_spreads"
branch_labels = None
depends_on = None

CANONICAL_ALLOWED = ["EUR-USD", "GBP-USD", "USD-JPY", "BTC-USD", "ETH-USD"]


def upgrade() -> None:
    # Normalize allowed_instruments in every stored risk policy without dropping rows.
    # A policy's other params are preserved; only allowed_instruments is rewritten
    # to the canonical set (US equities removed from the active trading domain).
    conn = op.get_bind()
    rows = conn.execute(text("SELECT policy_id, params FROM core.risk_policies")).fetchall()
    for policy_id, params in rows:
        p = dict(params or {})
        p["allowed_instruments"] = list(CANONICAL_ALLOWED)
        conn.execute(
            text("UPDATE core.risk_policies SET params = CAST(:p AS jsonb) WHERE policy_id = :id"),
            {"p": json.dumps(p), "id": str(policy_id)},
        )


def downgrade() -> None:
    # Best-effort: leave params as-is (no historical snapshot available).
    pass
}