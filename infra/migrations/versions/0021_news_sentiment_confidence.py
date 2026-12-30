"""Persist optional FinBERT sentiment confidence on news analysis.

Revision ID: 0021_news_sentiment_confidence
Revises: 0020_broker_instrument_specs
"""

from __future__ import annotations

from alembic import op

revision = "0021_news_sentiment_confidence"
down_revision = "0020_broker_instrument_specs"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE intel.news_analysis
        ADD COLUMN sentiment_confidence NUMERIC(5,4),
        ADD CONSTRAINT news_analysis_sentiment_confidence_check
          CHECK (
            sentiment_confidence IS NULL
            OR sentiment_confidence BETWEEN 0 AND 1
          )
        """
    )


def downgrade() -> None:
    op.execute(
        """
        ALTER TABLE intel.news_analysis
        DROP CONSTRAINT IF EXISTS news_analysis_sentiment_confidence_check,
        DROP COLUMN IF EXISTS sentiment_confidence
        """
    )
