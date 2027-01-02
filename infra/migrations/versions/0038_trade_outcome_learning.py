"""Persist end-to-end trade outcome attribution and advisory learning evidence.

Revision ID: 0038_trade_outcome_learning
Revises: 0037_meta_inference_logs
"""
from __future__ import annotations

from alembic import op

revision = "0038_trade_outcome_learning"
down_revision = "0037_meta_inference_logs"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE trading.decisions ADD COLUMN meta_training_row_id UUID "
        "REFERENCES ml.meta_training_rows(row_id) ON DELETE RESTRICT"
    )
    op.execute(
        "ALTER TABLE trading.decisions ADD COLUMN meta_inference_id UUID "
        "REFERENCES ml.meta_inference_logs(inference_id) ON DELETE RESTRICT"
    )
    op.execute(
        "ALTER TABLE trading.positions ADD COLUMN entry_decision_id UUID "
        "REFERENCES trading.decisions(decision_id) ON DELETE RESTRICT"
    )
    op.execute(
        "CREATE INDEX ix_decisions_meta_training_row ON trading.decisions(meta_training_row_id) "
        "WHERE meta_training_row_id IS NOT NULL"
    )
    op.execute(
        "ALTER TABLE trading.fills ADD COLUMN received_at TIMESTAMPTZ NOT NULL DEFAULT now()"
    )
    op.execute(
        "ALTER TABLE trading.fills ADD COLUMN fee_reported BOOLEAN NOT NULL DEFAULT FALSE"
    )
    op.execute(
        """
        CREATE TABLE trading.position_fill_links (
          fill_id UUID PRIMARY KEY REFERENCES trading.fills(fill_id) ON DELETE RESTRICT,
          position_id UUID NOT NULL REFERENCES trading.positions(position_id) ON DELETE RESTRICT,
          decision_id UUID NOT NULL REFERENCES trading.decisions(decision_id) ON DELETE RESTRICT,
          role TEXT NOT NULL CHECK (role IN ('entry','exit')),
          created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
          UNIQUE (position_id, fill_id)
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_position_fill_links_position_role ON trading.position_fill_links(position_id, role)"
    )
    op.execute(
        """
        CREATE TABLE trading.position_cost_events (
          cost_event_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
          position_id UUID NOT NULL REFERENCES trading.positions(position_id) ON DELETE RESTRICT,
          component TEXT NOT NULL CHECK (component IN ('commission','swap','funding','borrow','other')),
          amount NUMERIC(28,12) NOT NULL,
          currency TEXT NOT NULL,
          occurred_at TIMESTAMPTZ NOT NULL,
          received_at TIMESTAMPTZ NOT NULL,
          source TEXT NOT NULL,
          source_event_id TEXT NOT NULL,
          source_data_version TEXT NOT NULL,
          verified BOOLEAN NOT NULL DEFAULT FALSE,
          source_ref JSONB NOT NULL,
          created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
          UNIQUE (position_id, source, source_event_id),
          CHECK (received_at >= occurred_at),
          CHECK (jsonb_typeof(source_ref) = 'object')
        )
        """
    )
    op.execute(
        """
        CREATE TABLE trading.position_cost_coverage (
          coverage_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
          position_id UUID NOT NULL REFERENCES trading.positions(position_id) ON DELETE RESTRICT,
          component TEXT NOT NULL CHECK (component IN ('commission','financing')),
          coverage_start TIMESTAMPTZ NOT NULL,
          coverage_end TIMESTAMPTZ NOT NULL,
          status TEXT NOT NULL CHECK (status IN ('complete','partial','unknown','not_applicable')),
          verified BOOLEAN NOT NULL DEFAULT FALSE,
          source TEXT NOT NULL,
          source_ref JSONB NOT NULL,
          coverage_sha256 TEXT NOT NULL,
          created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
          UNIQUE (position_id, component, coverage_sha256),
          CHECK (coverage_end >= coverage_start),
          CHECK (coverage_sha256 ~ '^[0-9a-f]{64}$'),
          CHECK (jsonb_typeof(source_ref) = 'object')
        )
        """
    )
    op.execute(
        """
        CREATE TABLE ml.trade_outcome_attributions (
          attribution_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
          position_id UUID NOT NULL REFERENCES trading.positions(position_id) ON DELETE RESTRICT,
          entry_decision_id UUID REFERENCES trading.decisions(decision_id) ON DELETE RESTRICT,
          meta_training_row_id UUID REFERENCES ml.meta_training_rows(row_id) ON DELETE RESTRICT,
          meta_inference_id UUID REFERENCES ml.meta_inference_logs(inference_id) ON DELETE RESTRICT,
          instrument_id UUID NOT NULL REFERENCES market_data.instruments(instrument_id) ON DELETE RESTRICT,
          strategy_id UUID NOT NULL REFERENCES strategy.strategies(strategy_id) ON DELETE RESTRICT,
          strategy_version INTEGER NOT NULL CHECK (strategy_version > 0),
          venue TEXT NOT NULL,
          side TEXT NOT NULL CHECK (side IN ('long','short')),
          entry_at TIMESTAMPTZ NOT NULL,
          exit_at TIMESTAMPTZ NOT NULL,
          quantity NUMERIC(28,12) CHECK (quantity IS NULL OR quantity > 0),
          entry_vwap NUMERIC(28,12) CHECK (entry_vwap IS NULL OR entry_vwap > 0),
          exit_vwap NUMERIC(28,12) CHECK (exit_vwap IS NULL OR exit_vwap > 0),
          gross_pnl NUMERIC(28,12),
          gross_return NUMERIC(20,12),
          fees NUMERIC(28,12),
          financing NUMERIC(28,12),
          cost_return NUMERIC(20,12),
          net_pnl NUMERIC(28,12),
          net_return NUMERIC(20,12),
          label SMALLINT CHECK (label IS NULL OR label IN (0,1)),
          status TEXT NOT NULL CHECK (status IN ('eligible','blocked','not_linked')),
          reason_codes TEXT[] NOT NULL DEFAULT ARRAY[]::TEXT[],
          outcome_refs JSONB NOT NULL,
          source_data_version TEXT NOT NULL,
          policy_name TEXT NOT NULL,
          policy_version INTEGER NOT NULL CHECK (policy_version > 0),
          created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
          UNIQUE (position_id, source_data_version, policy_name, policy_version),
          CHECK (exit_at > entry_at),
          CHECK (source_data_version ~ '^[0-9a-f]{64}$'),
          CHECK (jsonb_typeof(outcome_refs) = 'object'),
          CHECK (
            (status = 'eligible' AND meta_training_row_id IS NOT NULL
              AND fees IS NOT NULL AND financing IS NOT NULL
              AND cost_return IS NOT NULL AND net_pnl IS NOT NULL
              AND net_return IS NOT NULL AND label IS NOT NULL)
            OR status <> 'eligible'
          )
        )
        """
    )
    op.execute(
        """
        CREATE INDEX ix_trade_outcomes_scope_time
          ON ml.trade_outcome_attributions (instrument_id, strategy_id, exit_at, created_at)
          WHERE status IN ('eligible','not_linked')
        """
    )
    op.execute(
        """
        CREATE TABLE ml.trade_learning_proposals (
          proposal_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
          instrument_id UUID REFERENCES market_data.instruments(instrument_id) ON DELETE RESTRICT,
          strategy_id UUID REFERENCES strategy.strategies(strategy_id) ON DELETE RESTRICT,
          scope_key TEXT NOT NULL,
          status TEXT NOT NULL CHECK (status IN ('insufficient_data','stable','drift_detected')),
          severity TEXT NOT NULL CHECK (severity IN ('insufficient_data','low','moderate','high')),
          recommendation TEXT NOT NULL CHECK (recommendation IN (
            'collect_more_outcomes','continue_monitoring','review_strategy','propose_inactive_candidate'
          )),
          report JSONB NOT NULL,
          attribution_ids JSONB NOT NULL,
          evidence_sha256 TEXT NOT NULL,
          created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
          CHECK (evidence_sha256 ~ '^[0-9a-f]{64}$'),
          CHECK (jsonb_typeof(report) = 'object'),
          CHECK (jsonb_typeof(attribution_ids) = 'array'),
          UNIQUE (evidence_sha256)
        )
        """
    )
    for table, fn in (
        ("trading.position_fill_links", "trading.forbid_position_fill_link_mutation"),
        ("trading.position_cost_events", "trading.forbid_position_cost_event_mutation"),
        ("trading.position_cost_coverage", "trading.forbid_position_cost_coverage_mutation"),
        ("ml.trade_outcome_attributions", "ml.forbid_trade_outcome_attribution_mutation"),
        ("ml.trade_learning_proposals", "ml.forbid_trade_learning_proposal_mutation"),
    ):
        op.execute(
            f"CREATE OR REPLACE FUNCTION {fn}() RETURNS trigger LANGUAGE plpgsql AS $$ "
            f"BEGIN RAISE EXCEPTION '{table} is append-only'; END $$"
        )
        op.execute(
            f"CREATE TRIGGER {fn.split('.')[-1]} BEFORE UPDATE OR DELETE ON {table} "
            f"FOR EACH ROW EXECUTE FUNCTION {fn}()"
        )


def downgrade() -> None:
    for table, fn in (
        ("ml.trade_learning_proposals", "ml.forbid_trade_learning_proposal_mutation"),
        ("ml.trade_outcome_attributions", "ml.forbid_trade_outcome_attribution_mutation"),
        ("trading.position_cost_coverage", "trading.forbid_position_cost_coverage_mutation"),
        ("trading.position_cost_events", "trading.forbid_position_cost_event_mutation"),
        ("trading.position_fill_links", "trading.forbid_position_fill_link_mutation"),
    ):
        op.execute(f"DROP TRIGGER IF EXISTS {fn.split('.')[-1]} ON {table}")
        op.execute(f"DROP FUNCTION IF EXISTS {fn}()")
        op.execute(f"DROP TABLE IF EXISTS {table}")
    op.execute("DROP INDEX IF EXISTS ix_trade_outcomes_scope_time")
    op.execute("DROP INDEX IF EXISTS ix_position_fill_links_position_role")
    op.execute("DROP INDEX IF EXISTS ix_decisions_meta_training_row")
    op.execute("ALTER TABLE trading.fills DROP COLUMN IF EXISTS fee_reported")
    op.execute("ALTER TABLE trading.fills DROP COLUMN IF EXISTS received_at")
    op.execute("ALTER TABLE trading.positions DROP COLUMN IF EXISTS entry_decision_id")
    op.execute("ALTER TABLE trading.decisions DROP COLUMN IF EXISTS meta_inference_id")
    op.execute("ALTER TABLE trading.decisions DROP COLUMN IF EXISTS meta_training_row_id")
