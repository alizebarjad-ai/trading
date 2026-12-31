"""Deterministic, leakage-aware expanding-window OOF fold planning.

This module plans folds only. It does not fit models, create predictions, read
market data, or mint production OOF evidence. A later runner must bind each
fold to immutable model artifacts and a persisted source run before evidence
can be trusted by MetaLearner.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class WalkForwardFold:
    """One expanding-window train/predict partition."""

    fold_id: str
    train_indices: tuple[int, ...]
    prediction_indices: tuple[int, ...]
    training_data_start: datetime
    training_data_end: datetime
    training_label_end: datetime
    prediction_start: datetime
    prediction_end: datetime


@dataclass(frozen=True)
class WalkForwardFoldPlan:
    """Immutable plan plus the initial warm-up region not eligible for OOF."""

    folds: tuple[WalkForwardFold, ...]
    warmup_indices: tuple[int, ...]
    row_count: int
    embargo_rows: int


def build_walk_forward_folds(
    timestamps: list[datetime] | tuple[datetime, ...],
    label_end_at: list[datetime] | tuple[datetime, ...],
    *,
    n_splits: int = 5,
    min_train_size: int = 100,
    initial_train_size: int | None = None,
    embargo_rows: int = 0,
) -> WalkForwardFoldPlan:
    """Build expanding-window OOF folds with label-horizon purging.

    Every prediction window is strictly later than every training feature row.
    Training rows are additionally removed when their label horizon reaches or
    crosses the first prediction timestamp. embargo_rows removes a fixed number
    of observations immediately before each prediction window.

    The function is intentionally pure and deterministic. Its output is a
    partition plan, not proof that a model was trained or a prediction made.
    """
    if not isinstance(timestamps, (list, tuple)) or not isinstance(label_end_at, (list, tuple)):
        raise ValueError("timestamps and label_end_at must be lists or tuples")
    if len(timestamps) != len(label_end_at):
        raise ValueError("timestamps and label_end_at must have equal lengths")
    if type(n_splits) is not int or n_splits < 2:
        raise ValueError("n_splits must be an integer >= 2")
    if type(min_train_size) is not int or min_train_size < 2:
        raise ValueError("min_train_size must be an integer >= 2")
    if type(embargo_rows) is not int or embargo_rows < 0:
        raise ValueError("embargo_rows must be a non-negative integer")
    if initial_train_size is None:
        initial_train_size = min_train_size
    if type(initial_train_size) is not int or initial_train_size < min_train_size:
        raise ValueError("initial_train_size must be an integer >= min_train_size")

    count = len(timestamps)
    if count <= initial_train_size:
        raise ValueError("not enough observations after the minimum training window")

    previous: datetime | None = None
    for index, (timestamp, label_end) in enumerate(zip(timestamps, label_end_at, strict=True)):
        if not isinstance(timestamp, datetime) or timestamp.tzinfo is None or timestamp.utcoffset() is None:
            raise ValueError(f"timestamp at index {index} must be timezone-aware")
        if not isinstance(label_end, datetime) or label_end.tzinfo is None or label_end.utcoffset() is None:
            raise ValueError(f"label_end_at at index {index} must be timezone-aware")
        if label_end < timestamp:
            raise ValueError(f"label_end_at at index {index} precedes its decision timestamp")
        if previous is not None and timestamp <= previous:
            raise ValueError("timestamps must be strictly increasing")
        previous = timestamp

    available = count - initial_train_size
    if available < n_splits:
        raise ValueError("each requested fold requires at least one prediction observation")

    base_size, remainder = divmod(available, n_splits)
    folds: list[WalkForwardFold] = []
    cursor = initial_train_size
    for fold_number in range(n_splits):
        window_size = base_size + (1 if fold_number < remainder else 0)
        prediction_start_index = cursor
        prediction_end_index = prediction_start_index + window_size
        first_prediction_ts = timestamps[prediction_start_index]

        train_limit = max(0, prediction_start_index - embargo_rows)
        train_indices = tuple(
            index for index in range(train_limit) if label_end_at[index] < first_prediction_ts
        )
        if len(train_indices) < min_train_size:
            raise ValueError(
                f"fold {fold_number} has only {len(train_indices)} training rows "
                f"after label purge and embargo; need {min_train_size}"
            )

        prediction_indices = tuple(range(prediction_start_index, prediction_end_index))
        training_label_end = max(label_end_at[index] for index in train_indices)
        if training_label_end >= first_prediction_ts:
            raise ValueError(f"fold {fold_number} training labels overlap its prediction window")

        identity = (
            f"{fold_number}|{timestamps[train_indices[0]].isoformat()}|"
            f"{training_label_end.isoformat()}|{first_prediction_ts.isoformat()}|"
            f"{timestamps[prediction_indices[-1]].isoformat()}"
        )
        fold_id = "wf-" + hashlib.sha256(identity.encode("utf-8")).hexdigest()[:20]
        folds.append(
            WalkForwardFold(
                fold_id=fold_id,
                train_indices=train_indices,
                prediction_indices=prediction_indices,
                training_data_start=timestamps[train_indices[0]],
                training_data_end=timestamps[train_indices[-1]],
                training_label_end=training_label_end,
                prediction_start=first_prediction_ts,
                prediction_end=timestamps[prediction_indices[-1]],
            )
        )
        cursor = prediction_end_index

    return WalkForwardFoldPlan(
        folds=tuple(folds),
        warmup_indices=tuple(range(initial_train_size)),
        row_count=count,
        embargo_rows=embargo_rows,
    )
