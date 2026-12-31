"""Persist provenance for historical spread observations.

Revision ID: 0024_spread_source_provenance
Revises: 0023_agent_message_envelopes

Legacy spread rows remain NULL because their source cannot be reconstructed
reliably. New recorder writes identify the originating source and schema version.
"""
from __future__ import annotations

from alembic import op

revision = "0024_spread_source_provenance"
down_revision = "0023_agent_message_envelopes"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE market_data.spreads ADD COLUMN source TEXT")
    op.execute("ALTER TABLE market_data.spreads ADD COLUMN version INTEGER")
    op.execute(
        "ALTER TABLE market_data.spreads ADD CONSTRAINT market_data_spreads_version_check "
        "CHECK (version IS NULL OR version > 0)"
    )
    op.execute(
        "CREATE INDEX ix_market_data_spreads_source_asof "
        "ON market_data.spreads (instrument_id, source, ts, received_at)"
    )
    op.execute(
        "COMMENT ON COLUMN market_data.spreads.source IS "
        "'Originating market-data source; NULL for legacy rows with unknown provenance'"
    )
    op.execute(
        "COMMENT ON COLUMN market_data.spreads.version IS "
        "'Source observation schema version; NULL for legacy rows'"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_market_data_spreads_source_asof")
    op.execute("ALTER TABLE market_data.spreads DROP CONSTRAINT IF EXISTS market_data_spreads_version_check")
    op.execute("ALTER TABLE market_data.spreads DROP COLUMN IF EXISTS version")
    op.execute("ALTER TABLE market_data.spreads DROP COLUMN IF EXISTS source")
