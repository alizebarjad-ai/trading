"""Unit tests for the ML models: Gaussian HMM regime and calibrated LightGBM direction."""

from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from aat_ml.direction import LABELS, predict_direction, train_direction_model
from aat_ml.regime import REGIME_ORDER, predict_regime, train_regime_hmm

END = datetime(2026, 11, 1, 0, 0, tzinfo=UTC)


def _bars_from_returns(returns: list[float], start_price: float = 100.0) -> list[Decimal]:
    prices = [start_price]
    for r in returns:
        prices.append(prices[-1] * (1.0 + r))
    return [Decimal(str(round(p, 6))) for p in prices]


def _to_bars(closes: list[Decimal]) -> list[object]:
    from aat_data.canonical import Bar

    start = END - timedelta(hours=len(closes))
    out = []
    for i, c in enumerate(closes):
        prev = closes[i - 1] if i else c
        out.append(
            Bar(
                ts=start + timedelta(hours=i + 1),
                open=prev,
                high=max(prev, c) + Decimal("0.1"),
                low=min(prev, c) - Decimal("0.1"),
                close=c,
                volume=Decimal("1000"),
            )
        )
    return out


def mean_reverting_bars(n: int = 700) -> list[object]:
    """Deterministic series whose next return is driven by the previous return (predictable)."""
    returns: list[float] = [0.001]
    for i in range(n):
        noise = 0.002 * math.sin(i * 1.7) + 0.001 * math.cos(i * 0.9)
        returns.append(-0.6 * returns[-1] + noise)
    closes = _bars_from_returns(returns[:-1])
    return _to_bars(closes)


def uptrend_bars(n: int = 400) -> list[object]:
    closes = [Decimal(str(round(100.0 * (1.002**i), 6))) for i in range(n)]
    return _to_bars(closes)


def volatile_bars(n: int = 400) -> list[object]:
    returns = [0.02 * math.sin(i * 2.3) + 0.01 * math.cos(i * 0.7) for i in range(n)]
    closes = _bars_from_returns(returns)
    return _to_bars(closes)


def test_regime_hmm_trains_and_predicts_valid_probabilities() -> None:
    bars = volatile_bars()
    trained = train_regime_hmm(bars)
    assert trained.model_ref.startswith("hmm:gaussian:5:v1:")
    assert trained.n_obs >= 300
    assert trained.training_data_start == bars[20].ts
    assert trained.training_data_end == bars[-1].ts
    assert trained.params["training_data_start"] == trained.training_data_start.isoformat()
    assert trained.params["training_data_end"] == trained.training_data_end.isoformat()
    assert set(trained.params["state_to_regime"].values()) == set(REGIME_ORDER)
    regime, probs = predict_regime(trained.model_bytes, bars)
    assert regime in REGIME_ORDER
    assert set(probs) == set(REGIME_ORDER)
    assert abs(sum(probs.values()) - 1.0) < 1e-6
    assert all(0.0 <= p <= 1.0 for p in probs.values())
    assert regime == max(probs, key=lambda k: probs[k])


def test_regime_hmm_labels_uptrend_as_bull_or_low_volatility() -> None:
    bars = uptrend_bars()
    trained = train_regime_hmm(bars)
    regime, probs = predict_regime(trained.model_bytes, bars)
    # A steady low-noise uptrend must not be classified as bear or high volatility.
    assert regime in {"bull", "low_volatility", "sideways"}
    assert probs["bull"] + probs["low_volatility"] + probs["sideways"] > 0.99


def test_regime_hmm_rejects_short_history() -> None:
    with pytest.raises(ValueError, match="observations"):
        train_regime_hmm(uptrend_bars(80))


def test_predict_regime_rejects_short_history() -> None:
    trained = train_regime_hmm(volatile_bars())
    with pytest.raises(ValueError):
        predict_regime(trained.model_bytes, uptrend_bars(30))


def test_direction_lgbm_brier_report_and_calibration() -> None:
    bars = mean_reverting_bars()
    trained = train_direction_model(bars)
    assert trained.model_ref.startswith("lgbm:multiclass:isotonic:v1:")
    # Purged rows (label horizon) are excluded from train/calibration splits.
    assert (
        trained.report["splits"]["train"]
        + trained.report["splits"]["calibration"]
        + trained.report["splits"]["test"]
        <= trained.params["n_obs"]
    )
    assert trained.training_data_start < trained.training_data_end < trained.training_label_end
    assert trained.params["training_data_end"] == trained.training_data_end.isoformat()
    assert trained.params["training_label_end"] == trained.training_label_end.isoformat()

    m = trained.metrics
    for key in (
        "brier_raw",
        "brier_calibrated",
        "brier_climatology",
        "brier_skill_score",
        "brier_per_class_raw",
        "brier_per_class_calibrated",
        "accuracy_raw",
        "accuracy_calibrated",
        "log_loss_raw",
        "log_loss_calibrated",
        "calibration_bins",
        "class_counts",
    ):
        assert key in m, key
    assert 0.0 <= m["brier_calibrated"] <= 2.0
    assert set(m["brier_per_class_calibrated"]) == set(LABELS)
    assert sum(b["count"] for b in m["calibration_bins"]) == trained.n_test
    for split in ("train", "calibration", "test"):
        assert sum(m["class_counts"][split].values()) == trained.report["splits"][split]
    # Isotonic calibration must not make the Brier score worse than the raw model on the test split.
    assert m["brier_calibrated"] <= m["brier_raw"] + 1e-3
    # The predictable mean-reverting series must beat the climatology baseline.
    assert m["brier_calibrated"] < m["brier_climatology"]
    assert m["brier_skill_score"] > 0.0
    assert m["accuracy_calibrated"] > 1.0 / 3.0


def test_direction_prediction_returns_calibrated_probabilities_summing_to_one() -> None:
    bars = mean_reverting_bars()
    trained = train_direction_model(bars)
    direction, probs = predict_direction(trained.model_bytes, bars)
    assert direction in LABELS
    assert set(probs) == {"up", "down", "flat"}
    assert abs(sum(probs.values()) - 1.0) < 1e-6
    assert direction == max(probs, key=lambda k: probs[k])


def test_direction_model_rejects_short_history() -> None:
    with pytest.raises(ValueError, match="labelled rows"):
        train_direction_model(uptrend_bars(70))


def test_direction_model_handles_a_missing_class_in_training_split() -> None:
    # Pure uptrend: labels are all one class; training must still work and be usable.
    bars = uptrend_bars()
    trained = train_direction_model(bars)
    assert trained.params["present_classes"]
    direction, probs = predict_direction(trained.model_bytes, bars)
    assert direction == "up"
    assert abs(sum(probs.values()) - 1.0) < 1e-6
