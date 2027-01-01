"""Persist provider identifiers and licensed-news metadata.

Revision ID: 0031_news_provider_provenance
Revises: 0030_event_impact_as_of
"""

from __future__ import annotations

from alembic import op

revision = "0031_news_provider_provenance"
down_revision = "0030_event_impact_as_of"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE intel.news_items
        ADD COLUMN provider_item_id TEXT,
        ADD COLUMN provider_version TEXT,
        ADD COLUMN content_type TEXT NOT NULL DEFAULT 'headline',
        ADD COLUMN provider_metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
        ADD COLUMN superseded_by_news_id UUID REFERENCES intel.news_items(news_id),
        ADD CONSTRAINT news_items_provider_metadata_object
          CHECK (jsonb_typeof(provider_metadata) = 'object')
        """
    )
    op.execute(
        """
        CREATE INDEX ix_news_items_provider_identity
        ON intel.news_items (source, provider_item_id, provider_version)
        WHERE provider_item_id IS NOT NULL
        """
    )
    op.execute(
        """
        CREATE INDEX ix_news_items_provider_metadata
        ON intel.news_items USING GIN (provider_metadata jsonb_path_ops)
        """
    )
    op.execute(
        """
        CREATE INDEX ix_news_items_active_published
        ON intel.news_items (published_at DESC)
        WHERE superseded_by_news_id IS NULL
        """
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_news_items_active_published")
    op.execute("DROP INDEX IF EXISTS ix_news_items_provider_metadata")
    op.execute("DROP INDEX IF EXISTS ix_news_items_provider_identity")
    op.execute(
        """
        ALTER TABLE intel.news_items
        DROP CONSTRAINT IF EXISTS news_items_provider_metadata_object,
        DROP COLUMN IF EXISTS superseded_by_news_id,
        DROP COLUMN IF EXISTS provider_metadata,
        DROP COLUMN IF EXISTS content_type,
        DROP COLUMN IF EXISTS provider_version,
        DROP COLUMN IF EXISTS provider_item_id
        """
    )
