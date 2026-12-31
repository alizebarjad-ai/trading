"""Conservative model-only acceptance checks for MetaLearner walk-forward results.

Economic strategy validation and activation are deliberately outside this module.
A passing report is not permission to promote or activate a trading model.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from aat_ml.meta_walk_forward_runner import MetaWalkForwardEvaluation


class MetaWalkForwardAcceptanceError(ValueError):
    """Raised when a walk-forward result cannot be assessed safely."""


@dataclass(frozen=True)
class MetaWalkForwardAcceptanceReport:
    instrument_id: str
    instrument: str
    timeframe: str
    fold_count: int
    model_validation_passed: bool
    promotion_ready: bool
    activation_allowed: bool
    validation_failures: tuple[str, ...]
    activation_blockers: tuple[str, ...]
    aggregate_metrics: dict[str, float | int]
    status: str


def _finite_metric(metrics: dict[str, Any], key: str) -> float:
    value = metrics.get(key)
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise MetaWalkForwardAcceptanceError(f"fold metric {key} must be numeric")
    numeric = float(value)
    if not math.isfinite(numeric):
        raise MetaWalkForwardAcceptanceError(f"fold metric {key} must be finite")
    return numeric


def _sample_count(metrics: dict[str, Any], key: str) -> int:
    value = metrics.get(key)
    if type(value) is not int or value < 1:
        raise MetaWalkForwardAcceptanceError(f"fold metric {key} must be a positive integer")
    return value


def assess_meta_walk_forward_acceptance(
    evaluation: MetaWalkForwardEvaluation,
    *,
    min_folds: int = 3,
) -> MetaWalkForwardAcceptanceReport:
    """Assess temporal model evidence without claiming economic or live readiness.

    The gate requires multiple independent chronological folds, positive
    baseline-relative Brier skill in every fold, non-degraded Brier calibration,
    finite calibration/log-loss metrics, and both outcome classes in each test
    window. Strategy returns after costs are not available here and therefore
    remain an explicit promotion blocker.
    """
    if not isinstance(evaluation, MetaWalkForwardEvaluation):
        raise MetaWalkForwardAcceptanceError("evaluation must be a MetaWalkForwardEvaluation")
    if type(min_folds) is not int or min_folds < 2:
        raise MetaWalkForwardAcceptanceError("min_folds must be an integer >= 2")

    failures: list[str] = []
    folds = evaluation.folds
    if len({fold.fold_id for fold in folds}) != len(folds):
        raise MetaWalkForwardAcceptanceError("walk-forward evaluation contains duplicate fold IDs")
    if len(folds) < min_folds:
        failures.append(f"insufficient_walk_forward_folds:{len(folds)}<{min_folds}")

    briers: list[float] = []
    skill_scores: list[float] = []
    log_losses: list[float] = []
    calibration_errors: list[float] = []
    total_train = total_calibration = total_test = 0

    for fold in folds:
        if not (
            fold.training_data_start <= fold.training_data_end
            and fold.training_data_end <= fold.training_label_end
            and fold.training_label_end < fold.calibration_start
            and fold.calibration_start <= fold.calibration_end
            and fold.calibration_label_end < fold.test_start
            and fold.test_start <= fold.test_end
        ):
            failures.append(f"invalid_temporal_boundaries:{fold.fold_id}")

        metrics = fold.metrics
        required = (
            "brier",
            "brier_raw",
            "brier_climatology",
            "brier_skill_score",
            "log_loss",
            "expected_calibration_error",
        )
        values = {key: _finite_metric(metrics, key) for key in required}
        n_train = _sample_count(metrics, "n_train")
        n_calibration = _sample_count(metrics, "n_calibration")
        n_test = _sample_count(metrics, "n_test")
        class_counts = metrics.get("test_class_counts")
        if not isinstance(class_counts, dict):
            raise MetaWalkForwardAcceptanceError("test_class_counts must be an object")
        negative = class_counts.get("negative")
        positive = class_counts.get("positive")
        if (
            type(negative) is not int
            or type(positive) is not int
            or negative < 1
            or positive < 1
            or negative + positive != n_test
        ):
            failures.append(f"test_window_missing_both_classes:{fold.fold_id}")

        brier = values["brier"]
        raw_brier = values["brier_raw"]
        climatology = values["brier_climatology"]
        skill = values["brier_skill_score"]
        log_loss = values["log_loss"]
        ece = values["expected_calibration_error"]
        if not 0.0 <= brier <= 1.0 or not 0.0 <= raw_brier <= 1.0:
            failures.append(f"invalid_brier_range:{fold.fold_id}")
        if climatology <= 0.0:
            failures.append(f"invalid_climatology_baseline:{fold.fold_id}")
        else:
            recomputed_skill = 1.0 - brier / climatology
            if not math.isclose(skill, recomputed_skill, rel_tol=0.0, abs_tol=2e-5):
                failures.append(f"brier_skill_score_mismatch:{fold.fold_id}")
        if skill <= 0.0:
            failures.append(f"non_positive_brier_skill:{fold.fold_id}")
        if brier > raw_brier + 1e-9:
            failures.append(f"calibration_degraded_brier:{fold.fold_id}")
        if log_loss < 0.0 or not 0.0 <= ece <= 1.0:
            failures.append(f"invalid_calibration_or_log_loss_metric:{fold.fold_id}")

        briers.append(brier)
        skill_scores.append(skill)
        log_losses.append(log_loss)
        calibration_errors.append(ece)
        total_train += n_train
        total_calibration += n_calibration
        total_test += n_test

    validation_passed = not failures
    activation_blockers = (
        "economic_performance_after_costs_not_validated",
        "live_activation_requires_separate_explicit_approval",
    )
    aggregate: dict[str, float | int] = {
        "fold_count": len(folds),
        "mean_brier": round(sum(briers) / len(briers), 6) if briers else 0.0,
        "min_brier_skill_score": round(min(skill_scores), 6) if skill_scores else 0.0,
        "mean_brier_skill_score": round(sum(skill_scores) / len(skill_scores), 6) if skill_scores else 0.0,
        "mean_log_loss": round(sum(log_losses) / len(log_losses), 6) if log_losses else 0.0,
        "mean_expected_calibration_error": (
            round(sum(calibration_errors) / len(calibration_errors), 6) if calibration_errors else 0.0
        ),
        "n_train_total": total_train,
        "n_calibration_total": total_calibration,
        "n_test_total": total_test,
    }
    return MetaWalkForwardAcceptanceReport(
        instrument_id=evaluation.instrument_id,
        instrument=evaluation.instrument,
        timeframe=evaluation.timeframe,
        fold_count=len(folds),
        model_validation_passed=validation_passed,
        promotion_ready=False,
        activation_allowed=False,
        validation_failures=tuple(failures),
        activation_blockers=activation_blockers,
        aggregate_metrics=aggregate,
        status=(
            "model_validation_passed_economic_validation_pending"
            if validation_passed
            else "model_validation_failed"
        ),
    )
