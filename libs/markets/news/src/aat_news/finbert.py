"""Optional local FinBERT sentiment inference; no model download unless explicitly allowed."""

from __future__ import annotations

import math
import os
from importlib import import_module
from collections.abc import Callable
from contextlib import nullcontext
from dataclasses import dataclass
from typing import Any

DEFAULT_MODEL = "ProsusAI/finbert"


@dataclass(frozen=True)
class FinBERTResult:
    sentiment: float
    confidence: float
    model_ref: str


class FinBERTSentimentModel:
    """CPU inference wrapper for a cached FinBERT checkpoint."""

    def __init__(
        self,
        *,
        model_name: str = DEFAULT_MODEL,
        allow_download: bool = False,
        max_length: int = 512,
        tokenizer: Any | None = None,
        model: Any | None = None,
        inference_context: Callable[[], Any] | None = None,
        id2label: dict[Any, str] | None = None,
    ) -> None:
        if not 32 <= max_length <= 512:
            raise ValueError("max_length must be between 32 and 512")
        if (tokenizer is None) != (model is None):
            raise ValueError("tokenizer and model must be supplied together")
        self.model_name = model_name
        self.max_length = max_length
        self._inference_context = inference_context or nullcontext
        if tokenizer is None or model is None:
            try:
                torch = import_module("torch")
                transformers = import_module("transformers")
            except ImportError as exc:
                raise RuntimeError("FinBERT requires the optional aat-news[finbert] dependencies") from exc
            tokenizer = transformers.AutoTokenizer.from_pretrained(
                model_name,
                local_files_only=not allow_download,
            )
            model = transformers.AutoModelForSequenceClassification.from_pretrained(
                model_name,
                local_files_only=not allow_download,
            )
            model.to("cpu")
            model.eval()
            self._inference_context = torch.inference_mode
        self._tokenizer = tokenizer
        self._model = model
        raw_labels = id2label or getattr(getattr(model, "config", None), "id2label", None)
        if not isinstance(raw_labels, dict):
            raise ValueError("FinBERT checkpoint must expose id2label metadata")
        self._labels = {str(label).strip().lower(): int(index) for index, label in raw_labels.items()}
        if not {"positive", "negative", "neutral"}.issubset(self._labels):
            raise ValueError("FinBERT id2label must define positive, negative and neutral classes")

    def score(self, title: str, body: str) -> FinBERTResult:
        text = f"{title.strip()} {body.strip()}".strip()
        if not text:
            return FinBERTResult(sentiment=0.0, confidence=0.0, model_ref=self.model_ref)
        encoded = self._tokenizer(
            text,
            return_tensors="pt",
            truncation=True,
            max_length=self.max_length,
        )
        with self._inference_context():
            output = self._model(**encoded)
        logits = output.logits[0]
        if hasattr(logits, "detach"):
            logits = logits.detach().cpu().tolist()
        elif hasattr(logits, "tolist"):
            logits = logits.tolist()
        values = [float(value) for value in logits]
        if len(values) != len(self._labels) or not all(math.isfinite(value) for value in values):
            raise ValueError("FinBERT returned invalid class logits")
        maximum = max(values)
        exponentials = [math.exp(value - maximum) for value in values]
        denominator = sum(exponentials)
        probabilities = [value / denominator for value in exponentials]
        positive = probabilities[self._labels["positive"]]
        negative = probabilities[self._labels["negative"]]
        confidence = max(probabilities)
        return FinBERTResult(
            sentiment=round(max(-1.0, min(1.0, positive - negative)), 6),
            confidence=round(confidence, 6),
            model_ref=self.model_ref,
        )

    @property
    def model_ref(self) -> str:
        return f"finbert:{self.model_name}:v1"


def load_finbert_from_environment() -> FinBERTSentimentModel | None:
    enabled = os.environ.get("AAT_FINBERT_ENABLED", "").strip().lower() in {"1", "true", "yes"}
    if not enabled:
        return None
    return FinBERTSentimentModel(
        model_name=os.environ.get("AAT_FINBERT_MODEL", DEFAULT_MODEL),
        allow_download=os.environ.get("AAT_FINBERT_ALLOW_DOWNLOAD", "").strip().lower()
        in {"1", "true", "yes"},
    )
