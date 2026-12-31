"""Gaussian HMM market-regime model (docs/04 §5, docs/08 Phase 2).

Features per bar: 1-bar return and 20-bar realised volatility, standardised.
States are labelled by their training statistics:
  max mean return -> bull, min mean return -> bear,
  then max mean vol -> high_volatility, min mean vol -> low_volatility,
  the remaining state -> sideways.
The fitted scaler, HMM and state->regime map are versioned (`model_ref`) and
stored in `ml.models`; live inference returns normalised probabilities.
"""

from __future__ import annotations

import json
import pickle
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import numpy as np
from aat_core.config.constants import MarketRegime
from aat_data.canonical import Bar, bars_data_version
from hmmlearn.hmm import GaussianHMM  # type: ignore[import-untyped]
from sklearn.preprocessing import StandardScaler  # type: ignore[import-untyped]

from aat_ml.features import REGIME_FEATURES, feature_frame

N_STATES = 5
SEED = 42
MIN_OBS = 100
REGIME_ORDER = (
    MarketRegime.BULL.value,
    MarketRegime.BEAR.value,
    MarketRegime.SIDEWAYS.value,
    MarketRegime.HIGH_VOLATILITY.value,
    MarketRegime.LOW_VOLATILITY.value,
)


@dataclass(frozen=True)
class TrainedRegime:
    model_bytes: bytes
    model_ref: str
    params: dict[str, Any]
    n_obs: int
    training_data_start: datetime
    training_data_end: datetime


def _clean_frame(bars: list[Bar]) -> Any:
    df = feature_frame(bars)
    if df.is_empty():
        raise ValueError("no bars")
    return df.drop_nulls(subset=REGIME_FEATURES)


def _assign_labels(means_ret: np.ndarray, means_vol: np.ndarray) -> dict[int, str]:
    n = len(means_ret)
    if n != N_STATES:
        raise ValueError(f"expected {N_STATES} states, got {n}")
    labels: dict[int, str] = {}
    remaining = set(range(n))
    bull = max(remaining, key=lambda s: float(means_ret[s]))
    labels[bull] = MarketRegime.BULL.value
    remaining.remove(bull)
    bear = min(remaining, key=lambda s: float(means_ret[s]))
    labels[bear] = MarketRegime.BEAR.value
    remaining.remove(bear)
    high_vol = max(remaining, key=lambda s: float(means_vol[s]))
    labels[high_vol] = MarketRegime.HIGH_VOLATILITY.value
    remaining.remove(high_vol)
    low_vol = min(remaining, key=lambda s: float(means_vol[s]))
    labels[low_vol] = MarketRegime.LOW_VOLATILITY.value
    remaining.remove(low_vol)
    (sideways,) = remaining
    labels[sideways] = MarketRegime.SIDEWAYS.value
    return labels


def train_regime_hmm(bars: list[Bar], *, n_states: int = N_STATES, seed: int = SEED) -> TrainedRegime:
    """Fit a Gaussian HMM on closed bars; raises ValueError when history is too short."""
    if n_states != N_STATES:
        raise ValueError(f"only {N_STATES} states are supported (one per regime label)")
    df = _clean_frame(bars)
    if len(df) < MIN_OBS:
        raise ValueError(f"need at least {MIN_OBS} observations, got {len(df)}")
    x = df.select(REGIME_FEATURES).to_numpy().astype(float)
    scaler = StandardScaler().fit(x)
    xs = scaler.transform(x)
    hmm = GaussianHMM(
        n_components=n_states,
        covariance_type="diag",
        n_iter=200,
        tol=1e-3,
        random_state=seed,
        init_params="stmc",
        params="stmc",
    )
    hmm.fit(xs)
    states = hmm.predict(xs)
    means_ret = np.array(
        [float(x[states == s, 0].mean()) if (states == s).any() else 0.0 for s in range(n_states)]
    )
    means_vol = np.array(
        [float(x[states == s, 1].mean()) if (states == s).any() else 0.0 for s in range(n_states)]
    )
    state_to_regime = _assign_labels(means_ret, means_vol)
    artifact = {"scaler": scaler, "hmm": hmm, "state_to_regime": state_to_regime}
    training_data_start = df["ts"][0]
    training_data_end = df["ts"][-1]
    model_ref = f"hmm:gaussian:{n_states}:v1:{bars_data_version(bars)[:8]}"
    params: dict[str, Any] = {
        "n_states": n_states,
        "features": REGIME_FEATURES,
        "n_obs": len(df),
        "seed": seed,
        "training_data_start": training_data_start.isoformat(),
        "training_data_end": training_data_end.isoformat(),
        "state_to_regime": {str(k): v for k, v in state_to_regime.items()},
        "means_ret": {str(s): round(float(means_ret[s]), 8) for s in range(n_states)},
        "means_vol": {str(s): round(float(means_vol[s]), 8) for s in range(n_states)},
    }
    return TrainedRegime(
        model_bytes=pickle.dumps(artifact),
        model_ref=model_ref,
        params=params,
        n_obs=len(df),
        training_data_start=training_data_start,
        training_data_end=training_data_end,
    )


@dataclass(frozen=True)
class TrainedRegimeFold:
    """One fold-scoped HMM artifact with explicit training and prediction windows."""

    model_bytes: bytes
    model_ref: str
    params: dict[str, Any]
    fold_id: str
    data_version: str
    n_obs: int
    training_data_start: datetime
    training_data_end: datetime
    training_label_end: datetime
    prediction_start: datetime
    prediction_end: datetime


class _PortableScaler:
    def __init__(self, mean: np.ndarray, scale: np.ndarray) -> None:
        self.mean_: np.ndarray = mean
        self.scale_: np.ndarray = scale

    def transform(self, values: np.ndarray) -> np.ndarray:
        return np.asarray((values - self.mean_) / self.scale_, dtype=float)


class _PortableGaussianHMM:
    """Minimal Gaussian-diagonal HMM view needed by the causal forward filter."""

    def __init__(
        self, startprob: np.ndarray, transmat: np.ndarray, means: np.ndarray, variances: np.ndarray
    ) -> None:
        self.startprob_: np.ndarray = startprob
        self.transmat_: np.ndarray = transmat
        self.means_: np.ndarray = means
        self.variances: np.ndarray = variances

    def _compute_log_likelihood(self, observations: np.ndarray) -> np.ndarray:
        diff: np.ndarray = observations[:, None, :] - self.means_[None, :, :]
        log_likelihood: np.ndarray = -0.5 * (
            self.means_.shape[1] * np.log(2.0 * np.pi)
            + np.log(self.variances).sum(axis=1)[None, :]
            + (diff**2 / self.variances[None, :, :]).sum(axis=2)
        )
        return np.asarray(log_likelihood, dtype=float)


def _serialize_regime_fold_artifact(
    *,
    scaler: Any,
    hmm: Any,
    state_to_regime: dict[int, str],
    metadata: dict[str, Any],
) -> bytes:
    covars = np.asarray(hmm.covars_, dtype=float)
    variances = np.diagonal(covars, axis1=1, axis2=2) if covars.ndim == 3 else covars
    payload = {
        "format": "aat-regime-fold",
        "version": 1,
        "scaler_mean": np.asarray(scaler.mean_, dtype=float).tolist(),
        "scaler_scale": np.asarray(scaler.scale_, dtype=float).tolist(),
        "startprob": np.asarray(hmm.startprob_, dtype=float).tolist(),
        "transmat": np.asarray(hmm.transmat_, dtype=float).tolist(),
        "means": np.asarray(hmm.means_, dtype=float).tolist(),
        "variances": variances.tolist(),
        "state_to_regime": {str(key): value for key, value in state_to_regime.items()},
        "oof_fold": metadata,
    }
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


def _load_regime_fold_artifact(artifact: bytes) -> dict[str, Any]:
    try:
        payload = json.loads(artifact)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("regime fold artifact is not valid portable JSON") from exc
    if (
        not isinstance(payload, dict)
        or payload.get("format") != "aat-regime-fold"
        or payload.get("version") != 1
        or not isinstance(payload.get("oof_fold"), dict)
        or not isinstance(payload.get("state_to_regime"), dict)
    ):
        raise ValueError("unsupported regime fold artifact format")
    try:
        mean = np.asarray(payload["scaler_mean"], dtype=float)
        scale = np.asarray(payload["scaler_scale"], dtype=float)
        startprob = np.asarray(payload["startprob"], dtype=float)
        transmat = np.asarray(payload["transmat"], dtype=float)
        means = np.asarray(payload["means"], dtype=float)
        variances = np.asarray(payload["variances"], dtype=float)
        state_to_regime = {int(key): str(value) for key, value in payload["state_to_regime"].items()}
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("regime fold artifact contains invalid numeric parameters") from exc
    n_states = len(startprob)
    n_features = len(mean)
    if (
        n_states != N_STATES
        or n_features != len(REGIME_FEATURES)
        or scale.shape != mean.shape
        or transmat.shape != (n_states, n_states)
        or means.shape != (n_states, n_features)
        or variances.shape != (n_states, n_features)
        or set(state_to_regime) != set(range(n_states))
        or set(state_to_regime.values()) != set(REGIME_ORDER)
        or not all(np.isfinite(array).all() for array in (mean, scale, startprob, transmat, means, variances))
        or np.any(scale <= 0)
        or np.any(variances <= 0)
        or np.any(startprob < 0)
        or np.any(transmat < 0)
    ):
        raise ValueError("regime fold artifact parameters failed shape or numeric validation")
    if abs(float(startprob.sum()) - 1.0) > 1e-5 or not np.allclose(transmat.sum(axis=1), 1.0, atol=1e-5):
        raise ValueError("regime fold artifact probabilities are not normalized")
    return {
        "scaler": _PortableScaler(mean, scale),
        "hmm": _PortableGaussianHMM(startprob, transmat, means, variances),
        "state_to_regime": state_to_regime,
        "oof_fold": payload["oof_fold"],
    }


def train_regime_fold_model(
    bars: list[Bar],
    fold: Any,
    *,
    n_states: int = N_STATES,
    seed: int = SEED,
) -> TrainedRegimeFold:
    """Fit the HMM and scaler only on the verified training partition of one fold."""
    from aat_ml.fold_data import prepare_regime_fold_data

    if n_states != N_STATES:
        raise ValueError(f"only {N_STATES} states are supported (one per regime label)")
    prepared = prepare_regime_fold_data(bars, fold)
    if len(prepared.train_features) < MIN_OBS:
        raise ValueError(f"need at least {MIN_OBS} fold observations, got {len(prepared.train_features)}")

    scaler = StandardScaler().fit(prepared.train_features)
    train_scaled = scaler.transform(prepared.train_features)
    hmm = GaussianHMM(
        n_components=n_states,
        covariance_type="diag",
        n_iter=200,
        tol=1e-3,
        random_state=seed,
        init_params="stmc",
        params="stmc",
    )
    hmm.fit(train_scaled)
    states = hmm.predict(train_scaled)
    means_ret = np.array(
        [
            float(prepared.train_features[states == state, 0].mean()) if (states == state).any() else 0.0
            for state in range(n_states)
        ]
    )
    means_vol = np.array(
        [
            float(prepared.train_features[states == state, 1].mean()) if (states == state).any() else 0.0
            for state in range(n_states)
        ]
    )
    state_to_regime = _assign_labels(means_ret, means_vol)
    metadata = {
        "fold_id": prepared.fold_id,
        "data_version": prepared.data_version,
        "training_data_start": prepared.training_data_start.isoformat(),
        "training_data_end": prepared.training_data_end.isoformat(),
        "training_label_end": prepared.training_label_end.isoformat(),
        "prediction_start": prepared.prediction_start.isoformat(),
        "prediction_end": prepared.prediction_end.isoformat(),
    }
    artifact = _serialize_regime_fold_artifact(
        scaler=scaler,
        hmm=hmm,
        state_to_regime=state_to_regime,
        metadata=metadata,
    )
    model_ref = f"hmm:gaussian:oof-fold:v1:{prepared.fold_id}:{prepared.data_version}"
    params: dict[str, Any] = {
        "n_states": n_states,
        "features": REGIME_FEATURES,
        "n_obs": len(prepared.train_features),
        "seed": seed,
        "state_to_regime": {str(key): value for key, value in state_to_regime.items()},
        "means_ret": {str(state): round(float(means_ret[state]), 8) for state in range(n_states)},
        "means_vol": {str(state): round(float(means_vol[state]), 8) for state in range(n_states)},
        "data_version": prepared.data_version,
    }
    return TrainedRegimeFold(
        model_bytes=artifact,
        model_ref=model_ref,
        params=params,
        fold_id=prepared.fold_id,
        data_version=prepared.data_version,
        n_obs=len(prepared.train_features),
        training_data_start=prepared.training_data_start,
        training_data_end=prepared.training_data_end,
        training_label_end=prepared.training_label_end,
        prediction_start=prepared.prediction_start,
        prediction_end=prepared.prediction_end,
    )


def _causal_hmm_filter(hmm: Any, observations: np.ndarray) -> np.ndarray:
    """Forward-only HMM state probabilities; unlike predict_proba, no future smoothing."""
    if observations.ndim != 2 or len(observations) == 0:
        raise ValueError("HMM filter requires a non-empty two-dimensional sequence")
    log_emissions = np.asarray(hmm._compute_log_likelihood(observations), dtype=float)
    start = np.clip(np.asarray(hmm.startprob_, dtype=float), 1e-300, 1.0)
    transition = np.clip(np.asarray(hmm.transmat_, dtype=float), 1e-300, 1.0)
    log_start = np.log(start)
    log_transition = np.log(transition)
    posterior = np.empty((len(observations), len(start)), dtype=float)

    log_alpha = log_start + log_emissions[0]
    normalizer = np.logaddexp.reduce(log_alpha)
    if not np.isfinite(normalizer):
        raise ValueError("HMM initial state likelihood is not finite")
    log_alpha -= normalizer
    posterior[0] = np.exp(log_alpha)

    for index in range(1, len(observations)):
        predicted = np.array(
            [np.logaddexp.reduce(log_alpha + log_transition[:, state]) for state in range(len(start))]
        )
        log_alpha = predicted + log_emissions[index]
        normalizer = np.logaddexp.reduce(log_alpha)
        if not np.isfinite(normalizer):
            raise ValueError(f"HMM state likelihood is not finite at observation {index}")
        log_alpha -= normalizer
        posterior[index] = np.exp(log_alpha)
    return posterior


def predict_regime_fold(
    artifact: bytes,
    prepared: Any,
) -> list[tuple[datetime, dict[str, float]]]:
    """Produce causal, timestamp-aligned regime probabilities for one OOF window."""
    data = _load_regime_fold_artifact(artifact)
    metadata = data.get("oof_fold")
    if not isinstance(metadata, dict):
        raise ValueError("regime artifact is missing OOF fold metadata")
    if metadata.get("fold_id") != prepared.fold_id or metadata.get("data_version") != prepared.data_version:
        raise ValueError("regime artifact does not match the prepared fold dataset")

    scaler: Any = data["scaler"]
    hmm: Any = data["hmm"]
    state_to_regime = {int(key): str(value) for key, value in data["state_to_regime"].items()}
    sequence = np.concatenate(
        (prepared.train_features, prepared.filter_context_features, prepared.prediction_features),
        axis=0,
    )
    filtered = _causal_hmm_filter(hmm, scaler.transform(sequence))
    prediction_offset = len(prepared.train_features) + len(prepared.filter_context_features)
    prediction_states = filtered[prediction_offset:]
    results: list[tuple[datetime, dict[str, float]]] = []
    for timestamp, state_probabilities in zip(
        prepared.prediction_timestamps,
        prediction_states,
        strict=True,
    ):
        raw = {regime: 0.0 for regime in REGIME_ORDER}
        for state, probability in enumerate(state_probabilities):
            regime = state_to_regime.get(state)
            if regime not in raw:
                raise ValueError(f"regime artifact contains an unsupported state label: {regime}")
            raw[regime] += float(probability)
        results.append((timestamp, _normalise(raw)))
    return results


def _normalise(raw: dict[str, float]) -> dict[str, float]:
    total = sum(raw.values())
    if total <= 0:
        uniform = round(1.0 / len(REGIME_ORDER), 6)
        out = {k: uniform for k in REGIME_ORDER}
        out[REGIME_ORDER[0]] = round(out[REGIME_ORDER[0]] + (1.0 - sum(out.values())), 6)
        return out
    probs = {k: raw.get(k, 0.0) / total for k in REGIME_ORDER}
    rounded = {k: round(v, 6) for k, v in probs.items()}
    residual = round(1.0 - sum(rounded.values()), 6)
    if residual:
        top = max(rounded, key=lambda k: rounded[k])
        rounded[top] = round(rounded[top] + residual, 6)
    return rounded


def predict_regime(artifact: bytes, bars: list[Bar]) -> tuple[str, dict[str, float]]:
    """Return (most likely regime, probabilities for all five regimes) for the newest bar."""
    data = pickle.loads(artifact)
    scaler: Any = data["scaler"]
    hmm: Any = data["hmm"]
    state_to_regime: dict[int, str] = {int(k): str(v) for k, v in data["state_to_regime"].items()}
    df = _clean_frame(bars)
    if len(df) < 20:
        raise ValueError("not enough bars for regime inference")
    x = df.select(REGIME_FEATURES).to_numpy().astype(float)
    probs = hmm.predict_proba(scaler.transform(x))[-1]
    raw: dict[str, float] = {r: 0.0 for r in REGIME_ORDER}
    for state, p in enumerate(probs):
        raw[state_to_regime[state]] = raw.get(state_to_regime[state], 0.0) + float(p)
    normalised = _normalise(raw)
    regime = max(REGIME_ORDER, key=lambda r: normalised[r])
    return regime, normalised
