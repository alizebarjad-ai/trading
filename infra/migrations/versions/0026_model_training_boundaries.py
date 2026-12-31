"""Record the exact temporal boundary used to train each registered model.

Revision ID: 0026_model_training_boundaries
Revises: 0025_liquidity_observations
"""
from __future__ import annotations

from alembic import op

revision = "0026_model_training_boundaries"
down_revision = "0025_liquidity_observations"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE ml.models
          ADD COLUMN training_data_start TIMESTAMPTZ,
          ADD COLUMN training_data_end TIMESTAMPTZ,
          ADD COLUMN training_label_end TIMESTAMPTZ,
          ADD CONSTRAINT ml_models_training_boundary_check CHECK (
            (training_data_start IS NULL AND training_data_end IS NULL AND training_label_end IS NULL)
            OR (
              training_data_start IS NOT NULL
              AND training_data_end IS NOT NULL
              AND training_label_end IS NOT NULL
              AND training_data_start <= training_data_end
              AND training_data_end <= training_label_end
            )
          )
        """
    )


def downgrade() -> None:
    op.execute(
        """
        ALTER TABLE ml.models
          DROP CONSTRAINT IF EXISTS ml_models_training_boundary_check,
          DROP COLUMN IF EXISTS training_label_end,
          DROP COLUMN IF EXISTS training_data_end,
          DROP COLUMN IF EXISTS training_data_start
        """
    )
