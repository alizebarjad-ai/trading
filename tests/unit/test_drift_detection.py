"""Fail-closed tests for drift monitoring."""

from __future__ import annotations

import math

import pytest
from aat_strategy_lab.drift_detection import (
    drift_report,
    ks_statistic,
    performance_drift,
    population_stability_index,
)


def test_missing_or_small_samples_are_inconclusive_not_no_drift() -> None:
    empty = performance_drift([], [])
    assert empty["status"] == "insufficient_data"
    assert empty["drift_detected"] is None
    assert empty["severity"] == "insufficient_data"
    small = performance_drift([0.0] * 10, [0.0] * 10)
    assert small["status"] == "insufficient_data"
    assert small["drift_detected"] is None


def test_non_finite_and_non_numeric_observations_are_rejected() -> None:
    with pytest.raises(ValueError, match="finite"):
        population_stability_index([0.1, math.nan], [0.1, 0.2])
    with pytest.raises(ValueError, match="numeric"):
        ks_statistic([0.1, True], [0.1, 0.2])  # type: ignore[list-item]


def test_psi_and_ks_are_zero_for_identical_constant_samples() -> None:
    reference = [0.25] * 30
    current = [0.25] * 30
    assert population_stability_index(reference, current) == 0.0
    assert ks_statistic(reference, current) == 0.0
    report = performance_drift(reference, current)
    assert report["status"] == "evaluated"
    assert report["drift_detected"] is False


def test_distribution_shift_is_detected_with_sample_counts() -> None:
    reference = [index / 1000 for index in range(100)]
    current = [0.5 + index / 1000 for index in range(100)]
    report = performance_drift(reference, current)
    assert report["status"] == "evaluated"
    assert report["drift_detected"] is True
    assert report["severity"] == "high"
    assert report["reference_n"] == 100
    assert report["current_n"] == 100


def test_report_preserves_missing_features_as_inconclusive() -> None:
    report = drift_report(
        {"volatility": [0.1] * 30, "spread": [0.01] * 30},
        {"volatility": [0.1] * 30},
    )
    assert report["status"] == "evaluated"
    assert report["drift_detected"] is False
    assert report["features"]["spread"]["status"] == "insufficient_data"
    assert report["features"]["spread"]["drift_detected"] is None
    assert report["insufficient_feature_count"] == 1


def test_report_with_no_comparable_features_is_inconclusive() -> None:
    report = drift_report({"old": [0.1] * 30}, {"new": [0.1] * 30})
    assert report["status"] == "insufficient_data"
    assert report["drift_detected"] is None
    assert report["feature_count"] == 0
