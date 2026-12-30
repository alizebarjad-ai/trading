"""Contract tests for the backtest-to-Risk-Kernel adapter."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from aat_risk.rules import Evaluation
from aat_strategy_lab.costs import CostModel
from aat_strategy_lab.risk_adapter import evaluate_backtest_entry


def _evaluate(**overrides: Any) -> Evaluation:
    ts = datetime(2026, 12, 1, tzinfo=UTC)
    args: dict[str, Any] = {
        "symbol": "EUR-USD",
        "signal": {
            "direction": "long",
            "entry_price": 100.0,
            "stop_price": 98.0,
            "take_profit_price": 104.0,
        },
        "signal_bar_ts": ts,
        "timeframe_seconds": 3600,
        "family": "mean_reversion",
        "regime": "sideways",
        "equity": 10000.0,
        "start_equity": 10000.0,
        "realized_pnl": 0.0,
        "unrealized_pnl": 0.0,
        "peak_equity": 10000.0,
        "strategy_id": str(uuid4()),
        "strategy_version": 1,
        "cost_model": CostModel(
            venue="test",
            asset_class="equity",
            spread_bps=1.0,
            commission_bps=0.0,
            slippage_base_bps=0.0,
            slippage_k_sqrt=0.0,
            contract_size=1.0,
            lot_step=0.01,
        ),
        "params": {"risk_per_trade": 0.016},
        "fx_rate": 1.0,
        "open_positions": [],
        "allowed_symbols": ("EUR-USD",),
    }
    args.update(overrides)
    return evaluate_backtest_entry(**args)


def test_backtest_risk_kernel_enforces_hard_per_trade_risk_floor() -> None:
    result = _evaluate()
    assert result.approved_quantity is not None
    risk = float(result.approved_quantity) * 2.0
    assert risk <= 10000.0 * 0.005
    assert any(check.code == "R013" for check in result.checks)


def test_backtest_risk_kernel_blocks_daily_loss_breach() -> None:
    result = _evaluate(realized_pnl=-101.0)
    assert result.reason_codes == ["R007"]
    assert result.approved_quantity is None


def test_backtest_risk_kernel_blocks_account_drawdown_stop() -> None:
    result = _evaluate(equity=8900.0, peak_equity=10000.0)
    assert result.reason_codes == ["R008"]
    assert result.approved_quantity is None


def test_backtest_risk_kernel_resizes_at_shared_open_risk_cap() -> None:
    result = _evaluate(
        params={"risk_per_trade": 0.016, "max_open_risk_pct": 2.0},
        open_positions=[
            {
                "symbol": "GBP-USD",
                "family": "mean_reversion",
                "strategy_id": str(uuid4()),
                "side": "long",
                "quantity": 1.0,
                "notional": 0.0,
                "open_risk": 199.9,
            }
        ],
    )
    assert result.approved_quantity is not None
    assert any(check.code == "R014" and check.result == "resize" for check in result.checks)


def test_backtest_risk_kernel_blocks_spread_above_policy_limit() -> None:
    wide_spread = CostModel(
        venue="test",
        asset_class="equity",
        spread_bps=20.0,
        commission_bps=0.0,
        slippage_base_bps=0.0,
        slippage_k_sqrt=0.0,
    )
    result = _evaluate(cost_model=wide_spread)
    assert result.reason_codes == ["R018"]
    assert result.approved_quantity is None


def test_backtest_risk_kernel_applies_strategy_family_regime_gate() -> None:
    result = _evaluate(family="trend_following", regime="sideways")
    assert result.reason_codes == ["R010"]
    assert result.approved_quantity is None
