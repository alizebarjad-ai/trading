"""Purged walk-forward split planning for MetaLearner train/calibration/test windows."""

from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass
from datetime import datetime

from aat_ml.oof import build_walk_forward_folds


@dataclass(frozen=True)
class MetaWalkForwardFold:
    """One chronological MetaLearner fold with three disjoint temporal partitions."""

    fold_id: str
    train_indices: tuple[int, ...]
    calibration_indices: tuple[int, ...]
    test_indices: tuple[int, ...]
    training_data_start: datetime
    training_data_end: datetime
    training_label_end: datetime
    calibration_start: datetime
    calibration_end: datetime
    calibration_label_end: datetime
    test_start: datetime
    test_end: datetime


@dataclass(frozen=True)
class MetaWalkForwardPlan:
    """Immutable MetaLearner plan; it contains no fitted models or predictions."""

    folds: tuple[MetaWalkForwardFold, ...]
    warmup_indices: tuple[int, ...]
    row_count: int
    embargo_rows: int
    calibration_fraction: float


def build_meta_walk_forward_folds(
    timestamps: list[datetime] | tuple[datetime, ...],
    label_end_at: list[datetime] | tuple[datetime, ...],
    *,
    n_splits: int = 5,
    min_train_size: int = 100,
    min_calibration_size: int = 30,
    min_test_size: int = 30,
    initial_train_size: int | None = None,
    calibration_fraction: float = 0.2,
    embargo_rows: int = 0,
) -> MetaWalkForwardPlan:
    """Build expanding-window train/calibration/test folds with purging at both boundaries.

    The existing OOF planner supplies each expanding historical region and untouched
    test window. The historical region is then split chronologically: its final
    calibration_fraction becomes the calibration window, while training rows whose
    label horizon reaches that window are purged. An additional embargo is applied
    immediately before calibration; the base planner applies the same embargo
    immediately before each test window.

    This is a pure planner. It does not fit, calibrate, evaluate or persist models.
    """
    if isinstance(calibration_fraction, bool) or not isinstance(calibration_fraction, int | float):
        raise ValueError("calibration_fraction must be numeric")
    fraction = float(calibration_fraction)
    if not math.isfinite(fraction) or not 0.0 < fraction < 0.5:
        raise ValueError("calibration_fraction must be between 0 and 0.5")
    for name, value, minimum in (
        ("min_train_size", min_train_size, 2),
        ("min_calibration_size", min_calibration_size, 2),
        ("min_test_size", min_test_size, 1),
    ):
        if type(value) is not int or value < minimum:
            raise ValueError(f"{name} must be an integer >= {minimum}")
    if type(embargo_rows) is not int or embargo_rows < 0:
        raise ValueError("embargo_rows must be a non-negative integer")

    required_history = min_train_size + min_calibration_size + embargo_rows
    if initial_train_size is None:
        initial_train_size = required_history
    if type(initial_train_size) is not int or initial_train_size < required_history:
        raise ValueError("initial_train_size must cover minimum training, calibration and embargo rows")

    base_plan = build_walk_forward_folds(
        timestamps,
        label_end_at,
        n_splits=n_splits,
        min_train_size=required_history,
        initial_train_size=initial_train_size,
        embargo_rows=embargo_rows,
    )

    folds: list[MetaWalkForwardFold] = []
    for base_fold in base_plan.folds:
        history = base_fold.train_indices
        calibration_count = max(min_calibration_size, math.ceil(len(history) * fraction))
        split_at = len(history) - calibration_count
        if split_at <= 0:
            raise ValueError(f"fold {base_fold.fold_id} has insufficient history for calibration")

        calibration_indices = history[split_at:]
        training_candidates = history[:split_at]
        if embargo_rows:
            training_candidates = training_candidates[:-embargo_rows]
        calibration_start = timestamps[calibration_indices[0]]
        train_indices = tuple(
            index for index in training_candidates if label_end_at[index] < calibration_start
        )
        if len(train_indices) < min_train_size:
            raise ValueError(
                f"fold {base_fold.fold_id} has only {len(train_indices)} training rows "
                f"after calibration-boundary purge and embargo; need {min_train_size}"
            )
        if len(calibration_indices) < min_calibration_size:
            raise ValueError(f"fold {base_fold.fold_id} has insufficient calibration rows")
        if len(base_fold.prediction_indices) < min_test_size:
            raise ValueError(f"fold {base_fold.fold_id} has insufficient test rows")

        training_label_end = max(label_end_at[index] for index in train_indices)
        calibration_label_end = max(label_end_at[index] for index in calibration_indices)
        calibration_end = timestamps[calibration_indices[-1]]
        test_start = base_fold.prediction_start
        test_end = base_fold.prediction_end
        if training_label_end >= calibration_start:
            raise ValueError(f"fold {base_fold.fold_id} training labels overlap calibration")
        if calibration_label_end >= test_start:
            raise ValueError(f"fold {base_fold.fold_id} calibration labels overlap test")
        if (
            train_indices[-1] >= calibration_indices[0]
            or calibration_indices[-1] >= base_fold.prediction_indices[0]
        ):
            raise ValueError(f"fold {base_fold.fold_id} temporal partitions are not strictly ordered")

        identity = (
            f"{base_fold.fold_id}|{timestamps[train_indices[0]].isoformat()}|"
            f"{calibration_start.isoformat()}|{test_start.isoformat()}"
        )
        fold_id = "meta-wf-" + hashlib.sha256(identity.encode("utf-8")).hexdigest()[:20]
        folds.append(
            MetaWalkForwardFold(
                fold_id=fold_id,
                train_indices=train_indices,
                calibration_indices=calibration_indices,
                test_indices=base_fold.prediction_indices,
                training_data_start=timestamps[train_indices[0]],
                training_data_end=timestamps[train_indices[-1]],
                training_label_end=training_label_end,
                calibration_start=calibration_start,
                calibration_end=calibration_end,
                calibration_label_end=calibration_label_end,
                test_start=test_start,
                test_end=test_end,
            )
        )

    return MetaWalkForwardPlan(
        folds=tuple(folds),
        warmup_indices=base_plan.warmup_indices,
        row_count=base_plan.row_count,
        embargo_rows=embargo_rows,
        calibration_fraction=fraction,
    )
