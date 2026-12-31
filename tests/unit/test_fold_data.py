from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from aat_data.canonical import Bar
from aat_ml.direction import labelled_frame
from aat_ml.fold_data import prepare_direction_fold_data, prepare_regime_fold_data
from aat_ml.oof import build_walk_forward_folds


def _bars(*, offset_days: int = 0, count: int = 100) -> list[Bar]:
    start = datetime(2026, 1, 1, tzinfo=UTC) + timedelta(days=offset_days)
    rows: list[Bar] = []
    price = 100.0
    for index in range(count):
        price *= 1.0 + (0.0015 if index % 3 else -0.001)
        close = Decimal(str(round(price, 6)))
        rows.append(
            Bar(
                ts=start + timedelta(hours=index),
                open=close,
                high=close * Decimal("1.002"),
                low=close * Decimal("0.998"),
                close=close,
                volume=Decimal("1000"),
            )
        )
    return rows


def _first_fold(bars: list[Bar]):
    frame = labelled_frame(bars)
    timestamps = frame["ts"].to_list()
    label_end_at = [*timestamps[1:], timestamps[-1] + timedelta(hours=1)]
    plan = build_walk_forward_folds(
        timestamps,
        label_end_at,
        n_splits=2,
        min_train_size=5,
        initial_train_size=10,
        embargo_rows=2,
    )
    return plan.folds[0]


def test_prepare_direction_fold_data_returns_only_planned_rows() -> None:
    bars = _bars()
    fold = _first_fold(bars)

    prepared = prepare_direction_fold_data(bars, fold)

    assert len(prepared.train_features) == len(fold.train_indices)
    assert len(prepared.train_labels) == len(fold.train_indices)
    assert len(prepared.prediction_features) == len(fold.prediction_indices)
    assert prepared.train_timestamps[-1] < prepared.prediction_timestamps[0]
    assert prepared.training_label_end < prepared.prediction_start
    assert prepared.training_data_start == fold.training_data_start
    assert prepared.training_data_end == fold.training_data_end


def test_prepare_direction_fold_data_rejects_plan_from_other_dataset() -> None:
    fold = _first_fold(_bars())

    with pytest.raises(ValueError, match="timestamps do not match"):
        prepare_direction_fold_data(_bars(offset_days=30), fold)


def test_prepare_direction_fold_data_rejects_forged_label_boundary() -> None:
    bars = _bars()
    fold = _first_fold(bars)
    forged = replace(fold, training_label_end=fold.prediction_start)

    with pytest.raises(ValueError, match="label boundary"):
        prepare_direction_fold_data(bars, forged)


def test_prepare_regime_fold_data_uses_identical_oof_timestamps() -> None:
    bars = _bars()
    fold = _first_fold(bars)

    prepared = prepare_regime_fold_data(bars, fold)

    assert len(prepared.train_features) == len(fold.train_indices)
    assert len(prepared.prediction_features) == len(fold.prediction_indices)
    assert len(prepared.filter_context_features) == 2
    assert prepared.train_timestamps == prepare_direction_fold_data(bars, fold).train_timestamps
    assert prepared.prediction_timestamps == prepare_direction_fold_data(bars, fold).prediction_timestamps
    assert prepared.training_label_end < prepared.prediction_start


def test_prepare_fold_data_rejects_internal_training_or_prediction_gaps() -> None:
    bars = _bars()
    fold = _first_fold(bars)

    with pytest.raises(ValueError, match="training indices must be contiguous"):
        prepare_direction_fold_data(
            bars,
            replace(fold, train_indices=(*fold.train_indices[:-2], fold.train_indices[-1])),
        )

    with pytest.raises(ValueError, match="prediction indices must be contiguous"):
        prepare_direction_fold_data(
            bars,
            replace(fold, prediction_indices=(*fold.prediction_indices[:-2], fold.prediction_indices[-1])),
        )
