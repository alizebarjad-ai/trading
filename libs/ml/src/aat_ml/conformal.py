"""Conformal prediction for uncertainty quantification.

Provides prediction sets with coverage guarantees. Uses split conformal
method: calibrate on a held-out set, then produce prediction sets for new
data with guaranteed marginal coverage.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class ConformalResult:
    prediction_sets: list[list[int]]
    threshold: float
    coverage: float
    avg_set_size: float


def split_conformal_classification(
    calib_probs: np.ndarray,
    calib_labels: np.ndarray,
    test_probs: np.ndarray,
    alpha: float = 0.1,
) -> ConformalResult:
    """Split conformal for multiclass classification.

    calib_probs: (n_calib, K) predicted probabilities on calibration set
    calib_labels: (n_calib,) true labels
    test_probs: (n_test, K) predicted probabilities on test set
    alpha: miscoverage level (1-alpha = target coverage)
    """
    n_calib = len(calib_labels)
    # Nonconformity score: 1 - probability of true class
    scores = 1.0 - calib_probs[np.arange(n_calib), calib_labels]
    # Quantile threshold
    q_level = np.ceil((n_calib + 1) * (1 - alpha)) / n_calib
    q_level = min(q_level, 1.0)
    threshold = float(np.quantile(scores, q_level, method="higher"))

    # Build prediction sets for test
    sets: list[list[int]] = []
    for i in range(len(test_probs)):
        s = [cls for cls in range(test_probs.shape[1]) if (1.0 - test_probs[i, cls]) <= threshold]
        if not s:
            s = [int(np.argmax(test_probs[i]))]
        sets.append(s)

    # Empirical coverage on calibration (for reporting)
    calib_sets: list[list[int]] = []
    for i in range(n_calib):
        s = [cls for cls in range(calib_probs.shape[1]) if (1.0 - calib_probs[i, cls]) <= threshold]
        if not s:
            s = [int(np.argmax(calib_probs[i]))]
        calib_sets.append(s)
    covered = sum(1 for i in range(n_calib) if calib_labels[i] in calib_sets[i])
    coverage = covered / n_calib if n_calib > 0 else 0.0
    avg_size = sum(len(s) for s in sets) / len(sets) if sets else 0.0

    return ConformalResult(
        prediction_sets=sets,
        threshold=round(threshold, 6),
        coverage=round(coverage, 6),
        avg_set_size=round(avg_size, 4),
    )


def conformal_interval_regression(
    calib_residuals: np.ndarray,
    test_preds: np.ndarray,
    alpha: float = 0.1,
) -> tuple[np.ndarray, np.ndarray]:
    """Conformal prediction intervals for regression.

    Returns (lower_bounds, upper_bounds) arrays.
    """
    n = len(calib_residuals)
    q_level = np.ceil((n + 1) * (1 - alpha)) / n
    q_level = min(q_level, 1.0)
    half_width = float(np.quantile(np.abs(calib_residuals), q_level, method="higher"))
    lower = test_preds - half_width
    upper = test_preds + half_width
    return lower, upper


def prediction_set_entropy(pred_set: list[int], probs: np.ndarray) -> float:
    """Entropy of the prediction set (higher = more uncertain)."""
    if len(pred_set) <= 1:
        return 0.0
    p = probs[pred_set]
    p = p / p.sum() if p.sum() > 0 else np.ones(len(p)) / len(p)
    return float(-np.sum(p * np.log(p + 1e-12)))
