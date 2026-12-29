"""Enable the existing execution-domain gold asset class in persisted instruments and strategies.

Revision ID: 0019_gold_asset_class
Revises: 0018_idempotency_claims
"""

from __future__ import annotations

from alembic import op

revision = "0019_gold_asset_class"
down_revision = "0018_idempotency_claims"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE market_data.instruments DROP CONSTRAINT instruments_asset_class_check")
    op.execute(
        "ALTER TABLE market_data.instruments ADD CONSTRAINT instruments_asset_class_check "
        "CHECK (asset_class IN ('forex','equity','etf','crypto','gold'))"
    )
    op.execute("ALTER TABLE strategy.strategies DROP CONSTRAINT strategies_asset_class_check")
    op.execute(
        "ALTER TABLE strategy.strategies ADD CONSTRAINT strategies_asset_class_check "
        "CHECK (asset_class IN ('forex','equity','crypto','gold'))"
    )


def downgrade() -> None:
    # Deliberately fails if gold instruments or strategies remain; never silently discard data.
    op.execute("ALTER TABLE market_data.instruments DROP CONSTRAINT instruments_asset_class_check")
    op.execute(
        "ALTER TABLE market_data.instruments ADD CONSTRAINT instruments_asset_class_check "
        "CHECK (asset_class IN ('forex','equity','etf','crypto'))"
    )
    op.execute("ALTER TABLE strategy.strategies DROP CONSTRAINT strategies_asset_class_check")
    op.execute(
        "ALTER TABLE strategy.strategies ADD CONSTRAINT strategies_asset_class_check "
        "CHECK (asset_class IN ('forex','equity','crypto'))"
    )
