"""Phase 4: risk kernel tables (docs/02 §8, docs/06).

Revision ID: 0010_risk_kernel
Revises: 0009_strategy_lab
"""

from __future__ import annotations

import json
from typing import Any

from alembic import op

revision = "0010_risk_kernel"
down_revision = "0009_strategy_lab"
branch_labels = None
depends_on = None

SEED_POLICY_ID = "00000000-0000-0000-0000-000000000400"

DEFAULT_POLICY_PARAMS: dict[str, Any] = {
    "risk_per_trade_pct": "0.25",
    "max_risk_per_trade_pct": "0.50",
    "max_open_risk_pct": "2.0",
    "daily_loss_limit_pct": "1.0",
    "drawdown_warning_pct": "5.0",
    "drawdown_stop_pct": "10.0",
    "max_leverage": "0",
    "max_instrument_concentration_pct": "20",
    "max_family_concentration_pct": "40",
    "max_correlated_exposure_pct": "40",
    "correlation_threshold": "0.7",
    "correlation_window_days": 60,
    "max_decision_age_s": 30,
    "max_exit_decision_age_s": 5,
    "max_bar_staleness_bars": 2,
    "max_spread_bps": "10",
    "max_participation": "0.01",
    "cross_portfolio_max_exposure_pct": "50",
    "allowed_instruments": [
        "EURUSD",
        "GBPUSD",
        "USDJPY",
        "AAPL",
        "MSFT",
        "SPY",
        "QQQ",
        "XLK",
        "BTC-USD",
        "ETH-USD",
    ],
    "allowed_families_by_regime": {
        "bull": ["trend_following", "momentum", "breakout", "multi_timeframe"],
        "bear": ["trend_following", "breakout", "volatility"],
        "sideways": ["mean_reversion", "stat_arb"],
        "high_volatility": ["volatility", "breakout"],
        "low_volatility": ["mean_reversion", "stat_arb"],
        "crisis_shock": [],
        "trend_transition": ["trend_following", "breakout"],
    },
    "kill_switch_on_drawdown": True,
}

STATEMENTS: list[str] = [
    """
    CREATE TABLE risk.risk_decisions (
      risk_decision_id UUID PRIMARY KEY,
      decision_ref     TEXT NOT NULL UNIQUE,
      portfolio_id     UUID NOT NULL,
      account_id       UUID NOT NULL,
      mode             TEXT NOT NULL,
      policy_id        UUID NOT NULL REFERENCES core.risk_policies,
      verdict          TEXT NOT NULL CHECK (verdict IN ('approve','resize','reject')),
      reason_codes     TEXT[] NOT NULL,
      approved_qty     NUMERIC(24,8),
      checks           JSONB NOT NULL,
      signature        TEXT NOT NULL,
      decided_at       TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    "CREATE INDEX ix_risk_decisions_portfolio ON risk.risk_decisions (portfolio_id, decided_at DESC)",
    """
    CREATE TABLE risk.daily_state (
      portfolio_id   UUID NOT NULL,
      trading_day    DATE NOT NULL,
      start_equity   NUMERIC(20,8) NOT NULL,
      realized_pnl   NUMERIC(20,8) NOT NULL DEFAULT 0,
      unrealized_pnl NUMERIC(20,8) NOT NULL DEFAULT 0,
      peak_equity    NUMERIC(20,8) NOT NULL,
      open_risk      NUMERIC(20,8) NOT NULL DEFAULT 0,
      halted         BOOLEAN NOT NULL DEFAULT FALSE,
      PRIMARY KEY (portfolio_id, trading_day)
    )
    """,
    """
    CREATE TABLE risk.kill_switch (
      id           BIGSERIAL PRIMARY KEY,
      scope        TEXT NOT NULL CHECK (scope IN ('global','portfolio','strategy')),
      scope_ref    TEXT,
      state        TEXT NOT NULL CHECK (state IN ('armed','triggered','released')),
      reason       TEXT NOT NULL,
      triggered_by TEXT NOT NULL,
      triggered_at TIMESTAMPTZ NOT NULL DEFAULT now(),
      released_by  TEXT,
      released_at  TIMESTAMPTZ,
      release_ref  TEXT
    )
    """,
    "CREATE UNIQUE INDEX ux_kill_switch_triggered ON risk.kill_switch (scope, COALESCE(scope_ref, '*')) "
    "WHERE state = 'triggered'",
    f"""
    INSERT INTO core.risk_policies (policy_id, portfolio_id, version, effective_from, params, approved_by)
    VALUES ('{SEED_POLICY_ID}', NULL, 1, now(), CAST('{json.dumps(DEFAULT_POLICY_PARAMS)}' AS jsonb),
            'system:phase4_migration')
    ON CONFLICT (policy_id) DO NOTHING
    """,
]

DOWNGRADE: list[str] = [
    f"DELETE FROM core.risk_policies WHERE policy_id = '{SEED_POLICY_ID}'",
    "DROP TABLE IF EXISTS risk.kill_switch",
    "DROP TABLE IF EXISTS risk.daily_state",
    "DROP TABLE IF EXISTS risk.risk_decisions",
    "DROP SCHEMA IF EXISTS risk",
]


def upgrade() -> None:
    op.execute("CREATE SCHEMA IF NOT EXISTS risk")
    for stmt in STATEMENTS:
        op.execute(stmt)


def downgrade() -> None:
    for stmt in DOWNGRADE:
        op.execute(stmt)
