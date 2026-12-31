"""Meta-learning engine for combining base model predictions."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import numpy as np


@dataclass(frozen=True)
class MetaFeatureRow:
    base_predictions: dict[str, float] = field(default_factory=dict)
    base_confidences: dict[str, float] = field(default_factory=dict)
    timestamp: datetime | None = None
    label_end_at: datetime | None = None
    regime: str = "unknown"
    instrument: str = ""
    asset_class: str = ""
    timeframe: str = ""
    volatility: float = 0.0
    session: str = ""
    liquidity: float | None = None
    cross_market_signals: dict[str, float] = field(default_factory=dict)
    event_context: dict[str, Any] = field(default_factory=dict)
    spread: float | None = None
    transaction_cost: float | None = None
    prediction_uncertainty: float = 0.0

    def to_vector(self, feature_names: list[str]) -> list[float]:
        lookup: dict[str, float] = {}
        for name, val in self.base_predictions.items():
            lookup["base_pred_" + name] = val
        for name, val in self.base_confidences.items():
            lookup["base_conf_" + name] = val
        lookup["volatility"] = self.volatility
        # Zero is a vector sentinel only; availability flags distinguish it from
        # an observed zero. Persisted feature rows retain None for missing values.
        lookup["liquidity"] = self.liquidity if self.liquidity is not None else 0.0
        lookup["spread"] = self.spread if self.spread is not None else 0.0
        lookup["transaction_cost"] = self.transaction_cost if self.transaction_cost is not None else 0.0
        lookup["liquidity_available"] = float(self.liquidity is not None)
        lookup["spread_available"] = float(self.spread is not None)
        lookup["transaction_cost_available"] = float(self.transaction_cost is not None)
        lookup["prediction_uncertainty"] = self.prediction_uncertainty
        for name, val in self.cross_market_signals.items():
            lookup["cross_" + name] = val
        for r in ("bull", "bear", "sideways", "high_volatility", "low_volatility"):
            lookup["regime_" + r] = 1.0 if self.regime == r else 0.0

        missing = [name for name in feature_names if name not in lookup]
        if missing:
            raise ValueError("missing required meta features: " + ", ".join(missing))
        vector = [float(lookup[name]) for name in feature_names]
        if not np.isfinite(vector).all():
            raise ValueError("meta features must be finite")
        return vector


@dataclass(frozen=True)
class OOFRowEvidence:
    """Auditable metadata for ML artifacts and deterministic agent messages.

    Only learned models have a training-data boundary. Deterministic agent messages
    instead bind to their immutable message envelope, decision timestamp and
    physical creation timestamp. Production evidence must resolve both source
    kinds against persisted records and trusted run lineage.
    """

    fold_id: str
    source_run_id: str
    model_refs: dict[str, str]
    model_artifact_sha256: dict[str, str]
    agent_message_sha256: dict[str, str]
    trained_until: dict[str, datetime]
    prediction_as_of: dict[str, datetime]
    prediction_generated_at: dict[str, datetime]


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
            "liquidity_available",
            "spread_available",
            "transaction_cost_available",
            "prediction_uncertainty",
            "regime_bull",
            "regime_bear",
            "regime_sideways",
            "regime_high_volatility",
            "regime_low_volatility",
        ]
    )
    min_base_models: int = 2
    calibration_fraction: float = 0.2
    test_fraction: float = 0.2
    min_calibration_samples: int = 30
    min_test_samples: int = 30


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

    def validate_oof(
        self,
        rows: list[MetaFeatureRow],
        oof_flags: list[bool],
        oof_evidence: list[OOFRowEvidence] | None = None,
    ) -> None:
        if not isinstance(oof_flags, list) or len(oof_flags) != len(rows):
            raise ValueError("oof_flags must be a list matching rows length")
        if any(type(flag) is not bool for flag in oof_flags):
            raise ValueError("every oof_flag must be a boolean")
        non_oof = sum(1 for flag in oof_flags if not flag)
        if self.config.require_oof and non_oof:
            raise ValueError(
                "meta-learner requires out-of-fold predictions; "
                + str(non_oof)
                + " of "
                + str(len(rows))
                + " rows are in-sample"
            )
        if self.config.require_oof and oof_evidence is None:
            raise ValueError("point-in-time OOF evidence is required; boolean flags alone are not proof")
        if oof_evidence is not None and (
            not isinstance(oof_evidence, list) or len(oof_evidence) != len(rows)
        ):
            raise ValueError("oof_evidence must contain one record per meta row")
        previous_ts: datetime | None = None
        for index, row in enumerate(rows):
            if row.timestamp is None or row.label_end_at is None:
                raise ValueError("each meta row requires timestamp and label_end_at")
            timestamp, label_end = row.timestamp, row.label_end_at
            if timestamp.tzinfo is None or timestamp.utcoffset() is None:
                raise ValueError(f"row {index} timestamp must be timezone-aware")
            if label_end.tzinfo is None or label_end.utcoffset() is None:
                raise ValueError(f"row {index} label_end_at must be timezone-aware")
            if label_end < timestamp:
                raise ValueError(f"row {index} label_end_at precedes its decision timestamp")
            if previous_ts is not None and timestamp <= previous_ts:
                raise ValueError("meta rows must be strictly ordered by timestamp")
            previous_ts = timestamp
            if oof_evidence is not None:
                evidence = oof_evidence[index]
                if not isinstance(evidence, OOFRowEvidence):
                    raise ValueError(f"row {index} requires typed OOF evidence")
                if (
                    not isinstance(evidence.fold_id, str)
                    or not evidence.fold_id.strip()
                    or not isinstance(evidence.source_run_id, str)
                    or not evidence.source_run_id.strip()
                ):
                    raise ValueError(f"row {index} OOF evidence requires fold_id and source_run_id")
                prediction_names = set(row.base_predictions)
                if (
                    set(evidence.model_refs) != set(evidence.model_artifact_sha256)
                    or set(evidence.model_artifact_sha256) | set(evidence.agent_message_sha256)
                    != prediction_names
                    or set(evidence.model_artifact_sha256) & set(evidence.agent_message_sha256)
                    or set(evidence.trained_until) != set(evidence.model_artifact_sha256)
                    or set(evidence.prediction_as_of) != prediction_names
                    or set(evidence.prediction_generated_at) != prediction_names
                ):
                    raise ValueError(f"row {index} OOF evidence must cover every base prediction exactly")
                for name in sorted(prediction_names):
                    is_model_artifact = name in evidence.model_artifact_sha256
                    if is_model_artifact:
                        model_ref = evidence.model_refs[name]
                        if not isinstance(model_ref, str) or not model_ref.strip():
                            raise ValueError(f"row {index} OOF model_ref for {name} is empty")
                    artifact_sha256 = (
                        evidence.model_artifact_sha256.get(name)
                        if is_model_artifact
                        else evidence.agent_message_sha256.get(name)
                    )
                    if (
                        not isinstance(artifact_sha256, str)
                        or len(artifact_sha256) != 64
                        or any(char not in "0123456789abcdef" for char in artifact_sha256)
                    ):
                        raise ValueError(f"row {index} OOF source hash for {name} must be lowercase SHA-256")
                    trained_until = evidence.trained_until.get(name)
                    prediction_as_of = evidence.prediction_as_of[name]
                    generated_at = evidence.prediction_generated_at[name]
                    if (
                        (
                            is_model_artifact
                            and (
                                not isinstance(trained_until, datetime)
                                or trained_until.tzinfo is None
                                or trained_until.utcoffset() is None
                            )
                        )
                        or not isinstance(prediction_as_of, datetime)
                        or prediction_as_of.tzinfo is None
                        or prediction_as_of.utcoffset() is None
                        or not isinstance(generated_at, datetime)
                        or generated_at.tzinfo is None
                        or generated_at.utcoffset() is None
                    ):
                        raise ValueError(f"row {index} OOF timestamps for {name} must be timezone-aware")
                    if prediction_as_of != timestamp:
                        raise ValueError(
                            f"row {index} base prediction {name} was not generated for the decision timestamp"
                        )
                    if (
                        is_model_artifact
                        and isinstance(trained_until, datetime)
                        and trained_until >= prediction_as_of
                    ):
                        raise ValueError(
                            f"row {index} base model {name} was trained on future or same-time data"
                        )
                    if generated_at < prediction_as_of:
                        raise ValueError(
                            f"row {index} base prediction {name} generation time precedes its decision timestamp"
                        )

        scopes = {(row.instrument, row.asset_class, row.timeframe) for row in rows}
        if len(scopes) > 1:
            raise ValueError("meta training rows must share one instrument, asset_class and timeframe")

    def train(
        self,
        rows: list[MetaFeatureRow],
        labels: list[int],
        oof_flags: list[bool] | None = None,
        *,
        oof_evidence: list[OOFRowEvidence] | None = None,
        split_sizes: tuple[int, int, int] | None = None,
    ) -> dict[str, Any]:
        if oof_flags is None:
            raise ValueError("oof_flags are required; meta-learner trains only on out-of-fold predictions")
        self.validate_oof(rows, oof_flags, oof_evidence)
        if len(rows) < self.config.min_samples:
            raise ValueError(
                "need at least " + str(self.config.min_samples) + " samples, got " + str(len(rows))
            )
        if len(labels) != len(rows):
            raise ValueError("labels length must match rows length")
        if any(type(label) is not int or label not in (0, 1) for label in labels):
            raise ValueError("meta labels must be binary integers 0 or 1")
        if not 0 < self.config.calibration_fraction < 0.5:
            raise ValueError("calibration_fraction must be between 0 and 0.5")
        if not 0 < self.config.test_fraction < 0.5:
            raise ValueError("test_fraction must be between 0 and 0.5")
        if self.config.calibration_fraction + self.config.test_fraction >= 0.8:
            raise ValueError("calibration and test fractions leave insufficient training data")

        n = len(rows)
        if split_sizes is None:
            train_end = int(n * (1.0 - self.config.calibration_fraction - self.config.test_fraction))
            calibration_end = int(n * (1.0 - self.config.test_fraction))
            n_calibration = calibration_end - train_end
            n_test = n - calibration_end
        else:
            if (
                not isinstance(split_sizes, tuple)
                or len(split_sizes) != 3
                or any(type(size) is not int or size < 1 for size in split_sizes)
                or sum(split_sizes) != n
            ):
                raise ValueError(
                    "split_sizes must contain three positive integer counts summing to rows length"
                )
            train_end, n_calibration, n_test = split_sizes
            calibration_end = train_end + n_calibration
        if train_end < 2 or n_calibration < self.config.min_calibration_samples:
            raise ValueError("insufficient chronological training or calibration samples")
        if n_test < self.config.min_test_samples:
            raise ValueError("insufficient untouched chronological test samples")

        # Purge boundary observations whose forward labels overlap the next split.
        train_label_end = max(row.label_end_at for row in rows[:train_end] if row.label_end_at is not None)
        calibration_first = rows[train_end]
        calibration_label_end = max(
            row.label_end_at for row in rows[train_end:calibration_end] if row.label_end_at is not None
        )
        test_first = rows[calibration_end]
        train_last_ts = rows[train_end - 1].timestamp
        calibration_last_ts = rows[calibration_end - 1].timestamp
        assert train_last_ts is not None
        assert calibration_last_ts is not None
        assert calibration_first.timestamp is not None
        assert test_first.timestamp is not None
        if train_label_end >= calibration_first.timestamp:
            raise ValueError("training labels overlap the calibration window; purge/embargo required")
        if calibration_label_end >= test_first.timestamp:
            raise ValueError("calibration labels overlap the test window; purge/embargo required")

        for row in rows:
            if len(row.base_predictions) < self.config.min_base_models:
                raise ValueError(
                    "each row needs at least " + str(self.config.min_base_models) + " base models"
                )

        x = np.asarray([r.to_vector(self.config.feature_names) for r in rows], dtype=float)
        y = np.asarray(labels, dtype=float)
        if not np.isfinite(x).all():
            raise ValueError("meta features must be finite")
        if not np.isfinite(y).all():
            raise ValueError("meta labels must be finite")
        x_train, y_train = x[:train_end], y[:train_end]
        x_cal, y_cal = x[train_end:calibration_end], y[train_end:calibration_end]
        x_test, y_test = x[calibration_end:], y[calibration_end:]
        if len(np.unique(y_train)) < 2:
            raise ValueError("chronological training split must contain both classes")
        if len(np.unique(y_cal)) < 2:
            raise ValueError("chronological calibration split must contain both classes")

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
            model.fit(x_train, y_train)
            self._model = model
            model_backend = "lightgbm"
        except ImportError:
            self._model = _NumpyLogisticRegression()
            self._model.fit(x_train, y_train)
            model_backend = "numpy_logistic"

        # Calibration is fitted only on a later, disjoint time window.
        raw_cal = self._raw_predict(x_cal)
        self._calibrator = _PlattCalibrator()
        self._calibrator.fit(raw_cal, y_cal)
        raw_test = self._raw_predict(x_test)
        calibrated_test = np.asarray(self._calibrator.predict(raw_test), dtype=float)
        calibrated_test = np.clip(calibrated_test, 1e-12, 1.0 - 1e-12)

        brier = float(np.mean((calibrated_test - y_test) ** 2))
        raw_brier = float(np.mean((raw_test - y_test) ** 2))
        prevalence = float(np.mean(y_train))
        baseline_brier = float(np.mean((prevalence - y_test) ** 2))
        brier_skill = 1.0 - brier / baseline_brier if baseline_brier > 0 else 0.0
        log_loss = float(
            -np.mean(y_test * np.log(calibrated_test) + (1.0 - y_test) * np.log(1.0 - calibrated_test))
        )
        predicted = calibrated_test >= 0.5
        actual = y_test >= 0.5
        tp = int(np.sum(predicted & actual))
        fp = int(np.sum(predicted & ~actual))
        fn = int(np.sum(~predicted & actual))
        precision = tp / (tp + fp) if tp + fp else 0.0
        recall = tp / (tp + fn) if tp + fn else 0.0
        f1 = 2.0 * precision * recall / (precision + recall) if precision + recall else 0.0
        accuracy = float(np.mean(predicted == actual))
        ece = 0.0
        calibration_bins: list[dict[str, float | int]] = []
        for lower in np.linspace(0.0, 0.9, 10):
            upper = lower + 0.1
            mask = (calibrated_test >= lower) & (
                calibrated_test < upper if upper < 1.0 else calibrated_test <= upper
            )
            count = int(np.sum(mask))
            if count:
                confidence = float(np.mean(calibrated_test[mask]))
                observed = float(np.mean(y_test[mask]))
                ece += count / len(y_test) * abs(confidence - observed)
                calibration_bins.append(
                    {
                        "lower": float(lower),
                        "upper": float(upper),
                        "count": count,
                        "confidence": confidence,
                        "observed_rate": observed,
                    }
                )

        train_end_ts = rows[train_end - 1].timestamp
        calibration_end_ts = rows[calibration_end - 1].timestamp
        test_start_ts = test_first.timestamp
        assert train_end_ts is not None
        assert calibration_end_ts is not None
        assert test_start_ts is not None

        self._trained = True
        self._model_ref = f"meta:{model_backend}:v2:" + datetime.now(UTC).strftime("%Y%m%d")
        self._training_metrics = {
            "n_samples": len(rows),
            "n_train": train_end,
            "n_calibration": n_calibration,
            "n_test": n_test,
            "model_backend": model_backend,
            "brier": round(brier, 6),
            "brier_raw": round(raw_brier, 6),
            "brier_climatology": round(baseline_brier, 6),
            "brier_skill_score": round(brier_skill, 6),
            "log_loss": round(log_loss, 6),
            "accuracy": round(accuracy, 6),
            "precision": round(precision, 6),
            "recall": round(recall, 6),
            "f1": round(f1, 6),
            "expected_calibration_error": round(ece, 6),
            "calibration_bins": calibration_bins,
            "test_class_counts": {
                "negative": int(np.sum(y_test == 0)),
                "positive": int(np.sum(y_test == 1)),
            },
            "base_models": sorted(set().union(*(r.base_predictions.keys() for r in rows))),
            "feature_names": list(self.config.feature_names),
            "split_boundaries": {
                "train_end": train_last_ts.isoformat(),
                "calibration_end": calibration_last_ts.isoformat(),
                "test_start": test_first.timestamp.isoformat() if test_first.timestamp else None,
            },
            "training_data_start": rows[0].timestamp.isoformat() if rows[0].timestamp else None,
            "training_data_end": train_last_ts.isoformat(),
            "training_label_end": train_label_end.isoformat(),
            "oof_rows": sum(1 for flag in oof_flags if flag),
            "oof_required": self.config.require_oof,
        }
        return dict(self._training_metrics)

    def to_bytes(self) -> bytes:
        """Serialize a trained learner without Python pickle or executable payloads.

        The artifact is JSON. LightGBM is stored as its native model text; the
        dependency-free fallback is stored as finite numeric weights.
        """
        if not self._trained or self._model is None or self._calibrator is None:
            raise RuntimeError("cannot serialize an untrained meta-learner")

        backend = self._training_metrics.get("model_backend")
        if backend == "lightgbm":
            booster = getattr(self._model, "booster_", None)
            if booster is None:
                raise ValueError("trained LightGBM model has no native booster")
            model_payload = {
                "kind": "lightgbm",
                "model_text": booster.model_to_string(),
            }
        elif backend == "numpy_logistic":
            weights = getattr(self._model, "_weights", None)
            bias = getattr(self._model, "_bias", None)
            if weights is None or bias is None:
                raise ValueError("trained numpy model is incomplete")
            weight_values = np.asarray(weights, dtype=float)
            if (
                weight_values.shape != (len(self.config.feature_names),)
                or not np.isfinite(weight_values).all()
            ):
                raise ValueError("trained numpy model weights are invalid")
            if not np.isfinite(float(bias)):
                raise ValueError("trained numpy model bias is invalid")
            model_payload = {
                "kind": "numpy_logistic",
                "weights": weight_values.tolist(),
                "bias": float(bias),
            }
        else:
            raise ValueError(f"unsupported meta model backend: {backend!r}")

        calibrator_a = float(getattr(self._calibrator, "_a", float("nan")))
        calibrator_b = float(getattr(self._calibrator, "_b", float("nan")))
        if not np.isfinite([calibrator_a, calibrator_b]).all():
            raise ValueError("meta calibrator parameters are invalid")

        payload = {
            "format": "aat-meta-learner",
            "version": 1,
            "model_ref": self._model_ref,
            "config": {
                "min_samples": self.config.min_samples,
                "require_oof": self.config.require_oof,
                "feature_names": self.config.feature_names,
                "min_base_models": self.config.min_base_models,
                "calibration_fraction": self.config.calibration_fraction,
                "test_fraction": self.config.test_fraction,
                "min_calibration_samples": self.config.min_calibration_samples,
                "min_test_samples": self.config.min_test_samples,
            },
            "training_metrics": self._training_metrics,
            "model": model_payload,
            "calibrator": {"a": calibrator_a, "b": calibrator_b},
        }
        try:
            return json.dumps(
                payload,
                sort_keys=True,
                separators=(",", ":"),
                ensure_ascii=False,
                allow_nan=False,
            ).encode("utf-8")
        except (TypeError, ValueError) as exc:
            raise ValueError("meta learner contains non-JSON artifact metadata") from exc

    @classmethod
    def from_bytes(cls, artifact: bytes) -> MetaLearner:
        """Restore a versioned JSON artifact; no arbitrary code is deserialized."""
        try:
            payload = json.loads(artifact.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError("invalid meta learner artifact JSON") from exc
        if not isinstance(payload, dict) or payload.get("format") != "aat-meta-learner":
            raise ValueError("unrecognized meta learner artifact format")
        if payload.get("version") != 1:
            raise ValueError(f"unsupported meta learner artifact version: {payload.get('version')!r}")

        config_payload = payload.get("config")
        model_payload = payload.get("model")
        calibrator_payload = payload.get("calibrator")
        metrics = payload.get("training_metrics")
        model_ref = payload.get("model_ref")
        if not isinstance(config_payload, dict) or not isinstance(model_payload, dict):
            raise ValueError("meta learner artifact is missing configuration or model data")
        if not isinstance(calibrator_payload, dict) or not isinstance(metrics, dict):
            raise ValueError("meta learner artifact is missing calibration or training metrics")
        if not isinstance(model_ref, str) or not model_ref.strip():
            raise ValueError("meta learner artifact has no model reference")

        try:
            config = MetaLearnerConfig(**config_payload)
            learner = cls(config)
            kind = model_payload.get("kind")
            if kind == "lightgbm":
                model_text = model_payload.get("model_text")
                if not isinstance(model_text, str) or not model_text.strip():
                    raise ValueError("LightGBM artifact has no model text")
                import lightgbm as lgb

                learner._model = lgb.Booster(model_str=model_text)
            elif kind == "numpy_logistic":
                weights_raw = model_payload.get("weights")
                bias_raw = model_payload.get("bias")
                if not isinstance(weights_raw, list):
                    raise ValueError("numpy meta model weights are invalid")
                if isinstance(bias_raw, bool) or not isinstance(bias_raw, (int, float)):
                    raise ValueError("numpy meta model bias is invalid")
                weights = np.asarray(weights_raw, dtype=float)
                bias = float(bias_raw)
                if weights.shape != (len(config.feature_names),) or not np.isfinite(weights).all():
                    raise ValueError("numpy meta model weights are invalid")
                if not np.isfinite(bias):
                    raise ValueError("numpy meta model bias is invalid")
                model = _NumpyLogisticRegression()
                model._weights = weights
                model._bias = bias
                learner._model = model
            else:
                raise ValueError(f"unsupported meta model artifact kind: {kind!r}")

            a_raw = calibrator_payload.get("a")
            b_raw = calibrator_payload.get("b")
            if (
                isinstance(a_raw, bool)
                or not isinstance(a_raw, (int, float))
                or isinstance(b_raw, bool)
                or not isinstance(b_raw, (int, float))
            ):
                raise ValueError("meta calibrator parameters are invalid")
            a = float(a_raw)
            b = float(b_raw)
            if not np.isfinite([a, b]).all():
                raise ValueError("meta calibrator parameters are invalid")
            calibrator = _PlattCalibrator()
            calibrator._a = a
            calibrator._b = b
        except (ImportError, TypeError, ValueError) as exc:
            raise ValueError(f"invalid meta learner artifact: {exc}") from exc

        learner._calibrator = calibrator
        learner._model_ref = model_ref
        learner._training_metrics = metrics
        learner._trained = True
        return learner

    def predict(self, row: MetaFeatureRow) -> MetaOutput:
        if not self._trained:
            raise RuntimeError("meta-learner is not trained")
        if row.timestamp is None or row.timestamp.tzinfo is None or row.timestamp.utcoffset() is None:
            raise ValueError("prediction row requires a timezone-aware timestamp")
        x = np.array([row.to_vector(self.config.feature_names)], dtype=float)
        if not np.isfinite(x).all():
            raise ValueError("meta prediction features must be finite")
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
        if row.transaction_cost is None or row.spread is None:
            raise ValueError("prediction requires explicit spread and transaction_cost")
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
            as_of=row.timestamp.astimezone(UTC).isoformat(),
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
