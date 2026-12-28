"""Canonical symbol normalization for the trading domain.

A single source of truth for turning broker/venue/data-provider symbol strings
into the canonical form used across data storage, risk policy, strategy lab,
backtest and execution. The canonical form is ``BASE-QUOTE`` (uppercase, single
hyphen), e.g. ``EUR-USD``. Broker-specific names (``EUR_USD``, ``EURUSD``,
``EUR/USD``) are aliases and must never leak into persisted policy or intent
data without normalization.
"""

from __future__ import annotations

import re

# Separator characters that may appear between base and quote.
_SEPARATORS = ("-", "_", "/", ".", " ")


def normalize_symbol(raw: str | None) -> str:
    """Return the canonical ``BASE-QUOTE`` form of a symbol.

    Raises ``ValueError`` for empty/invalid input. Never silently maps an
    unknown symbol to a different one.
    """
    if raw is None:
        raise ValueError("symbol is required")
    text = str(raw).strip().upper()
    if not text:
        raise ValueError("symbol is required")
    # Strip a trailing venue suffix sometimes embedded by providers, e.g.
    # "EURUSD=X" -> "EURUSD". Keep only leading alphanumerics + separators.
    # Split off any '=' suffix.
    if "=" in text:
        text = text.split("=", 1)[0].strip()
    # Replace any separator run with a single hyphen.
    for sep in _SEPARATORS:
        text = text.replace(sep, "-")
    # Collapse multiple hyphens.
    text = re.sub(r"-+", "-", text).strip("-")
    # If no separator present but length is 6 (FX pair) or 6+ (crypto equity
    # tickers are single tokens), split only when it looks like a 3+3 FX pair.
    if "-" not in text and len(text) == 6 and text.isalpha():
        text = f"{text[:3]}-{text[3:]}"
    if not text or "-" not in text:
        # Single-token symbols (equities, crypto tickers like BTC) are allowed
        # as-is only if they contain no separator ambiguity. Keep as canonical
        # single token.
        if "-" not in text and text.isalnum():
            return text
        raise ValueError(f"invalid symbol: {raw!r}")
    base, quote = text.split("-", 1)
    if not base or not quote:
        raise ValueError(f"invalid symbol: {raw!r}")
    return f"{base}-{quote}"


def symbol_aliases(canonical: str) -> frozenset[str]:
    """All accepted alias spellings for a canonical symbol."""
    c = normalize_symbol(canonical)
    if "-" in c:
        base, quote = c.split("-", 1)
        compact = f"{base}{quote}"
        return frozenset({c, compact, f"{base}_{quote}", f"{base}/{quote}", f"{base} {quote}"})
    return frozenset({c})


def is_canonical(symbol: str) -> bool:
    try:
        return normalize_symbol(symbol) == symbol
    except ValueError:
        return False
