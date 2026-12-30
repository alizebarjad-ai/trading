# FinBERT News Sentiment

FinBERT is an optional local inference provider for news sentiment. It is not
loaded by default and does not replace the deterministic lexicon fallback.
Install the optional aat-news[finbert] extra and set AAT_FINBERT_ENABLED=true
to enable it. The model checkpoint defaults to ProsusAI/finbert.

By default, the loader is local-cache-only. Network download requires the explicit
AAT_FINBERT_ALLOW_DOWNLOAD=true setting. Inference runs on CPU and stores a
sentiment score in [-1, 1], the maximum class probability as sentiment_confidence,
and a model reference. Missing packages, an unavailable checkpoint, or inference
errors retain the deterministic/LLM result without fabricating confidence.

The confidence field is nullable for historical and lexicon-only records. It is
not a calibrated probability of a profitable trade and must not be used as a
trade-probability estimate. Model confidence and coverage are exposed separately
in the news and sentiment agent payloads.
