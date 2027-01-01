"""Allow normalized Bybit taker-flow sample observations.

Revision ID: 0033_taker_flow_kind
Revises: 0032_derivatives_market
"""

from __future__ import annotations

from alembic import op

revision = "0033_taker_flow_kind"
down_revision = "0032_derivatives_market"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint(
        "derivatives_kind_check",
        "derivatives_observations",
        schema="market_data",
        type_="check",
    )
    op.create_check_constraint(
        "derivatives_kind_check",
        "derivatives_observations",
        "kind IN ('funding_rate', 'open_interest', 'long_short_ratio', "
        "'liquidation', 'orderbook_snapshot', 'taker_flow_imbalance')",
        schema="market_data",
    )


def downgrade() -> None:
    op.execute(
        """
        DO $$
        BEGIN
          IF EXISTS (
            SELECT 1
            FROM market_data.derivatives_observations
            WHERE kind = 'taker_flow_imbalance'
          ) THEN
            RAISE EXCEPTION
              'cannot downgrade while taker_flow_imbalance observations exist';
          END IF;
        END;
        $;
        """
    )
    op.drop_constraint(
        "derivatives_kind_check",
        "derivatives_observations",
        schema="market_data",
        type_="check",
    )
    op.create_check_constraint(
        "derivatives_kind_check",
        "derivatives_observations",
        "kind IN ('funding_rate', 'open_interest', 'long_short_ratio', "
        "'liquidation', 'orderbook_snapshot')",
        schema="market_data",
    )
