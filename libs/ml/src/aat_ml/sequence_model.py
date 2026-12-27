"""Sequence model for price direction: causal recurrent (LSTM-style) predictor.

Uses only numpy (no torch dependency) to stay aligned with the offline-first,
lightweight design. The model consumes a window of feature vectors and produces
a 3-class probability distribution (down/flat/up).

Architecture: single-layer recurrent with tanh hidden state, linear output,
softmax. Trained with mini-batch SGD on cross-entropy loss.
"""

from __future__ import annotations

import pickle
from dataclasses import dataclass
from typing import Any

import numpy as np

N_CLASSES = 3
SEED = 42


@dataclass(frozen=True)
class TrainedSequenceModel:
    model_bytes: bytes
    model_ref: str
    params: dict[str, Any]
    metrics: dict[str, Any]
    n_train: int
    n_test: int


class SimpleRecurrentModel:
    """Minimal recurrent model: h_t = tanh(W_hh @ h_{t-1} + W_xh @ x_t + b_h)
    output = softmax(W_ho @ h_t + b_o)"""

    def __init__(self, input_dim: int, hidden_dim: int = 16, seed: int = SEED) -> None:
        rng = np.random.default_rng(seed)
        scale = 0.1
        self.W_xh = rng.normal(0, scale, (hidden_dim, input_dim))
        self.W_hh = rng.normal(0, scale, (hidden_dim, hidden_dim))
        self.b_h = np.zeros(hidden_dim)
        self.W_ho = rng.normal(0, scale, (N_CLASSES, hidden_dim))
        self.b_o = np.zeros(N_CLASSES)
        self.hidden_dim = hidden_dim
        self.input_dim = input_dim

    def _forward(self, x_seq: np.ndarray) -> tuple[np.ndarray, list[np.ndarray]]:
        """Forward pass over a sequence. Returns (probs, hidden_states)."""
        h = np.zeros(self.hidden_dim)
        hidden_states: list[np.ndarray] = []
        for t in range(len(x_seq)):
            h = np.tanh(self.W_xh @ x_seq[t] + self.W_hh @ h + self.b_h)
            hidden_states.append(h.copy())
        logits = self.W_ho @ h + self.b_o
        # softmax
        logits = logits - np.max(logits)
        exp_l = np.exp(logits)
        probs = exp_l / exp_l.sum()
        return probs, hidden_states

    def predict_proba(self, x_seq: np.ndarray) -> np.ndarray:
        probs, _ = self._forward(x_seq)
        return probs

    def predict(self, x: np.ndarray) -> int:
        # x: (seq_len, input_dim) or (batch, seq_len, input_dim)
        if x.ndim == 2:
            probs = self.predict_proba(x)
            return int(np.argmax(probs))
        # batch
        out = np.zeros((x.shape[0], N_CLASSES))
        for i in range(x.shape[0]):
            out[i] = self.predict_proba(x[i])
        return out  # type: ignore[return-value]


def _make_sequences(
    features: np.ndarray, labels: np.ndarray, seq_len: int
) -> tuple[np.ndarray, np.ndarray]:
    """Create sliding windows of length seq_len."""
    n = len(features)
    if n < seq_len + 1:
        return np.array([]), np.array([])
    xs: list[np.ndarray] = []
    ys: list[int] = []
    for i in range(seq_len, n):
        xs.append(features[i - seq_len : i])
        ys.append(int(labels[i]))
    return np.array(xs), np.array(ys)


def train_sequence_model(
    features: np.ndarray,
    labels: np.ndarray,
    *,
    seq_len: int = 10,
    hidden_dim: int = 16,
    epochs: int = 50,
    lr: float = 0.01,
    seed: int = SEED,
    test_frac: float = 0.2,
) -> TrainedSequenceModel:
    """Train a simple recurrent model on feature sequences."""
    n = len(features)
    if n < 50:
        raise ValueError(f"need at least 50 samples, got {n}")
    # Chronological split
    split = int(n * (1 - test_frac))
    x_train_raw, y_train_raw = features[:split], labels[:split]
    x_test_raw, y_test_raw = features[split:], labels[split:]

    x_train, y_train = _make_sequences(x_train_raw, y_train_raw, seq_len)
    x_test, y_test = _make_sequences(x_test_raw, y_test_raw, seq_len)

    if len(x_train) < 10:
        raise ValueError("not enough training sequences")

    input_dim = features.shape[1]
    model = SimpleRecurrentModel(input_dim, hidden_dim, seed)

    # Standardize
    mean = x_train.reshape(-1, input_dim).mean(axis=0)
    std = x_train.reshape(-1, input_dim).std(axis=0) + 1e-8
    x_train_norm = (x_train - mean) / std
    x_test_norm = (x_test - mean) / std if len(x_test) > 0 else x_test

    # Training loop (SGD)
    rng = np.random.default_rng(seed)
    for _epoch in range(epochs):
        indices = rng.permutation(len(x_train))
        for idx in indices:
            x_seq = x_train_norm[idx]
            y_true = y_train[idx]
            probs, hidden_states = model._forward(x_seq)
            # Gradient of cross-entropy w.r.t. logits
            grad_logits = probs.copy()
            grad_logits[y_true] -= 1.0
            # Update output weights
            h_last = hidden_states[-1]
            model.W_ho -= lr * np.outer(grad_logits, h_last)
            model.b_o -= lr * grad_logits
            # Simple hidden update (approximate)
            # Gradient through tanh: (1 - h^2) * W_ho^T @ grad_logits
            grad_h = (1 - h_last**2) * (model.W_ho.T @ grad_logits)
            # Update input->hidden and hidden->hidden (simplified BPTT, last step only)
            if len(x_seq) > 0:
                x_last = x_seq[-1]
                model.W_xh -= lr * np.outer(grad_h, x_last) * 0.1
                model.b_h -= lr * grad_h * 0.1

    # Evaluate
    train_preds = np.array([model.predict(x_train_norm[i]) for i in range(len(x_train_norm))])
    train_acc = float((train_preds == y_train).mean()) if len(y_train) > 0 else 0.0

    test_acc = 0.0
    test_preds_list: list[int] = []
    if len(x_test) > 0:
        test_preds_list = [model.predict(x_test_norm[i]) for i in range(len(x_test_norm))]
        test_preds = np.array(test_preds_list)
        test_acc = float((test_preds == y_test).mean())

    params: dict[str, Any] = {
        "model": "simple_recurrent",
        "input_dim": input_dim,
        "hidden_dim": hidden_dim,
        "seq_len": seq_len,
        "epochs": epochs,
        "lr": lr,
        "seed": seed,
        "n_train_seq": len(x_train),
        "n_test_seq": len(x_test),
    }
    metrics: dict[str, Any] = {
        "train_accuracy": round(train_acc, 6),
        "test_accuracy": round(test_acc, 6),
    }
    model_ref = f"seq_recurrent:v1:{len(features)}"
    artifact = {
        "model": model,
        "mean": mean,
        "std": std,
        "seq_len": seq_len,
        "input_dim": input_dim,
    }
    return TrainedSequenceModel(
        model_bytes=pickle.dumps(artifact),
        model_ref=model_ref,
        params=params,
        metrics=metrics,
        n_train=len(x_train),
        n_test=len(x_test),
    )


def predict_sequence(model_bytes: bytes, features: np.ndarray) -> tuple[int, np.ndarray]:
    """Predict class and probabilities for a feature sequence."""
    data = pickle.loads(model_bytes)
    model: SimpleRecurrentModel = data["model"]
    mean: np.ndarray = data["mean"]
    std: np.ndarray = data["std"]
    seq_len: int = data["seq_len"]
    if len(features) < seq_len:
        raise ValueError(f"need at least {seq_len} feature rows")
    x = features[-seq_len:]
    x_norm = (x - mean) / std
    probs = model.predict_proba(x_norm)
    return int(np.argmax(probs)), probs