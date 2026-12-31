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
    training_data_start = df["ts"][0].to_pydatetime()
    training_data_end = df["ts"][-1].to_pydatetime()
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
