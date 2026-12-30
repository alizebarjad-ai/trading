"""Tests for optional local FinBERT inference without downloading a checkpoint."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from aat_news.finbert import FinBERTSentimentModel


class FakeTokenizer:
    def __call__(self, text: str, **kwargs: object) -> dict[str, str]:
        assert "positive" in text
        assert kwargs["return_tensors"] == "pt"
        assert kwargs["truncation"] is True
        return {"encoded": text}


class FakeModel:
    config = SimpleNamespace(id2label={0: "positive", 1: "negative", 2: "neutral"})

    def __init__(self, logits: list[float]) -> None:
        self.logits = logits

    def __call__(self, **kwargs: object) -> SimpleNamespace:
        assert "encoded" in kwargs
        return SimpleNamespace(logits=[self.logits])


def test_finbert_maps_three_class_logits_to_signed_score_and_confidence() -> None:
    model = FinBERTSentimentModel(
        tokenizer=FakeTokenizer(),
        model=FakeModel([3.0, 1.0, 0.0]),
    )
    result = model.score("positive headline", "positive company update")
    assert result.sentiment > 0.0
    assert result.confidence > 0.78
    assert result.model_ref == "finbert:ProsusAI/finbert:v1"


def test_finbert_neutral_logits_produce_near_zero_sentiment() -> None:
    model = FinBERTSentimentModel(
        tokenizer=FakeTokenizer(),
        model=FakeModel([1.0, 1.0, 3.0]),
    )
    result = model.score("positive headline", "")
    assert abs(result.sentiment) < 0.01
    assert result.confidence > 0.78


def test_finbert_rejects_missing_class_metadata() -> None:
    with pytest.raises(ValueError, match="id2label"):
        FinBERTSentimentModel(
            tokenizer=FakeTokenizer(),
            model=SimpleNamespace(config=SimpleNamespace(id2label=None)),
        )


def test_finbert_requires_tokenizer_and_model_as_a_pair() -> None:
    with pytest.raises(ValueError, match="supplied together"):
        FinBERTSentimentModel(tokenizer=FakeTokenizer())
