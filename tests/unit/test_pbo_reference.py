"""Reference tests for PBO / CSCV with hand-computed expected values."""

from __future__ import annotations

import math

import numpy as np

from aat_strategy_lab.statistical_validation import cscv_analysis, probability_of_backtest_overfitting

EPS = 1e-9


def test_pbo_reference_overfit_case() -> None:
    # Strategy 0 wins in-sample in block 0, strategy 1 in block 1.
    # IS-best fails out-of-sample in both combinations -> PBO = 1.0.
    returns = np.array([[2.0, 1.0, 0.0, 0.0], [0.0, 0.0, 2.0, 1.0]])
    result = cscv_analysis(returns, n_subperiods=2)
    assert result["pbo"] == 1.0
    assert result["oos_ranks"] == [2, 2]
    assert result["relative_ranks"] == [1.0, 1.0]
    # logit(1.0 clamped to 1-eps)
    expected_logit = math.log((1 - EPS) / EPS)
    for lr in result["logit_lambdas"]:
        assert math.isclose(lr, expected_logit, rel_tol=1e-6)


def test_pbo_reference_consistent_case() -> None:
    # Strategy 0 wins in-sample and out-of-sample in both blocks -> PBO = 0.0.
    returns = np.array([[2.0, 1.0, 2.0, 1.0], [0.0, 0.0, 0.0, 0.0]])
    result = cscv_analysis(returns, n_subperiods=2)
    assert result["pbo"] == 0.0
    assert result["oos_ranks"] == [1, 1]
    assert result["relative_ranks"] == [0.0, 0.0]
    expected_logit = math.log(EPS / (1 - EPS))
    for lr in result["logit_lambdas"]:
        assert math.isclose(lr, expected_logit, rel_tol=1e-6)


def test_pbo_invalid_dimensions() -> None:
    r = np.array([[1.0, 2.0, 3.0, 4.0]])
    assert probability_of_backtest_overfitting(r) == 1.0
    r2 = np.array([[1.0, 2.0], [3.0, 4.0]])
    assert probability_of_backtest_overfitting(r2) == 1.0


def test_pbo_orientation_explicit() -> None:
    returns = np.array(
        [
            [2.0, 1.0, 0.0, 0.0],
            [0.0, 0.0, 2.0, 1.0],
            [2.0, 1.0, 2.0, 1.0],
            [0.0, 0.0, 0.0, 0.0],
        ]
    )
    # periods x strategies orientation
    res = cscv_analysis(returns, n_subperiods=2, orientation="periods_x_strategies")
    res2 = cscv_analysis(returns.T, n_subperiods=2, orientation="strategies_x_periods")
    assert res["pbo"] == res2["pbo"]


def test_pbo_wrapper_returns_float() -> None:
    returns = np.array([[2.0, 1.0, 2.0, 1.0], [0.0, 0.0, 0.0, 0.0]])
    val = probability_of_backtest_overfitting(returns, n_subperiods=2)
    assert isinstance(val, float)
    assert val == 0.0
