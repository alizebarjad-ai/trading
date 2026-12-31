"""Contract tests for leakage-aware walk-forward fold planning."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from aat_ml.oof import build_walk_forward_folds


def _timestamps(count: int) -> list[datetime]:
    start = datetime(2026, 1, 1, tzinfo=UTC)
    return [start + timedelta(hours=index) for index in range(count)]


def test_walk_forward_folds_are_expanding_ordered_and_cover_oof_region() -> None:
    timestamps = _timestamps(120)
    labels_end = [timestamp + timedelta(minutes=30) for timestamp in timestamps]

    plan = build_walk_forward_folds(
        timestamps,
        labels_end,
        n_splits=4,
        min_train_size=40,
    )

    assert plan.warmup_indices == tuple(range(40))
    assert len(plan.folds) == 4
    predicted = [index for fold in plan.folds for index in fold.prediction_indices]
    assert predicted == list(range(40, 120))
    assert [len(fold.train_indices) for fold in plan.folds] == sorted(
        len(fold.train_indices) for fold in plan.folds
    )
    for fold in plan.folds:
        assert max(fold.train_indices) < min(fold.prediction_indices)
        assert fold.training_label_end < fold.prediction_start
        assert fold.training_data_start <= fold.training_data_end
        assert fold.prediction_start <= fold.prediction_end


def test_walk_forward_purges_labels_that_reach_prediction_boundary() -> None:
    timestamps = _timestamps(30)
    labels_end = list(timestamps)
    labels_end[10] = timestamps[12]

    plan = build_walk_forward_folds(
        timestamps,
        labels_end,
        n_splits=2,
        min_train_size=10,
        initial_train_size=12,
    )

    first = plan.folds[0]
    assert 10 not in first.train_indices
    assert first.training_label_end < first.prediction_start


def test_walk_forward_embargo_removes_rows_before_each_prediction_window() -> None:
    timestamps = _timestamps(40)
    labels_end = [timestamp for timestamp in timestamps]

    plan = build_walk_forward_folds(
        timestamps,
        labels_end,
        n_splits=2,
        min_train_size=10,
        initial_train_size=12,
        embargo_rows=2,
    )

    assert max(plan.folds[0].train_indices) <= 9
    assert max(plan.folds[1].train_indices) <= 23


@pytest.mark.parametrize(
    ("timestamps", "labels_end", "kwargs", "message"),
    [
        ([], [], {}, "not enough observations"),
        (_timestamps(10), _timestamps(9), {}, "equal lengths"),
        (_timestamps(20), _timestamps(20), {"n_splits": 1}, "n_splits"),
        (_timestamps(20), _timestamps(20), {"min_train_size": 0}, "min_train_size"),
        (_timestamps(20), _timestamps(20), {"embargo_rows": -1}, "embargo_rows"),
    ],
)
def test_walk_forward_rejects_invalid_configuration(
    timestamps: list[datetime],
    labels_end: list[datetime],
    kwargs: dict[str, int],
    message: str,
) -> None:
    with pytest.raises(ValueError, match=message):
        build_walk_forward_folds(timestamps, labels_end, **kwargs)


def test_walk_forward_rejects_naive_or_unordered_timestamps() -> None:
    timestamps = _timestamps(20)
    labels_end = list(timestamps)
    timestamps[3] = timestamps[2]
    with pytest.raises(ValueError, match="strictly increasing"):
        build_walk_forward_folds(timestamps, labels_end, n_splits=2, min_train_size=5)

    timestamps = _timestamps(20)
    timestamps[0] = timestamps[0].replace(tzinfo=None)
    with pytest.raises(ValueError, match="timezone-aware"):
        build_walk_forward_folds(timestamps, labels_end, n_splits=2, min_train_size=5)


def test_walk_forward_rejects_insufficient_rows_after_purge() -> None:
    timestamps = _timestamps(30)
    labels_end = [timestamps[-1] for _ in timestamps]
    with pytest.raises(ValueError, match="after label purge"):
        build_walk_forward_folds(timestamps, labels_end, n_splits=2, min_train_size=10)
