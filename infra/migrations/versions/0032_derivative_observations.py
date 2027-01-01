"""Persist point-in-time derivatives market observations.

Revision ID: 0032_derivative_observations
Revises: 0031_news_provider_provenance
"""

from __future__ import annotations

from alembic import op

revision = "0032_derivative_observations"
down_revision = "0031_news_provider_provenance"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE market_data.derivative_observations (
          observation_id UUID PRIMARY KEY,
          instrument_id UUID NOT NULL REFERENCES market_data.instruments(instrument_id),
          venue TEXT NOT NULL,
          category TEXT NOT NULL,
          kind TEXT NOT NULL,
          observed_at TIMESTAMPTZ NOT NULL,
          received_at TIMESTAMPTZ NOT NULL,
          source TEXT NOT NULL,
          source_url TEXT,
          value NUMERIC,
          unit TEXT NOT NULL,
          payload JSONB NOT NULL DEFAULT '{}'::jsonb,
          content_hash TEXT NOT NULL UNIQUE,
          ingest_run_id UUID REFERENCES market_data.ingest_runs(ingest_run_id),
          CONSTRAINT derivative_observation_time_order
            CHECK (observed_at <= received_at),
          CONSTRAINT derivative_observation_payload_object
            CHECK (jsonb_typeof(payload) = 'object'),
          CONSTRAINT derivative_observation_identity_nonempty
            CHECK (
              length(trim(venue)) > 0
              AND length(trim(category)) > 0
              AND length(trim(kind)) > 0
              AND length(trim(source)) > 0
              AND length(trim(unit)) > 0
            )
        )
        """
    )
    op.execute(
        """
        CREATE INDEX ix_derivative_observations_asof
        ON market_data.derivative_observations
          (instrument_id, category, kind, observed_at DESC, received_at DESC)
        """
    )
    op.execute(
        """
        CREATE INDEX ix_derivative_observations_venue
        ON market_data.derivative_observations
          (venue, category, kind, observed_at DESC)
        """
    )
    op.execute(
        """
        COMMENT ON TABLE market_data.derivative_observations IS
        'Point-in-time venue derivatives observations; category and unit are explicit and values are not normalized across contracts'
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS market_data.derivative_observations")
