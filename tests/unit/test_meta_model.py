"""Chronological and leakage-safe tests for the meta learner."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from aat_ml.meta_model import MetaFeatureRow, MetaLearner, MetaLearnerConfig


def _rows(n: int = 250) -> tuple[list[MetaFeatureRow], list[int]]:
    start = datetime(2026, 1, 1, tzinfo=UTC)
    rows: list[MetaFeatureRow] = []
    labels: list[int] = []
    for i in range(n):
        ts = start + timedelta(hours=i * 2)
        label = i % 2
        signal = 0.8 if label else 0.2
        rows.append(
            MetaFeatureRow(
                base_predictions={"technical": signal, "regime": 0.6, "direction": signal},
                base_confidences={"technical": 0.8, "regime": 0.7, "direction": 0.75},
                timestamp=ts,
                label_end_at=ts + timedelta(hours=1),
                volatility=0.01,
                liquidity=0.5,
                spread=0.0001,
                transaction_cost=0.0002,
                regime="bull",
            )
        )
        labels.append(label)
    return rows, labels


def test_meta_learner_uses_chronological_calibration_and_untouched_test() -> None:
    rows, labels = _rows()
    learner = MetaLearner(MetaLearnerConfig(min_samples=200, min_calibration_samples=30, min_test_samples=30))
    metrics = learner.train(rows, labels, [True] * len(rows))
    assert learner.is_trained
    assert metrics["n_train"] + metrics["n_calibration"] + metrics["n_test"] == len(rows)
    assert metrics["n_calibration"] >= 30
    assert metrics["n_test"] >= 30
    assert metrics["oof_rows"] == len(rows)
    assert "brier_skill_score" in metrics
    assert "log_loss" in metrics
    assert "expected_calibration_error" in metrics
    output = learner.predict(rows[-1])
    assert 0.0 <= output.probability_success <= 1.0
    assert output.as_of == rows[-1].timestamp.isoformat()


def test_meta_learner_rejects_missing_oof_flags() -> None:
    rows, labels = _rows()
    learner = MetaLearner()
    with pytest.raises(ValueError, match="oof_flags are required"):
        learner.train(rows, labels)


def test_meta_learner_rejects_in_sample_base_predictions() -> None:
    rows, labels = _rows()
    learner = MetaLearner()
    flags = [True] * len(rows)
    flags[10] = False
    with pytest.raises(ValueError, match="out-of-fold"):
        learner.train(rows, labels, flags)


def test_meta_learner_rejects_unordered_or_naive_timestamps() -> None:
    rows, labels = _rows()
    rows[20] = MetaFeatureRow(
        base_predictions={"technical": 0.5, "direction": 0.5},
        timestamp=rows[19].timestamp,
        label_end_at=rows[19].timestamp + timedelta(hours=1),
    )
    with pytest.raises(ValueError, match="strictly ordered"):
        MetaLearner().train(rows, labels, [True] * len(rows))


def test_meta_learner_rejects_overlapping_forward_labels_at_split_boundary() -> None:
    rows, labels = _rows()
    boundary = int(len(rows) * 0.6)
    row = rows[boundary - 1]
    rows[boundary - 1] = MetaFeatureRow(
        base_predictions=row.base_predictions,
        base_confidences=row.base_confidences,
        timestamp=row.timestamp,
        label_end_at=rows[boundary].timestamp + timedelta(minutes=1),
        volatility=row.volatility,
    )
    with pytest.raises(ValueError, match="overlap the calibration"):
        MetaLearner().train(rows, labels, [True] * len(rows))


def test_meta_learner_checks_all_training_label_horizons_at_split_boundary() -> None:
    rows, labels = _rows()
    boundary = int(len(rows) * 0.6)
    row = rows[boundary - 2]
    rows[boundary - 2] = MetaFeatureRow(
        base_predictions=row.base_predictions,
        base_confidences=row.base_confidences,
        timestamp=row.timestamp,
        label_end_at=rows[boundary].timestamp + timedelta(minutes=1),
        volatility=row.volatility,
    )
    with pytest.raises(ValueError, match="overlap the calibration"):
        MetaLearner().train(rows, labels, [True] * len(rows))


def test_meta_learner_rejects_non_finite_features_and_non_binary_labels() -> None:
    rows, labels = _rows()
    bad = list(rows)
    row = bad[0]
    bad[0] = MetaFeatureRow(
        base_predictions={"technical": float("nan"), "regime": 0.6, "direction": 0.5},
        base_confidences={"technical": 0.8, "regime": 0.7, "direction": 0.75},
        timestamp=row.timestamp,
        label_end_at=row.label_end_at,
        liquidity=0.5,
        spread=0.0001,
        transaction_cost=0.0002,
        regime="bull",
    )
    with pytest.raises(ValueError, match="finite"):
        MetaLearner().train(bad, labels, [True] * len(bad))
    with pytest.raises(ValueError, match="binary"):
        MetaLearner().train(rows, [2, *labels[1:]], [True] * len(rows))


def test_meta_learner_artifact_round_trip_preserves_predictions() -> None:
    rows, labels = _rows()
    learner = MetaLearner(MetaLearnerConfig(min_samples=200, min_calibration_samples=30, min_test_samples=30))
    learner.train(rows, labels, [True] * len(rows))
    expected = learner.predict(rows[-1])

    restored = MetaLearner.from_bytes(learner.to_bytes())
    actual = restored.predict(rows[-1])

    assert restored.is_trained
    assert restored.model_ref == learner.model_ref
    assert actual.probability_success == pytest.approx(expected.probability_success, abs=1e-9)
    assert actual.expected_value == pytest.approx(expected.expected_value, abs=1e-9)
    assert actual.opportunity_score == pytest.approx(expected.opportunity_score, abs=1e-9)


def test_meta_learner_artifact_rejects_invalid_or_unsupported_payloads() -> None:
    with pytest.raises(RuntimeError, match="untrained"):
        MetaLearner().to_bytes()
    with pytest.raises(ValueError, match="invalid meta learner artifact JSON"):
        MetaLearner.from_bytes(b"not-json")
    with pytest.raises(ValueError, match="unsupported meta learner artifact version"):
        MetaLearner.from_bytes(b'{"format":"aat-meta-learner","version":2}')


def test_meta_learner_rejects_missing_liquidity_and_cost_features() -> None:
    rows, _ = _rows(1)
    row = rows[0]
    missing_liquidity = MetaFeatureRow(
        base_predictions=row.base_predictions,
        base_confidences=row.base_confidences,
        liquidity=None,
        spread=row.spread,
        transaction_cost=row.transaction_cost,
        regime=row.regime,
    )
    with pytest.raises(ValueError, match="missing required meta features: liquidity"):
        missing_liquidity.to_vector(MetaLearnerConfig().feature_names)

    missing_cost = MetaFeatureRow(
        base_predictions=row.base_predictions,
        base_confidences=row.base_confidences,
        liquidity=row.liquidity,
        spread=None,
        transaction_cost=row.transaction_cost,
        regime=row.regime,
    )
    with pytest.raises(ValueError, match="missing required meta features: spread"):
        missing_cost.to_vector(MetaLearnerConfig().feature_names)
