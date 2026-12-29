"""Versioned broker instrument specifications and trading costs.

Revision ID: 0019_broker_instrument_specs
Revises: 0018_idempotency_claims

The migration is additive. It does not rewrite market_data.instruments, historical
bars, or existing spread observations. Unknown broker costs remain NULL rather
than being silently treated as zero.
"""
from __future__ import annotations

from alembic import op

revision = "0019_broker_instrument_specs"
down_revision = "0018_idempotency_claims"
branch_labels = None
depends_on = None

STATEMENTS: list[str] = [
    """
    CREATE TABLE market_data.instrument_specs (
      spec_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
      instrument_id UUID NOT NULL REFERENCES market_data.instruments(instrument_id),
      source TEXT NOT NULL,
      effective_from TIMESTAMPTZ NOT NULL,
      effective_to TIMESTAMPTZ,
      observed_at TIMESTAMPTZ NOT NULL,
      received_at TIMESTAMPTZ NOT NULL DEFAULT now(),
      digits INTEGER,
      point NUMERIC(24,10),
      tick_size NUMERIC(24,10) NOT NULL,
      tick_value_profit NUMERIC(24,10),
      tick_value_loss NUMERIC(24,10),
      volume_min NUMERIC(24,10),
      volume_max NUMERIC(24,10),
      volume_step NUMERIC(24,10) NOT NULL,
      stops_level INTEGER,
      freeze_level INTEGER,
      trade_calc_mode TEXT,
      base_currency TEXT,
      profit_currency TEXT,
      margin_currency TEXT,
      contract_size NUMERIC(24,10) NOT NULL,
      verified BOOLEAN NOT NULL DEFAULT FALSE,
      raw_spec JSONB NOT NULL DEFAULT '{}'::jsonb,
      CONSTRAINT instrument_specs_effective_window_check
        CHECK (effective_to IS NULL OR effective_to > effective_from),
      CONSTRAINT instrument_specs_digits_check
        CHECK (digits IS NULL OR digits >= 0),
      CONSTRAINT instrument_specs_positive_values_check
        CHECK (
          tick_size > 0 AND volume_step > 0 AND contract_size > 0
          AND (point IS NULL OR point > 0)
          AND (tick_value_profit IS NULL OR tick_value_profit >= 0)
          AND (tick_value_loss IS NULL OR tick_value_loss >= 0)
          AND (volume_min IS NULL OR volume_min > 0)
          AND (volume_max IS NULL OR volume_max > 0)
          AND (volume_min IS NULL OR volume_max IS NULL OR volume_max >= volume_min)
          AND (stops_level IS NULL OR stops_level >= 0)
          AND (freeze_level IS NULL OR freeze_level >= 0)
        ),
      CONSTRAINT instrument_specs_source_window_key
        UNIQUE (instrument_id, source, effective_from)
    )
    """,
    """
    CREATE INDEX ix_instrument_specs_asof
      ON market_data.instrument_specs (instrument_id, source, effective_from DESC, received_at DESC)
    """,
    """
    CREATE TABLE market_data.instrument_costs (
      cost_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
      instrument_id UUID NOT NULL REFERENCES market_data.instruments(instrument_id),
      source TEXT NOT NULL,
      effective_from TIMESTAMPTZ NOT NULL,
      effective_to TIMESTAMPTZ,
      observed_at TIMESTAMPTZ NOT NULL,
      received_at TIMESTAMPTZ NOT NULL DEFAULT now(),
      commission_value NUMERIC(24,10),
      commission_currency TEXT,
      commission_basis TEXT,
      commission_side TEXT,
      swap_long NUMERIC(24,10),
      swap_short NUMERIC(24,10),
      swap_mode TEXT,
      triple_swap_day SMALLINT,
      verified BOOLEAN NOT NULL DEFAULT FALSE,
      raw_costs JSONB NOT NULL DEFAULT '{}'::jsonb,
      CONSTRAINT instrument_costs_effective_window_check
        CHECK (effective_to IS NULL OR effective_to > effective_from),
      CONSTRAINT instrument_costs_commission_check
        CHECK (
          commission_value IS NULL OR commission_value >= 0
        ),
      CONSTRAINT instrument_costs_commission_basis_check
        CHECK (commission_basis IS NULL OR commission_basis IN ('per_lot', 'notional_bps', 'per_order')),
      CONSTRAINT instrument_costs_commission_side_check
        CHECK (commission_side IS NULL OR commission_side IN ('per_side', 'round_turn')),
      CONSTRAINT instrument_costs_triple_swap_day_check
        CHECK (triple_swap_day IS NULL OR triple_swap_day BETWEEN 1 AND 7),
      CONSTRAINT instrument_costs_source_window_key
        UNIQUE (instrument_id, source, effective_from)
    )
    """,
    """
    CREATE INDEX ix_instrument_costs_asof
      ON market_data.instrument_costs (instrument_id, source, effective_from DESC, received_at DESC)
    """,
    """
    ALTER TABLE market_data.instruments
      DROP CONSTRAINT instruments_asset_class_check,
      ADD CONSTRAINT instruments_asset_class_check
        CHECK (asset_class IN ('forex', 'equity', 'etf', 'crypto', 'gold'))
    """,
]

DOWNGRADE: list[str] = [
    "DROP TABLE IF EXISTS market_data.instrument_costs",
    "DROP TABLE IF EXISTS market_data.instrument_specs",
    """
    DO $$
    BEGIN
      IF EXISTS (SELECT 1 FROM market_data.instruments WHERE asset_class = 'gold') THEN
        RAISE EXCEPTION 'Cannot downgrade broker specs while gold instruments remain registered';
      END IF;
    END
    $$
    """,
    """
    ALTER TABLE market_data.instruments
      DROP CONSTRAINT instruments_asset_class_check,
      ADD CONSTRAINT instruments_asset_class_check
        CHECK (asset_class IN ('forex', 'equity', 'etf', 'crypto'))
    """,
]


def upgrade() -> None:
    for statement in STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    for statement in DOWNGRADE:
        op.execute(statement)
