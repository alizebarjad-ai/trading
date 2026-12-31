"""Contract tests for purged MetaLearner walk-forward planning."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from aat_ml.meta_walk_forward import build_meta_walk_forward_folds


def _timestamps(count: int) -> list[datetime]:
    start = datetime(2026, 1, 1, tzinfo=UTC)
    return [start + timedelta(hours=index) for index in range(count)]


def test_meta_walk_forward_partitions_are_strictly_ordered_and_cover_test_region() -> None:
    timestamps = _timestamps(200)
    label_end_at = [timestamp + timedelta(minutes=30) for timestamp in timestamps]

    plan = build_meta_walk_forward_folds(
        timestamps,
        label_end_at,
        n_splits=3,
        min_train_size=30,
        min_calibration_size=20,
        min_test_size=10,
        initial_train_size=100,
        calibration_fraction=0.2,
        embargo_rows=2,
    )

    assert plan.warmup_indices == tuple(range(100))
    assert len(plan.folds) == 3
    assert [index for fold in plan.folds for index in fold.test_indices] == list(range(100, 200))
    for fold in plan.folds:
        assert len(fold.train_indices) >= 30
        assert len(fold.calibration_indices) >= 20
        assert len(fold.test_indices) >= 10
        assert fold.training_label_end < fold.calibration_start
        assert fold.calibration_label_end < fold.test_start
        assert fold.training_data_start <= fold.training_data_end
        assert fold.calibration_start <= fold.calibration_end
        assert fold.test_start <= fold.test_end
        assert max(fold.train_indices) < min(fold.calibration_indices)
        assert max(fold.calibration_indices) < min(fold.test_indices)


def test_meta_walk_forward_purges_training_labels_that_touch_calibration_boundary() -> None:
    timestamps = _timestamps(120)
    label_end_at = [timestamp + timedelta(hours=1) for timestamp in timestamps]

    plan = build_meta_walk_forward_folds(
        timestamps,
        label_end_at,
        n_splits=2,
        min_train_size=20,
        min_calibration_size=15,
        min_test_size=10,
        initial_train_size=70,
    )

    for fold in plan.folds:
        assert all(label_end_at[index] < fold.calibration_start for index in fold.train_indices)
        assert all(label_end_at[index] < fold.test_start for index in fold.calibration_indices)


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"calibration_fraction": 0.0}, "calibration_fraction"),
        ({"calibration_fraction": 0.5}, "calibration_fraction"),
        ({"min_train_size": 1}, "min_train_size"),
        ({"min_calibration_size": 1}, "min_calibration_size"),
        ({"min_test_size": 0}, "min_test_size"),
        ({"embargo_rows": -1}, "embargo_rows"),
        ({"initial_train_size": 20}, "initial_train_size"),
    ],
)
def test_meta_walk_forward_rejects_invalid_configuration(
    kwargs: dict[str, int | float],
    message: str,
) -> None:
    timestamps = _timestamps(100)
    label_end_at = [timestamp + timedelta(minutes=30) for timestamp in timestamps]
    options: dict[str, int | float] = {
        "n_splits": 2,
        "min_train_size": 20,
        "min_calibration_size": 15,
        "min_test_size": 10,
    }
    options.update(kwargs)
    with pytest.raises(ValueError, match=message):
        build_meta_walk_forward_folds(timestamps, label_end_at, **options)


def test_meta_walk_forward_rejects_history_that_cannot_support_all_three_partitions() -> None:
    timestamps = _timestamps(30)
    label_end_at = [timestamp + timedelta(minutes=30) for timestamp in timestamps]
    with pytest.raises(ValueError, match="not enough observations"):
        build_meta_walk_forward_folds(
            timestamps,
            label_end_at,
            n_splits=3,
            min_train_size=20,
            min_calibration_size=15,
            min_test_size=10,
            initial_train_size=35,
        )
