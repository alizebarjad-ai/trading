"""Leakage-checked extraction of fold-scoped supervised model inputs.

This module prepares arrays only. It never fits a model or creates predictions.
Fold indices always refer to the cleaned, labelled direction frame returned by
:func:`labelled_frame`, not raw candle positions.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

import numpy as np
from aat_data.canonical import Bar, bars_data_version

from aat_ml.direction import LABELS, labelled_frame
from aat_ml.features import FEATURE_COLUMNS, REGIME_FEATURES
from aat_ml.oof import WalkForwardFold


@dataclass(frozen=True)
class DirectionFoldData:
    """Feature/label slices whose rows are proven to belong to one OOF fold."""

    fold_id: str
    data_version: str
    train_features: np.ndarray
    train_labels: np.ndarray
    prediction_features: np.ndarray
    train_timestamps: tuple[datetime, ...]
    prediction_timestamps: tuple[datetime, ...]
    training_data_start: datetime
    training_data_end: datetime
    training_label_end: datetime
    prediction_start: datetime
    prediction_end: datetime


@dataclass(frozen=True)
class RegimeFoldData:
    """Causal regime features aligned to the exact supervised OOF row universe."""

    fold_id: str
    data_version: str
    train_features: np.ndarray
    prediction_features: np.ndarray
    filter_context_features: np.ndarray
    train_timestamps: tuple[datetime, ...]
    prediction_timestamps: tuple[datetime, ...]
    training_data_start: datetime
    training_data_end: datetime
    training_label_end: datetime
    prediction_start: datetime
    prediction_end: datetime


def prepare_regime_fold_data(
    bars: list[Bar],
    fold: WalkForwardFold,
) -> RegimeFoldData:
    """Prepare HMM fold inputs on the same row indices used by direction OOF.

    Regime features need less warm-up than direction features. Reusing the
    labelled direction row universe deliberately keeps all base-model
    predictions aligned by timestamp for later MetaLearner assembly.
    """
    validated = prepare_direction_fold_data(bars, fold)
    frame = labelled_frame(bars)
    features = frame.select(REGIME_FEATURES).to_numpy().astype(float)
    train_features = features[list(fold.train_indices)].copy()
    prediction_features = features[list(fold.prediction_indices)].copy()
    context_start = max(fold.train_indices) + 1
    context_end = min(fold.prediction_indices)
    filter_context_features = features[context_start:context_end].copy()
    if (
        not np.isfinite(train_features).all()
        or not np.isfinite(prediction_features).all()
        or not np.isfinite(filter_context_features).all()
    ):
        raise ValueError("regime fold features contain non-finite values")
    return RegimeFoldData(
        fold_id=fold.fold_id,
        data_version=bars_data_version(bars),
        train_features=train_features,
        prediction_features=prediction_features,
        filter_context_features=filter_context_features,
        train_timestamps=validated.train_timestamps,
        prediction_timestamps=validated.prediction_timestamps,
        training_data_start=validated.training_data_start,
        training_data_end=validated.training_data_end,
        training_label_end=validated.training_label_end,
        prediction_start=validated.prediction_start,
        prediction_end=validated.prediction_end,
    )


def prepare_direction_fold_data(
    bars: list[Bar],
    fold: WalkForwardFold,
) -> DirectionFoldData:
    """Build fold arrays after verifying row identity and all temporal boundaries.

    The caller must build the WalkForwardFoldPlan from the exact timestamps and
    label-end timestamps derived from this same labelled frame. This check
    prevents applying a valid-looking plan to a different or reordered dataset.
    """
    if not isinstance(fold, WalkForwardFold):
        raise ValueError("fold must be a WalkForwardFold")
    frame = labelled_frame(bars)
    if frame.is_empty():
        raise ValueError("no labelled direction rows are available")

    timestamps = tuple(frame["ts"].to_list())
    if not fold.train_indices or not fold.prediction_indices:
        raise ValueError("fold train and prediction partitions cannot be empty")
    all_indices = (*fold.train_indices, *fold.prediction_indices)
    if any(type(index) is not int or index < 0 or index >= len(timestamps) for index in all_indices):
        raise ValueError("fold contains an index outside the labelled direction frame")
    if tuple(sorted(set(fold.train_indices))) != fold.train_indices:
        raise ValueError("fold training indices must be unique and strictly increasing")
    if tuple(sorted(set(fold.prediction_indices))) != fold.prediction_indices:
        raise ValueError("fold prediction indices must be unique and strictly increasing")
    if fold.train_indices != tuple(range(fold.train_indices[0], fold.train_indices[-1] + 1)):
        raise ValueError("expanding-window training indices must be contiguous")
    if fold.prediction_indices != tuple(
        range(fold.prediction_indices[0], fold.prediction_indices[-1] + 1)
    ):
        raise ValueError("OOF prediction indices must be contiguous")
    if fold.train_indices[0] != 0:
        raise ValueError("expanding-window training indices must start at the first labelled row")
    if set(fold.train_indices).intersection(fold.prediction_indices):
        raise ValueError("fold training and prediction indices overlap")
    if max(fold.train_indices) >= min(fold.prediction_indices):
        raise ValueError("fold training rows must precede all prediction rows")

    train_timestamps = tuple(timestamps[index] for index in fold.train_indices)
    prediction_timestamps = tuple(timestamps[index] for index in fold.prediction_indices)
    if (
        fold.training_data_start != train_timestamps[0]
        or fold.training_data_end != train_timestamps[-1]
        or fold.prediction_start != prediction_timestamps[0]
        or fold.prediction_end != prediction_timestamps[-1]
    ):
        raise ValueError("fold timestamps do not match the supplied labelled dataset")

    # Each labelled row's outcome is the next labelled candle's close. The final
    # row is excluded by labelled_frame because its forward return is unknown.
    label_end_by_index = {index: timestamps[index + 1] for index in range(len(timestamps) - 1)}
    if any(index not in label_end_by_index for index in fold.train_indices):
        raise ValueError("training fold contains a row without a completed label horizon")
    actual_label_end = max(label_end_by_index[index] for index in fold.train_indices)
    if fold.training_label_end != actual_label_end:
        raise ValueError("fold label boundary does not match the supplied labelled dataset")
    if actual_label_end >= fold.prediction_start:
        raise ValueError("training label horizon reaches into the prediction window")

    features = frame.select(FEATURE_COLUMNS).to_numpy().astype(float)
    labels = frame["label"].to_numpy().astype(int)
    train_features = features[list(fold.train_indices)].copy()
    train_labels = labels[list(fold.train_indices)].copy()
    prediction_features = features[list(fold.prediction_indices)].copy()
    if not np.isfinite(train_features).all() or not np.isfinite(prediction_features).all():
        raise ValueError("fold features contain non-finite values")
    if np.any(train_labels < 0) or np.any(train_labels >= len(LABELS)):
        raise ValueError("fold labels contain an unsupported class")

    return DirectionFoldData(
        fold_id=fold.fold_id,
        data_version=bars_data_version(bars),
        train_features=train_features,
        train_labels=train_labels,
        prediction_features=prediction_features,
        train_timestamps=train_timestamps,
        prediction_timestamps=prediction_timestamps,
        training_data_start=train_timestamps[0],
        training_data_end=train_timestamps[-1],
        training_label_end=actual_label_end,
        prediction_start=prediction_timestamps[0],
        prediction_end=prediction_timestamps[-1],
    )
