from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import numpy as np
import pytest
from aat_data.canonical import Bar
from aat_ml import direction, regime
from aat_ml.direction import labelled_frame, predict_direction_fold, train_direction_fold_model
from aat_ml.fold_data import prepare_direction_fold_data
from aat_ml.oof import build_walk_forward_folds
from aat_ml.regime import _causal_hmm_filter


class FakeNativeBooster:
    def __init__(self, model_str: str = "fake-native-model") -> None:
        self.model_str = model_str

    def model_to_string(self) -> str:
        return self.model_str

    def predict(self, features: np.ndarray) -> np.ndarray:
        return np.full((len(features), 3), 1.0 / 3.0)


class FakeClassifier:
    captured_features: np.ndarray | None = None
    captured_labels: np.ndarray | None = None

    def __init__(self, **kwargs: object) -> None:
        self.classes_ = np.array([], dtype=int)
        self.booster_ = FakeNativeBooster()

    def fit(self, features: np.ndarray, labels: np.ndarray) -> FakeClassifier:
        type(self).captured_features = features.copy()
        type(self).captured_labels = labels.copy()
        self.classes_ = np.unique(labels)
        return self

    def predict_proba(self, features: np.ndarray) -> np.ndarray:
        return np.full((len(features), len(self.classes_)), 1.0 / len(self.classes_))


def _bars(count: int = 320) -> list[Bar]:
    start = datetime(2026, 1, 1, tzinfo=UTC)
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


def _large_fold(bars: list[Bar]):
    frame = labelled_frame(bars)
    timestamps = frame["ts"].to_list()
    label_end_at = [*timestamps[1:], timestamps[-1] + timedelta(hours=1)]
    plan = build_walk_forward_folds(
        timestamps,
        label_end_at,
        n_splits=2,
        min_train_size=100,
        initial_train_size=130,
        embargo_rows=2,
    )
    return plan.folds[0]


def test_direction_fold_trainer_fits_only_the_planned_training_rows(monkeypatch: pytest.MonkeyPatch) -> None:
    FakeClassifier.captured_features = None
    FakeClassifier.captured_labels = None
    monkeypatch.setattr(direction, "LGBMClassifier", FakeClassifier)
    monkeypatch.setattr(direction, "Booster", FakeNativeBooster)
    bars = _bars()
    fold = _large_fold(bars)
    prepared = prepare_direction_fold_data(bars, fold)

    trained = train_direction_fold_model(bars, fold, n_estimators=10)
    predictions = predict_direction_fold(trained.model_bytes, prepared)

    assert FakeClassifier.captured_features is not None
    assert FakeClassifier.captured_labels is not None
    np.testing.assert_array_equal(FakeClassifier.captured_features, prepared.train_features)
    np.testing.assert_array_equal(FakeClassifier.captured_labels, prepared.train_labels)
    assert len(predictions) == len(fold.prediction_indices)
    assert [timestamp for timestamp, _ in predictions] == list(prepared.prediction_timestamps)
    assert trained.fold_id == fold.fold_id
    assert trained.data_version == prepared.data_version
    assert trained.model_bytes.startswith(b"{")
    assert b"aat-direction-fold" in trained.model_bytes
    assert b"calibrators" not in trained.model_bytes


def test_native_direction_booster_maps_subset_classes_without_global_column_indexing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class TwoClassBooster:
        def __init__(self, model_str: str) -> None:
            assert model_str == "two-class-native-model"

        def predict(self, features: np.ndarray) -> np.ndarray:
            return np.tile(np.array([[0.7, 0.3]]), (len(features), 1))

    monkeypatch.setattr(direction, "Booster", TwoClassBooster)
    model = direction.NativeDirectionBooster("two-class-native-model", [0, 2])

    probabilities = direction._raw_full(model, np.zeros((2, len(direction.FEATURE_COLUMNS))))

    np.testing.assert_allclose(probabilities, np.array([[0.7, 0.0, 0.3], [0.7, 0.0, 0.3]]))


def test_causal_hmm_filter_is_invariant_to_unseen_future_observations() -> None:
    class FakeHMM:
        startprob_ = np.array([0.6, 0.4])
        transmat_ = np.array([[0.9, 0.1], [0.2, 0.8]])

        def _compute_log_likelihood(self, observations: np.ndarray) -> np.ndarray:
            value = observations[:, 0]
            return np.column_stack((-(value**2), -((value - 1.0) ** 2)))

    prefix = np.array([[0.1], [0.3]])
    first = _causal_hmm_filter(FakeHMM(), np.vstack((prefix, [[0.2]])))
    second = _causal_hmm_filter(FakeHMM(), np.vstack((prefix, [[100.0]])))

    np.testing.assert_allclose(first[:2], second[:2])
    np.testing.assert_allclose(first.sum(axis=1), np.ones(3))
    np.testing.assert_allclose(second.sum(axis=1), np.ones(3))


def test_regime_fold_artifact_uses_portable_parameters_not_pickle() -> None:
    class FakeScaler:
        mean_ = np.array([0.1, 0.2])
        scale_ = np.array([0.5, 0.7])

    class FakeHMM:
        startprob_ = np.full(5, 0.2)
        transmat_ = np.full((5, 5), 0.2)
        means_ = np.arange(10, dtype=float).reshape(5, 2) / 10.0
        covars_ = np.repeat(np.eye(2)[None, :, :], 5, axis=0)

    mapping = {index: regime.REGIME_ORDER[index] for index in range(5)}
    metadata = {
        "fold_id": "wf-" + "a" * 20,
        "data_version": "fixture-version",
        "training_data_start": "2026-01-01T00:00:00+00:00",
        "training_data_end": "2026-01-05T00:00:00+00:00",
        "training_label_end": "2026-01-05T01:00:00+00:00",
        "prediction_start": "2026-01-06T00:00:00+00:00",
        "prediction_end": "2026-01-07T00:00:00+00:00",
    }
    artifact = regime._serialize_regime_fold_artifact(
        scaler=FakeScaler(),
        hmm=FakeHMM(),
        state_to_regime=mapping,
        metadata=metadata,
    )
    loaded = regime._load_regime_fold_artifact(artifact)
    observations = np.array([[0.2, 0.3], [0.4, 0.5], [0.6, 0.7]])
    original_scaled = (observations - FakeScaler.mean_) / FakeScaler.scale_
    portable_scaled = loaded["scaler"].transform(observations)
    np.testing.assert_allclose(original_scaled, portable_scaled)
    expected = regime._causal_hmm_filter(
        regime._PortableGaussianHMM(
            FakeHMM.startprob_,
            FakeHMM.transmat_,
            FakeHMM.means_,
            np.ones((5, 2)),
        ),
        original_scaled,
    )
    actual = regime._causal_hmm_filter(loaded["hmm"], portable_scaled)
    np.testing.assert_allclose(expected, actual)
    assert artifact.startswith(b"{")
    assert b"aat-regime-fold" in artifact
    assert b"pickle" not in artifact
