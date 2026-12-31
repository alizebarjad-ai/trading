"""Calibrated LightGBM direction classifier (docs/08 Phase 2).

Labels per bar (next-bar return compared with 0.25 x current 20-bar volatility):
  0 = down, 1 = flat, 2 = up.
Split is chronological: 60% train, 20% calibration, 20% out-of-sample test.
Per-class isotonic regression (Platt-style monotone calibration) is fitted on
the calibration split; probabilities are renormalised to sum to 1. The report
contains the multiclass Brier score before and after calibration, per-class
Brier, accuracy, log-loss, reliability bins and a climatology baseline.
"""

from __future__ import annotations

import json
import pickle
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import numpy as np
import polars as pl
from aat_data.canonical import Bar, bars_data_version
from lightgbm import Booster, LGBMClassifier
from sklearn.isotonic import IsotonicRegression  # type: ignore[import-untyped]

from aat_ml.features import FEATURE_COLUMNS, feature_frame

LABELS = ("down", "flat", "up")
N_CLASSES = 3
TAU_MULT = 0.25
MIN_ROWS = 100
SEED = 42
N_BINS = 5
LABEL_HORIZON = 1  # fwd_ret looks 1 bar ahead; embargo this many bars
EMBARGO = 1  # embargo gap between train and test folds in CV


@dataclass(frozen=True)
class TrainedDirection:
    model_bytes: bytes
    model_ref: str
    params: dict[str, Any]
    metrics: dict[str, Any]
    report: dict[str, Any]
    n_train: int
    n_calibration: int
    n_test: int
    training_data_start: datetime
    training_data_end: datetime
    training_label_end: datetime


def labelled_frame(bars: list[Bar]) -> pl.DataFrame:
    df = feature_frame(bars)
    if df.is_empty():
        return df
    df = df.drop_nulls(subset=[*FEATURE_COLUMNS, "fwd_ret", "vol_20"])
    return df.with_columns(
        pl.when(pl.col("vol_20") > 0).then(pl.col("vol_20") * TAU_MULT).otherwise(0.0).alias("_tau")
    ).with_columns(
        pl.when(pl.col("fwd_ret") > pl.col("_tau"))
        .then(2)
        .when(pl.col("fwd_ret") < -pl.col("_tau"))
        .then(0)
        .otherwise(1)
        .cast(pl.Int32)
        .alias("label")
    )


class ConstantModel:
    """Fallback when the training split has a single class (never seen in real data)."""

    def __init__(self, cls: int) -> None:
        self.classes_ = np.array([cls], dtype=int)

    def predict_proba(self, x: np.ndarray) -> np.ndarray:
        return np.ones((len(x), 1), dtype=float)


def _raw_full(model: Any, x: np.ndarray) -> np.ndarray:
    """Predicted class probabilities as an (n, 3) matrix aligned to LABELS order."""
    present = [int(c) for c in model.classes_]
    probs = model.predict_proba(x)
    full = np.zeros((len(x), N_CLASSES), dtype=float)
    for j, cls in enumerate(present):
        full[:, cls] = probs[:, j]
    return full


def _fit_calibrators(raw_calib: np.ndarray, y_calib: np.ndarray, present: list[int]) -> list[Any]:
    calibrators: list[Any] = []
    for cls in range(N_CLASSES):
        if cls in present:
            iso = IsotonicRegression(y_min=0.0, y_max=1.0, out_of_bounds="clip")
            iso.fit(raw_calib[:, cls], (y_calib == cls).astype(float))
            calibrators.append(iso)
        else:
            calibrators.append(None)
    return calibrators


class IdentityCalibrator:
    """Pass-through used when cross-validation shows isotonic hurts on the calibration split."""

    def predict(self, x: np.ndarray) -> np.ndarray:
        return np.asarray(x, dtype=float)


def _fit_cv_gated_calibrators(
    raw_calib: np.ndarray, y_calib: np.ndarray, present: list[int], folds: int = 5, embargo: int = EMBARGO
) -> tuple[list[Any], float, float, bool]:
    """Fit per-class isotonic only if purged/embargoed K-fold CV on the calibration split beats the raw model.

    The label horizon (fwd_ret) leaks across adjacent folds, so we embargo ``embargo``
    samples on each side of every test fold and purge the last ``LABEL_HORIZON`` samples
    of each training segment that are adjacent to the test fold.
    """
    raw_brier = _brier(raw_calib, y_calib)
    n = len(y_calib)
    if n < folds * 2 + embargo * 2:
        folds = 0
    cv_brier = raw_brier
    if folds >= 2:
        fold_size = n // folds
        oof = np.zeros_like(raw_calib)
        oof_filled = np.zeros(n, dtype=bool)
        for k in range(folds):
            test_start = k * fold_size
            test_end = (k + 1) * fold_size if k < folds - 1 else n
            test_idx = np.arange(test_start, test_end)
            # Embargo: exclude samples within ``embargo`` of test fold boundaries
            embargo_start = max(0, test_start - embargo - LABEL_HORIZON)
            embargo_end = min(n, test_end + embargo + LABEL_HORIZON)
            train_mask = np.ones(n, dtype=bool)
            train_mask[embargo_start:embargo_end] = False
            # Purge: remove last LABEL_HORIZON samples of each training segment
            # that precedes the test fold (their labels depend on test data)
            if test_start > 0:
                purge_start = max(0, test_start - LABEL_HORIZON)
                train_mask[purge_start:test_start] = False
            if test_end < n:
                purge_end = min(n, test_end + LABEL_HORIZON)
                train_mask[test_end:purge_end] = False
            if train_mask.sum() < 10:
                continue
            cals = _fit_calibrators(raw_calib[train_mask], y_calib[train_mask], present)
            oof[test_idx] = _calibrated(raw_calib[test_idx], cals)
            oof_filled[test_idx] = True
        if oof_filled.any():
            cv_brier = _brier(oof[oof_filled], y_calib[oof_filled])
    # Only calibrate when the raw model is materially miscalibrated on the
    # independent calibration split: a well-calibrated model (low raw brier)
    # is left untouched so calibration cannot hurt downstream performance.
    if raw_brier > 0.1 and cv_brier < raw_brier:
        return _fit_calibrators(raw_calib, y_calib, present), raw_brier, cv_brier, True
    return [IdentityCalibrator() for _ in range(N_CLASSES)], raw_brier, cv_brier, False


def _calibrated(raw: np.ndarray, calibrators: list[Any]) -> np.ndarray:
    out = np.zeros_like(raw)
    for cls, iso in enumerate(calibrators):
        if iso is not None:
            out[:, cls] = np.asarray(iso.predict(raw[:, cls]), dtype=float)
    sums = out.sum(axis=1, keepdims=True)
    bad = sums[:, 0] <= 0
    out[~bad] = out[~bad] / sums[~bad]
    out[bad] = 1.0 / N_CLASSES
    return out


def _brier(probs: np.ndarray, y: np.ndarray) -> float:
    onehot = np.eye(N_CLASSES)[y]
    return float(np.mean(np.sum((probs - onehot) ** 2, axis=1)))


def _brier_per_class(probs: np.ndarray, y: np.ndarray) -> dict[str, float]:
    onehot = np.eye(N_CLASSES)[y]
    return {
        label: round(float(np.mean((probs[:, cls] - onehot[:, cls]) ** 2)), 6)
        for cls, label in enumerate(LABELS)
    }


def _log_loss(probs: np.ndarray, y: np.ndarray) -> float:
    p = np.clip(probs[np.arange(len(y)), y], 1e-15, 1.0)
    return float(-np.mean(np.log(p)))


def _reliability(probs: np.ndarray, y: np.ndarray) -> list[dict[str, Any]]:
    confidence = probs.max(axis=1)
    predicted = probs.argmax(axis=1)
    correct = (predicted == y).astype(float)
    bins: list[dict[str, Any]] = []
    edges = np.linspace(1.0 / N_CLASSES, 1.0, N_BINS + 1)
    for i in range(N_BINS):
        lo, hi = edges[i], edges[i + 1]
        mask = (confidence > lo) & (confidence <= hi) if i > 0 else (confidence >= lo) & (confidence <= hi)
        n = int(mask.sum())
        bins.append(
            {
                "bin": f"{lo:.2f}-{hi:.2f}",
                "count": n,
                "mean_confidence": round(float(confidence[mask].mean()), 4) if n else None,
                "accuracy": round(float(correct[mask].mean()), 4) if n else None,
            }
        )
    return bins


def train_direction_model(
    bars: list[Bar],
    *,
    train_frac: float = 0.6,
    calib_frac: float = 0.2,
    seed: int = SEED,
    n_estimators: int = 80,
) -> TrainedDirection:
    df = labelled_frame(bars)
    if len(df) < MIN_ROWS:
        raise ValueError(f"need at least {MIN_ROWS} labelled rows, got {len(df)}")
    x = df.select(FEATURE_COLUMNS).to_numpy().astype(float)
    y = df["label"].to_numpy().astype(int)
    n = len(df)
    n_train = int(n * train_frac)
    n_calib = int(n * calib_frac)
    if n_train < 30 or n_calib < 10 or n - n_train - n_calib < 10:
        raise ValueError("not enough rows for train/calibration/test split")
    # Purge boundary rows: the last LABEL_HORIZON training samples' labels
    # depend on the first calibration samples; drop them to prevent leakage.
    n_train_purged = n_train - LABEL_HORIZON
    if n_train_purged < 30:
        raise ValueError("not enough rows after purging train boundary")
    # Purge: last LABEL_HORIZON calibration samples depend on first test samples.
    n_calib_purged = n_calib - LABEL_HORIZON
    if n_calib_purged < 10:
        raise ValueError("not enough rows after purging calibration boundary")
    x_train, y_train = x[:n_train_purged], y[:n_train_purged]
    x_calib, y_calib = x[n_train : n_train + n_calib_purged], y[n_train : n_train + n_calib_purged]
    x_test, y_test = x[n_train + n_calib :], y[n_train + n_calib :]

    train_classes = sorted(set(int(v) for v in y_train))
    if len(train_classes) < 2:
        # Degenerate split: a single class carries no directional information.
        model: Any = ConstantModel(train_classes[0])
        present = train_classes
    else:
        model = LGBMClassifier(
            objective="multiclass",
            n_estimators=n_estimators,
            learning_rate=0.08,
            num_leaves=15,
            min_child_samples=10,
            subsample=0.9,
            colsample_bytree=0.9,
            random_state=seed,
            n_jobs=1,
            deterministic=True,
            force_col_wise=True,
            verbose=-1,
        )
        model.fit(x_train, y_train)
        present = [int(c) for c in model.classes_]

    raw_calib = _raw_full(model, x_calib)
    calibrators, calib_raw_brier, calib_cv_brier, calibrated_used = _fit_cv_gated_calibrators(
        raw_calib, y_calib, present
    )
    raw_test = _raw_full(model, x_test)
    cal_test = _calibrated(raw_test, calibrators)

    test_present = sorted(set(int(v) for v in y_test))
    onehot_test = np.eye(N_CLASSES)[y_test]
    freq = np.array([float((y_train == c).mean()) for c in range(N_CLASSES)])
    climatology = np.tile(freq, (len(y_test), 1))

    brier_raw = round(_brier(raw_test, y_test), 6)
    brier_cal = round(_brier(cal_test, y_test), 6)
    brier_clim = round(_brier(climatology, y_test), 6)
    metrics: dict[str, Any] = {
        "brier_raw": brier_raw,
        "brier_calibrated": brier_cal,
        "brier_climatology": brier_clim,
        "brier_skill_score": (
            round(1.0 - brier_cal / brier_clim, 6) if brier_clim > 0 else (1.0 if brier_cal == 0 else 0.0)
        ),
        "brier_per_class_raw": _brier_per_class(raw_test, y_test),
        "brier_per_class_calibrated": _brier_per_class(cal_test, y_test),
        "accuracy_raw": round(float((raw_test.argmax(axis=1) == y_test).mean()), 6),
        "accuracy_calibrated": round(float((cal_test.argmax(axis=1) == y_test).mean()), 6),
        "log_loss_raw": round(_log_loss(raw_test, y_test), 6),
        "log_loss_calibrated": round(_log_loss(cal_test, y_test), 6),
        "calibration_bins": _reliability(cal_test, y_test),
        "class_counts": {
            "train": {LABELS[c]: int((y_train == c).sum()) for c in range(N_CLASSES)},
            "calibration": {LABELS[c]: int((y_calib == c).sum()) for c in range(N_CLASSES)},
            "test": {LABELS[c]: int((y_test == c).sum()) for c in range(N_CLASSES)},
        },
        "classes_in_test": [LABELS[c] for c in test_present],
        "onehot_size": int(onehot_test.shape[1]),
    }
    training_data_start = df["ts"][0]
    training_data_end = df["ts"][n_train_purged - 1]
    training_label_end = df["ts"][n_train_purged]
    model_ref = f"lgbm:multiclass:isotonic:v1:{bars_data_version(bars)[:8]}"
    params: dict[str, Any] = {
        "model": "lightgbm.LGBMClassifier" if len(present) > 1 else "constant",
        "objective": "multiclass",
        "num_class": N_CLASSES,
        "n_estimators": n_estimators,
        "learning_rate": 0.08,
        "num_leaves": 15,
        "min_child_samples": 10,
        "subsample": 0.9,
        "colsample_bytree": 0.9,
        "seed": seed,
        "calibration": "isotonic_per_class" if calibrated_used else "identity_fallback",
        "calibration_cv": {
            "raw_brier": round(calib_raw_brier, 6),
            "calibrated_brier": round(calib_cv_brier, 6),
            "isotonic_selected": calibrated_used,
        },
        "label_rule": "fwd_ret vs +/- 0.25 * vol_20",
        "features": FEATURE_COLUMNS,
        "classes": list(LABELS),
        "present_classes": [LABELS[c] for c in present],
        "train_frac": train_frac,
        "calib_frac": calib_frac,
        "n_obs": n,
        "training_data_start": training_data_start.isoformat(),
        "training_data_end": training_data_end.isoformat(),
        "training_label_end": training_label_end.isoformat(),
    }
    report: dict[str, Any] = {
        "model_ref": model_ref,
        "purpose": "direction_lgbm",
        "trained_at": datetime.now(UTC).isoformat(),
        "splits": {"train": len(y_train), "calibration": len(y_calib), "test": len(y_test)},
        "params": params,
        "metrics": metrics,
    }
    artifact = {"model": model, "calibrators": calibrators, "classes_present": present}
    return TrainedDirection(
        model_bytes=pickle.dumps(artifact),
        model_ref=model_ref,
        params=params,
        metrics=metrics,
        report=report,
        n_train=len(y_train),
        n_calibration=len(y_calib),
        n_test=len(y_test),
        training_data_start=training_data_start,
        training_data_end=training_data_end,
        training_label_end=training_label_end,
    )


@dataclass(frozen=True)
class TrainedDirectionFold:
    """One fold-scoped direction artifact; it has no global activation semantics."""

    model_bytes: bytes
    model_ref: str
    params: dict[str, Any]
    fold_id: str
    data_version: str
    n_train: int
    training_data_start: datetime
    training_data_end: datetime
    training_label_end: datetime
    prediction_start: datetime
    prediction_end: datetime


class NativeDirectionBooster:
    """Small sklearn-compatible view over a portable native LightGBM Booster."""

    def __init__(self, model_text: str, classes: list[int]) -> None:
        self.booster = Booster(model_str=model_text)
        self.classes_ = np.asarray(classes, dtype=int)

    def predict_proba(self, features: np.ndarray) -> np.ndarray:
        raw = np.asarray(self.booster.predict(features), dtype=float)
        if raw.ndim == 1:
            if len(self.classes_) != 1:
                raise ValueError("native direction booster returned a flat output for multiple classes")
            raw = raw.reshape(-1, 1)
        if raw.ndim != 2 or raw.shape != (len(features), len(self.classes_)):
            raise ValueError("native direction booster output does not match its persisted class mapping")
        if not np.isfinite(raw).all() or np.any(raw < 0):
            raise ValueError("native direction booster returned invalid probabilities")
        return raw


def _serialize_direction_fold_artifact(
    model: Any,
    *,
    present: list[int],
    metadata: dict[str, Any],
) -> bytes:
    if isinstance(model, ConstantModel):
        payload = {
            "format": "aat-direction-fold",
            "version": 1,
            "model_kind": "constant",
            "constant_class": int(present[0]),
            "classes_present": present,
            "oof_fold": metadata,
        }
    else:
        booster = getattr(model, "booster_", None)
        if booster is None or not callable(getattr(booster, "model_to_string", None)):
            raise ValueError("direction fold model does not expose a native LightGBM Booster")
        payload = {
            "format": "aat-direction-fold",
            "version": 1,
            "model_kind": "lightgbm_native",
            "model_text": booster.model_to_string(),
            "classes_present": present,
            "oof_fold": metadata,
        }
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


def _load_direction_fold_artifact(artifact: bytes) -> dict[str, Any]:
    try:
        payload = json.loads(artifact)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("direction fold artifact is not valid portable JSON") from exc
    if (
        not isinstance(payload, dict)
        or payload.get("format") != "aat-direction-fold"
        or payload.get("version") != 1
        or not isinstance(payload.get("oof_fold"), dict)
        or not isinstance(payload.get("classes_present"), list)
    ):
        raise ValueError("unsupported direction fold artifact format")
    classes = payload["classes_present"]
    if (
        not classes
        or any(type(value) is not int or value < 0 or value >= N_CLASSES for value in classes)
        or classes != sorted(set(classes))
    ):
        raise ValueError("direction fold artifact has invalid class metadata")
    kind = payload.get("model_kind")
    if kind == "constant":
        constant_class = payload.get("constant_class")
        if type(constant_class) is not int or constant_class not in range(N_CLASSES):
            raise ValueError("direction fold artifact has an invalid constant class")
        model: Any = ConstantModel(constant_class)
    elif kind == "lightgbm_native":
        model_text = payload.get("model_text")
        if not isinstance(model_text, str) or not model_text.strip():
            raise ValueError("direction fold artifact has an empty native model")
        model = NativeDirectionBooster(model_text, classes)
    else:
        raise ValueError("direction fold artifact has an unsupported model kind")
    return {"model": model, "classes_present": classes, "oof_fold": payload["oof_fold"]}


def train_direction_fold_model(
    bars: list[Bar],
    fold: Any,
    *,
    seed: int = SEED,
    n_estimators: int = 80,
) -> TrainedDirectionFold:
    """Fit a direction model using only the verified training rows of one OOF fold."""
    from aat_ml.fold_data import prepare_direction_fold_data

    prepared = prepare_direction_fold_data(bars, fold)
    if len(prepared.train_labels) < MIN_ROWS:
        raise ValueError(f"need at least {MIN_ROWS} fold training rows, got {len(prepared.train_labels)}")
    if type(n_estimators) is not int or n_estimators < 1:
        raise ValueError("n_estimators must be a positive integer")

    train_classes = sorted(set(int(value) for value in prepared.train_labels))
    if len(train_classes) < 2:
        model: Any = ConstantModel(train_classes[0])
        present = train_classes
    else:
        model = LGBMClassifier(
            objective="multiclass",
            n_estimators=n_estimators,
            learning_rate=0.08,
            num_leaves=15,
            min_child_samples=10,
            subsample=0.9,
            colsample_bytree=0.9,
            random_state=seed,
            n_jobs=1,
            deterministic=True,
            force_col_wise=True,
            verbose=-1,
        )
        model.fit(prepared.train_features, prepared.train_labels)
        present = [int(value) for value in model.classes_]

    metadata = {
        "fold_id": prepared.fold_id,
        "data_version": prepared.data_version,
        "training_data_start": prepared.training_data_start.isoformat(),
        "training_data_end": prepared.training_data_end.isoformat(),
        "training_label_end": prepared.training_label_end.isoformat(),
        "prediction_start": prepared.prediction_start.isoformat(),
        "prediction_end": prepared.prediction_end.isoformat(),
    }
    artifact = _serialize_direction_fold_artifact(model, present=present, metadata=metadata)
    model_ref = f"lgbm:multiclass:oof-fold:v1:{prepared.fold_id}:{prepared.data_version}"
    params: dict[str, Any] = {
        "model": "lightgbm.LGBMClassifier" if len(present) > 1 else "constant",
        "objective": "multiclass",
        "num_class": N_CLASSES,
        "n_estimators": n_estimators,
        "seed": seed,
        "features": FEATURE_COLUMNS,
        "classes": list(LABELS),
        "present_classes": [LABELS[value] for value in present],
        "n_train": len(prepared.train_labels),
        "data_version": prepared.data_version,
    }
    return TrainedDirectionFold(
        model_bytes=artifact,
        model_ref=model_ref,
        params=params,
        fold_id=prepared.fold_id,
        data_version=prepared.data_version,
        n_train=len(prepared.train_labels),
        training_data_start=prepared.training_data_start,
        training_data_end=prepared.training_data_end,
        training_label_end=prepared.training_label_end,
        prediction_start=prepared.prediction_start,
        prediction_end=prepared.prediction_end,
    )


def predict_direction_fold(
    artifact: bytes,
    prepared: Any,
) -> list[tuple[datetime, dict[str, float]]]:
    """Generate aligned, fold-scoped probabilities for the planned prediction rows."""
    data = _load_direction_fold_artifact(artifact)
    metadata = data.get("oof_fold")
    if not isinstance(metadata, dict):
        raise ValueError("direction artifact is missing OOF fold metadata")
    if metadata.get("fold_id") != prepared.fold_id or metadata.get("data_version") != prepared.data_version:
        raise ValueError("direction artifact does not match the prepared fold dataset")
    raw = _raw_full(data["model"], prepared.prediction_features)
    probabilities = raw
    results: list[tuple[datetime, dict[str, float]]] = []
    for timestamp, row in zip(prepared.prediction_timestamps, probabilities, strict=True):
        values = {label: max(0.0, float(row[index])) for index, label in enumerate(LABELS)}
        total = sum(values.values())
        if total <= 0:
            raise ValueError("direction fold model produced an empty probability distribution")
        normalised = {key: value / total for key, value in values.items()}
        results.append((timestamp, normalised))
    return results


def predict_direction(artifact: bytes, bars: list[Bar]) -> tuple[str, dict[str, float]]:
    """Calibrated (direction, {up, down, flat}) for the newest closed bar."""
    data = pickle.loads(artifact)
    model: Any = data["model"]
    calibrators: list[Any] = data["calibrators"]
    df = feature_frame(bars)
    if df.is_empty():
        raise ValueError("not enough bars for direction inference")
    df = df.drop_nulls(subset=FEATURE_COLUMNS)
    if df.is_empty():
        raise ValueError("not enough bars for direction inference")
    x = df.select(FEATURE_COLUMNS).to_numpy().astype(float)[-1:]
    raw = _raw_full(model, x)
    probs = _calibrated(raw, calibrators)[0]
    raw_probs = {label: max(0.0, float(probs[cls])) for cls, label in enumerate(LABELS)}
    total = sum(raw_probs.values())
    if total <= 0:
        raw_probs = {"down": 1 / 3, "flat": 1 / 3, "up": 1 / 3}
        total = 1.0
    rounded = {k: round(v / total, 6) for k, v in raw_probs.items()}
    residual = round(1.0 - sum(rounded.values()), 6)
    if residual:
        top = max(rounded, key=lambda k: rounded[k])
        rounded[top] = round(rounded[top] + residual, 6)
    direction = max(rounded, key=lambda k: rounded[k])
    return direction, rounded
