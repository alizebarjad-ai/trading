"""Persist point-in-time derivatives and order-book observations.

Revision ID: 0032_derivatives_market_observations
Revises: 0031_news_provider_provenance
"""

from __future__ import annotations

from alembic import op

revision = "0032_derivatives_market_observations"
down_revision = "0031_news_provider_provenance"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE market_data.derivatives_observations (
          observation_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
          instrument_id UUID NOT NULL REFERENCES market_data.instruments(instrument_id),
          venue TEXT NOT NULL,
          source TEXT NOT NULL,
          kind TEXT NOT NULL,
          observed_at TIMESTAMPTZ NOT NULL,
          received_at TIMESTAMPTZ NOT NULL,
          value NUMERIC(30,12),
          unit TEXT NOT NULL,
          side TEXT,
          price NUMERIC(30,12),
          quantity NUMERIC(30,12),
          source_event_id TEXT,
          source_version INTEGER NOT NULL,
          metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
          CONSTRAINT derivatives_kind_check CHECK (
            kind IN ('funding_rate', 'open_interest', 'long_short_ratio', 'liquidation', 'orderbook_snapshot')
          ),
          CONSTRAINT derivatives_unit_check CHECK (length(trim(unit)) > 0),
          CONSTRAINT derivatives_source_check CHECK (
            length(trim(venue)) > 0 AND length(trim(source)) > 0
          ),
          CONSTRAINT derivatives_time_order_check CHECK (observed_at <= received_at),
          CONSTRAINT derivatives_version_check CHECK (source_version > 0),
          CONSTRAINT derivatives_side_check CHECK (side IS NULL OR side IN ('Buy', 'Sell', 'buy', 'sell'))
        )
        """
    )
    op.execute(
        """
        CREATE INDEX ix_derivatives_observations_asof
        ON market_data.derivatives_observations
        (instrument_id, venue, kind, observed_at DESC, received_at DESC)
        """
    )
    op.execute(
        """
        CREATE UNIQUE INDEX uq_derivatives_observation_point
        ON market_data.derivatives_observations
        (instrument_id, venue, source, kind, observed_at, COALESCE(side, ''))
        WHERE source_event_id IS NULL
        """
    )
    op.execute(
        """
        CREATE UNIQUE INDEX uq_derivatives_source_event
        ON market_data.derivatives_observations
        (venue, source, kind, source_event_id)
        WHERE source_event_id IS NOT NULL
        """
    )
    op.execute(
        """
        CREATE TABLE market_data.order_book_snapshots (
          snapshot_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
          instrument_id UUID NOT NULL REFERENCES market_data.instruments(instrument_id),
          venue TEXT NOT NULL,
          source TEXT NOT NULL,
          observed_at TIMESTAMPTZ NOT NULL,
          received_at TIMESTAMPTZ NOT NULL,
          update_id BIGINT,
          cross_sequence BIGINT,
          bids JSONB NOT NULL,
          asks JSONB NOT NULL,
          bid_depth_quote NUMERIC(30,12) NOT NULL,
          ask_depth_quote NUMERIC(30,12) NOT NULL,
          imbalance NUMERIC(12,10) NOT NULL,
          spread_bps NUMERIC(16,8),
          source_version INTEGER NOT NULL,
          metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
          CONSTRAINT order_book_time_order_check CHECK (observed_at <= received_at),
          CONSTRAINT order_book_depth_check CHECK (bid_depth_quote >= 0 AND ask_depth_quote >= 0),
          CONSTRAINT order_book_imbalance_check CHECK (imbalance >= -1 AND imbalance <= 1),
          CONSTRAINT order_book_source_check CHECK (length(trim(venue)) > 0 AND length(trim(source)) > 0),
          CONSTRAINT order_book_version_check CHECK (source_version > 0),
          CONSTRAINT order_book_levels_check CHECK (jsonb_typeof(bids) = 'array' AND jsonb_typeof(asks) = 'array')
        )
        """
    )
    op.execute(
        """
        CREATE UNIQUE INDEX uq_order_book_snapshot_point
        ON market_data.order_book_snapshots
        (instrument_id, venue, source, observed_at, COALESCE(update_id, -1))
        """
    )
    op.execute(
        """
        CREATE INDEX ix_order_book_snapshots_asof
        ON market_data.order_book_snapshots
        (instrument_id, venue, observed_at DESC, received_at DESC)
        """
    )
    op.execute(
        """
        COMMENT ON TABLE market_data.derivatives_observations IS
        'Source-attributed point-in-time derivatives observations; unknown units and timestamps must not be inferred'
        """
    )
    op.execute(
        """
        COMMENT ON TABLE market_data.order_book_snapshots IS
        'Point-in-time order-book snapshots with explicit quote-depth and imbalance methodology'
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS market_data.order_book_snapshots")
    op.execute("DROP TABLE IF EXISTS market_data.derivatives_observations")
