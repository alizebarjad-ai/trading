"""Phase 3: strategy lab tables (docs/02 §6, docs/07).

Revision ID: 0009_strategy_lab
Revises: 0008_news_llm
"""

from __future__ import annotations

from alembic import op

revision = "0009_strategy_lab"
down_revision = "0008_news_llm"
branch_labels = None
depends_on = None

STATEMENTS: list[str] = [
    """
    CREATE TABLE strategy.strategies (
      strategy_id      UUID PRIMARY KEY,
      name             TEXT NOT NULL,
      family           TEXT NOT NULL CHECK (family IN
                       ('trend_following','momentum','mean_reversion','breakout',
                        'stat_arb','volatility','event_driven','cross_asset','multi_timeframe')),
      asset_class      TEXT NOT NULL CHECK (asset_class IN ('forex','equity','crypto')),
      origin           TEXT NOT NULL CHECK (origin IN ('human','generated')),
      created_at       TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE TABLE strategy.strategy_versions (
      strategy_id      UUID NOT NULL REFERENCES strategy.strategies,
      version          INTEGER NOT NULL,
      code_hash        TEXT NOT NULL,
      entrypoint       TEXT NOT NULL,
      params_schema    JSONB NOT NULL,
      manifest         JSONB NOT NULL,
      status           TEXT NOT NULL CHECK (status IN
                       ('draft','hypothesis','coded','backtested','optimized',
                        'validated','paper','live_candidate','live','suspended','retired')),
      parent_version   INTEGER,
      created_by       TEXT NOT NULL,
      created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
      PRIMARY KEY (strategy_id, version)
    )
    """,
    """
    CREATE TABLE strategy.backtest_runs (
      run_id           UUID PRIMARY KEY,
      strategy_id      UUID NOT NULL,
      version          INTEGER NOT NULL,
      universe         TEXT[] NOT NULL,
      timeframes       TEXT[] NOT NULL,
      period_start     TIMESTAMPTZ NOT NULL,
      period_end       TIMESTAMPTZ NOT NULL,
      data_version     TEXT NOT NULL,
      cost_model       JSONB NOT NULL,
      params           JSONB NOT NULL,
      metrics          JSONB NOT NULL,
      equity_curve_ref TEXT NOT NULL,
      is_oos           BOOLEAN NOT NULL DEFAULT FALSE,
      created_at       TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE TABLE strategy.validation_reports (
      report_id        UUID PRIMARY KEY,
      strategy_id      UUID NOT NULL,
      version          INTEGER NOT NULL,
      kind             TEXT NOT NULL CHECK (kind IN
                       ('walk_forward','monte_carlo','stress','sensitivity',
                        'survivorship','tail_risk','combined')),
      input_runs       UUID[] NOT NULL,
      result           JSONB NOT NULL,
      passed           BOOLEAN NOT NULL,
      created_at       TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE TABLE strategy.deployments (
      deployment_id    UUID PRIMARY KEY,
      strategy_id      UUID NOT NULL,
      version          INTEGER NOT NULL,
      portfolio_id     UUID NOT NULL REFERENCES core.portfolios,
      mode             TEXT NOT NULL CHECK (mode IN ('paper','live')),
      params           JSONB NOT NULL,
      capital_alloc    NUMERIC(20,8),
      status           TEXT NOT NULL CHECK (status IN ('pending','active','paused','retired')),
      activated_by     TEXT NOT NULL,
      activated_at     TIMESTAMPTZ,
      retired_at       TIMESTAMPTZ
    )
    """,
    "CREATE INDEX ix_backtest_runs_strategy ON strategy.backtest_runs (strategy_id, version)",
    "CREATE INDEX ix_validation_reports_strategy ON strategy.validation_reports (strategy_id, version)",
]

DOWNGRADE: list[str] = [
    "DROP TABLE IF EXISTS strategy.deployments",
    "DROP TABLE IF EXISTS strategy.validation_reports",
    "DROP TABLE IF EXISTS strategy.backtest_runs",
    "DROP TABLE IF EXISTS strategy.strategy_versions",
    "DROP TABLE IF EXISTS strategy.strategies",
]


def upgrade() -> None:
    op.execute("CREATE SCHEMA IF NOT EXISTS strategy")
    for stmt in STATEMENTS:
        op.execute(stmt)


def downgrade() -> None:
    for stmt in DOWNGRADE:
        op.execute(stmt)
