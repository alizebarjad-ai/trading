"""Preserve point-in-time versions of event-impact statistics.

Revision ID: 0030_event_impact_as_of
Revises: 0029_oof_prediction_batches
"""
from __future__ import annotations

from alembic import op

revision = "0030_event_impact_as_of"
down_revision = "0029_oof_prediction_batches"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE intel.event_impact_stats
        DROP CONSTRAINT event_impact_stats_pkey,
        ADD CONSTRAINT event_impact_stats_pkey
          PRIMARY KEY (event_class, instrument_id, horizon, computed_at)
        """
    )
    op.execute(
        """
        CREATE INDEX ix_event_impact_stats_as_of
        ON intel.event_impact_stats
          (event_class, instrument_id, horizon, computed_at DESC)
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DELETE FROM intel.event_impact_stats a
        USING intel.event_impact_stats b
        WHERE a.event_class = b.event_class
          AND a.instrument_id = b.instrument_id
          AND a.horizon = b.horizon
          AND a.computed_at < b.computed_at
        """
    )
    op.execute("DROP INDEX IF EXISTS ix_event_impact_stats_as_of")
    op.execute(
        """
        ALTER TABLE intel.event_impact_stats
        DROP CONSTRAINT event_impact_stats_pkey,
        ADD CONSTRAINT event_impact_stats_pkey
          PRIMARY KEY (event_class, instrument_id, horizon)
        """
    )
