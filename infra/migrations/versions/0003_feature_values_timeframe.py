"""Feature values: timeframe is part of the key.

Revision ID: 0003_feature_tf
Revises: 0002_phase1
"""

from __future__ import annotations

from alembic import op

revision = "0003_feature_tf"
down_revision = "0002_phase1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Feature values are derived data and can be rebuilt from bars. Existing rows
    # have no timeframe label, so they are dropped instead of mislabeled.
    op.execute("DELETE FROM feature_store.feature_values")
    op.execute("ALTER TABLE feature_store.feature_values ADD COLUMN timeframe TEXT NOT NULL DEFAULT '1h'")
    op.execute("ALTER TABLE feature_store.feature_values ALTER COLUMN timeframe SET DEFAULT '1h'")
    op.execute("ALTER TABLE feature_store.feature_values DROP CONSTRAINT feature_values_pkey")
    op.execute(
        "ALTER TABLE feature_store.feature_values "
        "ADD PRIMARY KEY (feature_set_id, instrument_id, timeframe, ts)"
    )


def downgrade() -> None:
    op.execute("DELETE FROM feature_store.feature_values")
    op.execute("ALTER TABLE feature_store.feature_values DROP CONSTRAINT feature_values_pkey")
    op.execute(
        "ALTER TABLE feature_store.feature_values ADD PRIMARY KEY (feature_set_id, instrument_id, ts)"
    )
    op.execute("ALTER TABLE feature_store.feature_values DROP COLUMN timeframe")
