"""Execute the code path for purged MetaLearner walk-forward evaluation.

The runner is an explicit API only. Importing it does not train models, read data,
persist candidates, activate models, evaluate strategies, or submit orders.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import datetime
from itertools import pairwise
from typing import Any

from aat_ml.meta_model import MetaFeatureRow, MetaLearner, MetaLearnerConfig, OOFRowEvidence
from aat_ml.meta_training_dataset import TrustedMetaTrainingDataset
from aat_ml.meta_walk_forward import MetaWalkForwardFold, MetaWalkForwardPlan


class MetaWalkForwardEvaluationError(ValueError):
    """Raised when a trusted dataset cannot be bound to its exact fold plan."""


@dataclass(frozen=True)
class MetaWalkForwardFoldResult:
    fold_id: str
    model_ref: str
    artifact_sha256: str
    metrics: dict[str, Any]
    training_data_start: datetime
    training_data_end: datetime
    training_label_end: datetime
    calibration_start: datetime
    calibration_end: datetime
    calibration_label_end: datetime
    test_start: datetime
    test_end: datetime


@dataclass(frozen=True)
class MetaWalkForwardEvaluation:
    instrument_id: str
    instrument: str
    timeframe: str
    policy_name: str
    policy_version: int
    policy_sha256: str
    folds: tuple[MetaWalkForwardFoldResult, ...]

    @property
    def fold_count(self) -> int:
        return len(self.folds)


def _validate_partition(
    fold: MetaWalkForwardFold,
    rows: list[MetaFeatureRow],
    labels: list[int],
    oof_flags: list[bool],
    evidence: list[OOFRowEvidence],
) -> tuple[list[MetaFeatureRow], list[int], list[bool], list[OOFRowEvidence], tuple[int, int, int]]:
    partitions = (fold.train_indices, fold.calibration_indices, fold.test_indices)
    for name, indices in zip(("train", "calibration", "test"), partitions, strict=True):
        if not indices or tuple(sorted(set(indices))) != indices:
            raise MetaWalkForwardEvaluationError(
                f"fold {fold.fold_id} {name} indices must be non-empty, unique and ordered"
            )
        if any(type(index) is not int or index < 0 or index >= len(rows) for index in indices):
            raise MetaWalkForwardEvaluationError(
                f"fold {fold.fold_id} {name} index is outside the trusted dataset"
            )
    if (
        set(partitions[0]) & set(partitions[1])
        or set(partitions[0]) & set(partitions[2])
        or set(partitions[1]) & set(partitions[2])
    ):
        raise MetaWalkForwardEvaluationError(f"fold {fold.fold_id} partitions overlap")

    train_rows = [rows[index] for index in fold.train_indices]
    calibration_rows = [rows[index] for index in fold.calibration_indices]
    test_rows = [rows[index] for index in fold.test_indices]
    train_labels = [labels[index] for index in fold.train_indices]
    calibration_labels = [labels[index] for index in fold.calibration_indices]
    test_labels = [labels[index] for index in fold.test_indices]
    train_flags = [oof_flags[index] for index in fold.train_indices]
    calibration_flags = [oof_flags[index] for index in fold.calibration_indices]
    test_flags = [oof_flags[index] for index in fold.test_indices]
    train_evidence = [evidence[index] for index in fold.train_indices]
    calibration_evidence = [evidence[index] for index in fold.calibration_indices]
    test_evidence = [evidence[index] for index in fold.test_indices]

    selected_rows = [*train_rows, *calibration_rows, *test_rows]
    selected_labels = [*train_labels, *calibration_labels, *test_labels]
    selected_flags = [*train_flags, *calibration_flags, *test_flags]
    selected_evidence = [*train_evidence, *calibration_evidence, *test_evidence]
    timestamps = [row.timestamp for row in selected_rows]
    if any(value is None for value in timestamps):
        raise MetaWalkForwardEvaluationError(f"fold {fold.fold_id} contains a row without a timestamp")
    ordered_timestamps = [value for value in timestamps if value is not None]
    if any(current <= previous for previous, current in pairwise(ordered_timestamps)):
        raise MetaWalkForwardEvaluationError(f"fold {fold.fold_id} rows are not strictly chronological")
    if not all(selected_flags):
        raise MetaWalkForwardEvaluationError(f"fold {fold.fold_id} contains non-OOF rows")
    if (
        ordered_timestamps[0] != fold.training_data_start
        or ordered_timestamps[len(train_rows) - 1] != fold.training_data_end
    ):
        raise MetaWalkForwardEvaluationError(f"fold {fold.fold_id} training timestamps do not match its plan")
    if ordered_timestamps[len(train_rows)] != fold.calibration_start:
        raise MetaWalkForwardEvaluationError(f"fold {fold.fold_id} calibration start does not match its plan")
    calibration_end_index = len(train_rows) + len(calibration_rows) - 1
    if ordered_timestamps[calibration_end_index] != fold.calibration_end:
        raise MetaWalkForwardEvaluationError(f"fold {fold.fold_id} calibration end does not match its plan")
    if (
        ordered_timestamps[calibration_end_index + 1] != fold.test_start
        or ordered_timestamps[-1] != fold.test_end
    ):
        raise MetaWalkForwardEvaluationError(f"fold {fold.fold_id} test timestamps do not match its plan")

    train_label_end = max(row.label_end_at for row in train_rows if row.label_end_at is not None)
    calibration_label_end = max(row.label_end_at for row in calibration_rows if row.label_end_at is not None)
    if train_label_end != fold.training_label_end or calibration_label_end != fold.calibration_label_end:
        raise MetaWalkForwardEvaluationError(f"fold {fold.fold_id} label horizons do not match its plan")
    if train_label_end >= fold.calibration_start or calibration_label_end >= fold.test_start:
        raise MetaWalkForwardEvaluationError(f"fold {fold.fold_id} label horizons overlap a later partition")

    return (
        selected_rows,
        selected_labels,
        selected_flags,
        selected_evidence,
        (len(train_rows), len(calibration_rows), len(test_rows)),
    )


def evaluate_meta_walk_forward(
    dataset: TrustedMetaTrainingDataset,
    plan: MetaWalkForwardPlan,
    *,
    config: MetaLearnerConfig | None = None,
) -> MetaWalkForwardEvaluation:
    """Train and evaluate one isolated candidate per purged walk-forward fold.

    Each fold's training, calibration and test row counts are passed explicitly
    to MetaLearner. No fold can silently fall back to a newly calculated
    percentage split. The returned artifacts are represented by SHA-256 only;
    this function does not persist or activate any candidate.
    """
    if not isinstance(dataset, TrustedMetaTrainingDataset):
        raise MetaWalkForwardEvaluationError("dataset must be a TrustedMetaTrainingDataset")
    if not isinstance(plan, MetaWalkForwardPlan) or not plan.folds:
        raise MetaWalkForwardEvaluationError("a non-empty MetaWalkForwardPlan is required")
    if plan.row_count != len(dataset.rows):
        raise MetaWalkForwardEvaluationError("walk-forward plan row_count does not match the trusted dataset")
    if not (
        len(dataset.rows)
        == len(dataset.labels)
        == len(dataset.oof_flags)
        == len(dataset.oof_evidence)
        == len(dataset.row_ids)
        == len(dataset.label_ids)
    ):
        raise MetaWalkForwardEvaluationError("trusted dataset arrays are not aligned")

    results: list[MetaWalkForwardFoldResult] = []
    learner_config = config or MetaLearnerConfig()
    for fold in plan.folds:
        rows, labels, flags, evidence, split_sizes = _validate_partition(
            fold,
            dataset.rows,
            dataset.labels,
            dataset.oof_flags,
            dataset.oof_evidence,
        )
        learner = MetaLearner(learner_config)
        metrics = learner.train(
            rows,
            labels,
            flags,
            oof_evidence=evidence,
            split_sizes=split_sizes,
        )
        artifact = learner.to_bytes()
        results.append(
            MetaWalkForwardFoldResult(
                fold_id=fold.fold_id,
                model_ref=learner.model_ref,
                artifact_sha256=hashlib.sha256(artifact).hexdigest(),
                metrics=metrics,
                training_data_start=fold.training_data_start,
                training_data_end=fold.training_data_end,
                training_label_end=fold.training_label_end,
                calibration_start=fold.calibration_start,
                calibration_end=fold.calibration_end,
                calibration_label_end=fold.calibration_label_end,
                test_start=fold.test_start,
                test_end=fold.test_end,
            )
        )

    return MetaWalkForwardEvaluation(
        instrument_id=dataset.instrument_id,
        instrument=dataset.instrument,
        timeframe=dataset.timeframe,
        policy_name=dataset.policy_name,
        policy_version=dataset.policy_version,
        policy_sha256=dataset.policy_sha256,
        folds=tuple(results),
    )
