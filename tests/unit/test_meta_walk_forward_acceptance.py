from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from aat_ml.meta_walk_forward_acceptance import (
    MetaWalkForwardAcceptanceError,
    assess_meta_walk_forward_acceptance,
)
from aat_ml.meta_walk_forward_runner import MetaWalkForwardEvaluation, MetaWalkForwardFoldResult


START = datetime(2026, 1, 1, tzinfo=UTC)


def _fold(index: int, *, metrics: dict[str, object] | None = None) -> MetaWalkForwardFoldResult:
    offset = timedelta(days=index * 10)
    values: dict[str, object] = {
        "brier": 0.16,
        "brier_raw": 0.18,
        "brier_climatology": 0.25,
        "brier_skill_score": 0.36,
        "log_loss": 0.5,
        "expected_calibration_error": 0.05,
        "n_train": 100,
        "n_calibration": 40,
        "n_test": 40,
        "test_class_counts": {"negative": 20, "positive": 20},
    }
    if metrics:
        values.update(metrics)
    return MetaWalkForwardFoldResult(
        fold_id=f"meta-wf-{index}",
        model_ref=f"meta:test:{index}",
        artifact_sha256=f"{index + 1:x}" * 64,
        metrics=values,  # type: ignore[arg-type]
        training_data_start=START + offset,
        training_data_end=START + offset + timedelta(days=2),
        training_label_end=START + offset + timedelta(days=2, hours=1),
        calibration_start=START + offset + timedelta(days=3),
        calibration_end=START + offset + timedelta(days=4),
        calibration_label_end=START + offset + timedelta(days=4, hours=1),
        test_start=START + offset + timedelta(days=5),
        test_end=START + offset + timedelta(days=6),
    )


def _evaluation(folds: tuple[MetaWalkForwardFoldResult, ...]) -> MetaWalkForwardEvaluation:
    return MetaWalkForwardEvaluation(
        instrument_id="instrument-1",
        instrument="EURUSD",
        timeframe="1h",
        policy_name="fee-adjusted",
        policy_version=1,
        policy_sha256="a" * 64,
        folds=folds,
    )


def test_walk_forward_acceptance_requires_stable_positive_skill_and_keeps_activation_blocked() -> None:
    report = assess_meta_walk_forward_acceptance(_evaluation(tuple(_fold(i) for i in range(3))))

    assert report.model_validation_passed is True
    assert report.promotion_ready is False
    assert report.activation_allowed is False
    assert report.status == "model_validation_passed_economic_validation_pending"
    assert report.aggregate_metrics["min_brier_skill_score"] == 0.36
    assert "economic_performance_after_costs_not_validated" in report.activation_blockers


def test_walk_forward_acceptance_rejects_too_few_folds() -> None:
    report = assess_meta_walk_forward_acceptance(_evaluation((_fold(0), _fold(1))))

    assert report.model_validation_passed is False
    assert "insufficient_walk_forward_folds:2<3" in report.validation_failures


def test_walk_forward_acceptance_rejects_a_fold_that_loses_to_baseline() -> None:
    poor = _fold(
        2,
        metrics={
            "brier": 0.30,
            "brier_raw": 0.28,
            "brier_climatology": 0.25,
            "brier_skill_score": -0.20,
        },
    )
    report = assess_meta_walk_forward_acceptance(_evaluation((_fold(0), _fold(1), poor)))

    assert report.model_validation_passed is False
    assert "non_positive_brier_skill:meta-wf-2" in report.validation_failures
    assert "calibration_degraded_brier:meta-wf-2" in report.validation_failures


def test_walk_forward_acceptance_rejects_missing_test_class_support() -> None:
    invalid = _fold(2, metrics={"test_class_counts": {"negative": 40, "positive": 0}})
    report = assess_meta_walk_forward_acceptance(_evaluation((_fold(0), _fold(1), invalid)))

    assert report.model_validation_passed is False
    assert "test_window_missing_both_classes:meta-wf-2" in report.validation_failures


def test_walk_forward_acceptance_rejects_non_finite_metrics() -> None:
    invalid = _fold(1, metrics={"expected_calibration_error": float("nan")})
    with pytest.raises(MetaWalkForwardAcceptanceError, match="must be finite"):
        assess_meta_walk_forward_acceptance(_evaluation((_fold(0), invalid, _fold(2))))


def test_walk_forward_acceptance_rejects_invalid_temporal_boundaries() -> None:
    invalid = replace(_fold(1), calibration_label_end=_fold(1).test_start)
    report = assess_meta_walk_forward_acceptance(_evaluation((_fold(0), invalid, _fold(2))))

    assert report.model_validation_passed is False
    assert "invalid_temporal_boundaries:meta-wf-1" in report.validation_failures
