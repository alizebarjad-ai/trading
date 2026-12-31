"""Store source-attributed point-in-time liquidity observations.

Revision ID: 0025_liquidity_observations
Revises: 0024_spread_source_provenance
"""
from __future__ import annotations

from alembic import op

revision = "0025_liquidity_observations"
down_revision = "0024_spread_source_provenance"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE market_data.liquidity_observations (
          observation_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
          instrument_id UUID NOT NULL REFERENCES market_data.instruments(instrument_id),
          venue TEXT NOT NULL,
          source TEXT NOT NULL,
          methodology TEXT NOT NULL,
          score NUMERIC(8,7) NOT NULL,
          unit TEXT NOT NULL,
          observed_at TIMESTAMPTZ NOT NULL,
          received_at TIMESTAMPTZ NOT NULL,
          source_version INTEGER NOT NULL,
          verified BOOLEAN NOT NULL DEFAULT FALSE,
          metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
          CONSTRAINT liquidity_score_range_check CHECK (score >= 0 AND score <= 1),
          CONSTRAINT liquidity_unit_check CHECK (unit = 'normalized_score_0_1'),
          CONSTRAINT liquidity_source_fields_check CHECK (
            length(trim(venue)) > 0 AND length(trim(source)) > 0
            AND length(trim(methodology)) > 0
          ),
          CONSTRAINT liquidity_time_order_check CHECK (observed_at <= received_at),
          CONSTRAINT liquidity_source_version_check CHECK (source_version > 0)
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_liquidity_observations_asof "
        "ON market_data.liquidity_observations "
        "(instrument_id, venue, observed_at DESC, received_at DESC)"
    )
    op.execute(
        "COMMENT ON TABLE market_data.liquidity_observations IS "
        "'Source-attributed normalized liquidity scores; no candle-volume proxy is implied'"
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS market_data.liquidity_observations")
