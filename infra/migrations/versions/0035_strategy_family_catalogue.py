"""Expand the persisted strategy-family constraint to the approved family catalogue.

Revision ID: 0035_strategy_family_catalogue
Revises: 0034_strategy_runtime_runs
"""

from __future__ import annotations

from alembic import op

revision = "0035_strategy_family_catalogue"
down_revision = "0034_strategy_runtime_runs"
branch_labels = None
depends_on = None

FAMILIES = (
    "trend_following",
    "momentum",
    "breakout",
    "mean_reversion",
    "asia_range_breakout",
    "price_action",
    "price_action_structure",
    "session_adr",
    "london_momentum",
    "new_york_continuation",
    "session_reversal",
    "adx_trend",
    # Retain legacy persisted values so existing rows remain valid.
    "stat_arb",
    "volatility",
    "event_driven",
    "cross_asset",
    "multi_timeframe",
)


def upgrade() -> None:
    values = ", ".join("'" + family + "'" for family in FAMILIES)
    op.execute("ALTER TABLE strategy.strategies DROP CONSTRAINT IF EXISTS strategies_family_check")
    op.execute(
        "ALTER TABLE strategy.strategies ADD CONSTRAINT ck_strategy_family_catalogue "
        f"CHECK (family IN ({values}))"
    )
    op.execute("ALTER TABLE strategy.strategies DROP CONSTRAINT IF EXISTS strategies_asset_class_check")
    op.execute(
        "ALTER TABLE strategy.strategies ADD CONSTRAINT ck_strategy_asset_class_catalogue "
        "CHECK (asset_class IN ('forex', 'equity', 'crypto', 'gold'))"
    )


def downgrade() -> None:
    # Downgrade fails safely if rows using new families or gold already exist.
    op.execute("ALTER TABLE strategy.strategies DROP CONSTRAINT IF EXISTS ck_strategy_family_catalogue")
    op.execute(
        "ALTER TABLE strategy.strategies ADD CONSTRAINT strategies_family_check "
        "CHECK (family IN ('trend_following','momentum','mean_reversion','breakout',"
        "'stat_arb','volatility','event_driven','cross_asset','multi_timeframe'))"
    )
    op.execute("ALTER TABLE strategy.strategies DROP CONSTRAINT IF EXISTS ck_strategy_asset_class_catalogue")
    op.execute(
        "ALTER TABLE strategy.strategies ADD CONSTRAINT strategies_asset_class_check "
        "CHECK (asset_class IN ('forex','equity','crypto'))"
    )
