"""Meta-learning engine for combining base model predictions."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import numpy as np


@dataclass(frozen=True)
class MetaFeatureRow:
    base_predictions: dict[str, float] = field(default_factory=dict)
    base_confidences: dict[str, float] = field(default_factory=dict)
    regime: str = "unknown"
    instrument: str = ""
    asset_class: str = ""
    timeframe: str = ""
    volatility: float = 0.0
    session: str = ""
    liquidity: float = 0.0
    cross_market_signals: dict[str, float] = field(default_factory=dict)
    event_context: dict[str, Any] = field(default_factory=dict)
    spread: float = 0.0
    transaction_cost: float = 0.0
    prediction_uncertainty: float = 0.0

    def to_vector(self, feature_names: list[str]) -> list[float]:
        lookup: dict[str, float] = {}
        for name, val in self.base_predictions.items():
            lookup["base_pred_" + name] = val
        for name, val in self.base_confidences.items():
            lookup["base_conf_" + name] = val
        lookup["volatility"] = self.volatility
        lookup["liquidity"] = self.liquidity
        lookup["spread"] = self.spread
        lookup["transaction_cost"] = self.transaction_cost
        lookup["prediction_uncertainty"] = self.prediction_uncertainty
        for name, val in self.cross_market_signals.items():
            lookup["cross_" + name] = val
        for r in ("bull", "bear", "sideways", "high_volatility", "low_volatility"):
            lookup["regime_" + r] = 1.0 if self.regime == r else 0.0
        return [lookup.get(name, 0.0) for name in feature_names]


@dataclass(frozen=True)
class MetaOutput:
    probability_success: float
    expected_value: float
    expected_return: float
    risk_estimate: float
    confidence: float
    uncertainty: float
    expected_holding_time: float
    opportunity_score: float
    model_ref: str
    as_of: str


@dataclass
class MetaLearnerConfig:
    min_samples: int = 200
    require_oof: bool = True
    feature_names: list[str] = field(
        default_factory=lambda: [
            "base_pred_technical",
            "base_pred_regime",
            "base_pred_direction",
            "base_conf_technical",
            "base_conf_regime",
            "base_conf_direction",
            "volatility",
            "liquidity",
            "spread",
            "transaction_cost",
            "prediction_uncertainty",
            "regime_bull",
            "regime_bear",
            "regime_sideways",
            "regime_high_volatility",
            "regime_low_volatility",
        ]
    )
    min_base_models: int = 2


class MetaLearner:
    def __init__(self, config: MetaLearnerConfig | None = None) -> None:
        self.config = config or MetaLearnerConfig()
        self._model: Any = None
        self._calibrator: Any = None
        self._trained: bool = False
        self._model_ref: str = ""
        self._training_metrics: dict[str, Any] = {}

    @property
    def is_trained(self) -> bool:
        return self._trained

    @property
    def model_ref(self) -> str:
        return self._model_ref

    def validate_oof(self, rows: list[MetaFeatureRow], oof_flags: list[bool]) -> None:
        if self.config.require_oof and len(oof_flags) != len(rows):
            raise ValueError("oof_flags length must match rows length")
        if self.config.require_oof:
            non_oof = sum(1 for f in oof_flags if not f)
            if non_oof > 0:
                raise ValueError(
                    "meta-learner requires out-of-fold predictions; "
                    + str(non_oof)
                    + " of "
                    + str(len(rows))
                    + " rows are in-sample"
                )

    def train(
        self,
        rows: list[MetaFeatureRow],
        labels: list[int],
        oof_flags: list[bool] | None = None,
    ) -> dict[str, Any]:
        if oof_flags is None:
            raise ValueError("oof_flags are required; meta-learner trains only on out-of-fold predictions")
        self.validate_oof(rows, oof_flags)
        if len(rows) < self.config.min_samples:
            raise ValueError(
                "need at least " + str(self.config.min_samples) + " samples, got " + str(len(rows))
            )
        if len(labels) != len(rows):
            raise ValueError("labels length must match rows length")
        for row in rows:
            if len(row.base_predictions) < self.config.min_base_models:
                raise ValueError(
                    "each row needs at least " + str(self.config.min_base_models) + " base models"
                )
        x = np.array([r.to_vector(self.config.feature_names) for r in rows], dtype=float)
        y = np.array(labels, dtype=float)
        try:
            import lightgbm as lgb

            model = lgb.LGBMClassifier(
                objective="binary",
                n_estimators=100,
                learning_rate=0.05,
                num_leaves=15,
                min_child_samples=10,
                subsample=0.8,
                colsample_bytree=0.8,
                random_state=42,
                n_jobs=1,
                verbose=-1,
            )
            model.fit(x, y)
            self._model = model
        except ImportError:
            self._model = _NumpyLogisticRegression()
            self._model.fit(x, y)
        raw_probs = self._raw_predict(x)
        self._calibrator = _PlattCalibrator()
        self._calibrator.fit(raw_probs, y)
        self._trained = True
        self._model_ref = "meta:lgbm:v1:" + datetime.now(UTC).strftime("%Y%m%d")
        cal_probs = self._calibrated_predict(x)
        brier = float(np.mean((cal_probs - y) ** 2))
        accuracy = float(np.mean((cal_probs >= 0.5).astype(int) == y.astype(int)))
        self._training_metrics = {
            "n_samples": len(rows),
            "brier": round(brier, 6),
            "accuracy": round(accuracy, 6),
            "base_models": sorted(set().union(*(r.base_predictions.keys() for r in rows))),
            "feature_names": self.config.feature_names,
        }
        return self._training_metrics

    def predict(self, row: MetaFeatureRow) -> MetaOutput:
        if not self._trained:
            raise RuntimeError("meta-learner is not trained")
        x = np.array([row.to_vector(self.config.feature_names)], dtype=float)
        cal_prob = float(self._calibrated_predict(x)[0])
        expected_return = (cal_prob - 0.5) * 2.0 * row.volatility if row.volatility > 0 else 0.0
        risk_estimate = (1.0 - cal_prob) * row.volatility * 2.0 if row.volatility > 0 else 0.5
        confidence = abs(cal_prob - 0.5) * 2.0
        if row.base_predictions:
            preds = list(row.base_predictions.values())
            uncertainty = float(np.std(preds)) if len(preds) > 1 else 0.3
        else:
            uncertainty = 1.0
        expected_holding = max(1.0, 1.0 / row.volatility * 0.5) if row.volatility > 0 else 5.0
        cost_penalty = row.transaction_cost + row.spread
        ev = cal_prob * abs(expected_return) - (1.0 - cal_prob) * risk_estimate - cost_penalty
        opportunity_score = ev * confidence * (1.0 - uncertainty)
        return MetaOutput(
            probability_success=round(cal_prob, 6),
            expected_value=round(ev, 6),
            expected_return=round(expected_return, 6),
            risk_estimate=round(risk_estimate, 6),
            confidence=round(confidence, 6),
            uncertainty=round(uncertainty, 6),
            expected_holding_time=round(expected_holding, 6),
            opportunity_score=round(opportunity_score, 6),
            model_ref=self._model_ref,
            as_of=datetime.now(UTC).isoformat(),
        )

    def _raw_predict(self, x: np.ndarray) -> np.ndarray:
        if hasattr(self._model, "predict_proba"):
            return np.asarray(self._model.predict_proba(x)[:, 1], dtype=float)
        return np.asarray(self._model.predict(x), dtype=float)

    def _calibrated_predict(self, x: np.ndarray) -> np.ndarray:
        raw = self._raw_predict(x)
        if self._calibrator is not None:
            return np.asarray(self._calibrator.predict(raw), dtype=float)
        return np.asarray(raw, dtype=float)

    @property
    def training_metrics(self) -> dict[str, Any]:
        return dict(self._training_metrics)


class _PlattCalibrator:
    def __init__(self) -> None:
        self._a = 1.0
        self._b = 0.0

    def fit(self, raw: np.ndarray, y: np.ndarray) -> None:
        best_loss = float("inf")
        best_a, best_b = 1.0, 0.0
        for a in [0.5, 1.0, 1.5, 2.0]:
            for b in [-0.5, -0.25, 0.0, 0.25, 0.5]:
                probs = 1.0 / (1.0 + np.exp(-(a * raw + b)))
                probs = np.clip(probs, 1e-15, 1.0 - 1e-15)
                loss = -np.mean(y * np.log(probs) + (1 - y) * np.log(1 - probs))
                if loss < best_loss:
                    best_loss = loss
                    best_a, best_b = a, b
        self._a = best_a
        self._b = best_b

    def predict(self, raw: np.ndarray) -> np.ndarray:
        probs = 1.0 / (1.0 + np.exp(-(self._a * raw + self._b)))
        return np.asarray(np.clip(probs, 0.0, 1.0), dtype=float)


class _NumpyLogisticRegression:
    def __init__(self) -> None:
        self._weights: np.ndarray | None = None
        self._bias = 0.0

    def fit(self, x: np.ndarray, y: np.ndarray, lr: float = 0.01, epochs: int = 200) -> None:
        n, d = x.shape
        self._weights = np.zeros(d)
        self._bias = 0.0
        for _ in range(epochs):
            z = x @ self._weights + self._bias
            pred = 1.0 / (1.0 + np.exp(-np.clip(z, -500, 500)))
            grad_w = x.T @ (pred - y) / n
            grad_b = np.mean(pred - y)
            self._weights -= lr * grad_w
            self._bias -= lr * grad_b

    def predict_proba(self, x: np.ndarray) -> np.ndarray:
        z = x @ self._weights + self._bias
        p = 1.0 / (1.0 + np.exp(-np.clip(z, -500, 500)))
        return np.asarray(np.column_stack([1 - p, p]), dtype=float)

    def predict(self, x: np.ndarray) -> np.ndarray:
        return (self.predict_proba(x)[:, 1] >= 0.5).astype(int)


@dataclass(frozen=True)
class MetaSignal:
    score: float
    direction: str


def combine(scores: dict[str, float], weights: dict[str, float] | None = None) -> MetaSignal:
    if not scores:
        return MetaSignal(score=0.0, direction="neutral")
    w = weights or {k: 1.0 for k in scores}
    total_w = 0.0
    total = 0.0
    for name, value in scores.items():
        weight = float(w.get(name, 1.0))
        total += weight * float(value)
        total_w += weight
    score = total / total_w if total_w else 0.0
    if score > 0.25:
        direction = "long"
    elif score < -0.25:
        direction = "short"
    else:
        direction = "neutral"
    return MetaSignal(score=score, direction=direction)
