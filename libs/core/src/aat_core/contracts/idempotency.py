"""Deterministic idempotency keys (docs/README.md, docs/03 §4)."""

from __future__ import annotations

import hashlib
from datetime import datetime
from uuid import UUID

from aat_core.config.constants import IntentType, OrderSide
from aat_core.contracts.common import require_utc


def _sha256(parts: list[str]) -> str:
    joined = ":".join(parts)
    return hashlib.sha256(joined.encode("utf-8")).hexdigest()


def decision_idempotency_key(
    *,
    strategy_id: UUID,
    strategy_version: int,
    instrument_id: UUID,
    signal_bar_ts: datetime,
    side: OrderSide,
    intent_type: IntentType = IntentType.ENTRY,
) -> str:
    """One entry decision per (strategy, version, instrument, bar, side).

    Exit/reduce intents carry their type so they never collide with entries.
    """
    ts = require_utc(signal_bar_ts).strftime("%Y-%m-%dT%H:%M:%SZ")
    parts = [
        str(strategy_id),
        str(strategy_version),
        str(instrument_id),
        ts,
        side.value,
    ]
    if intent_type is not IntentType.ENTRY:
        parts.append(intent_type.value)
    return _sha256(parts)


def protective_order_key(decision_key: str, kind: str) -> str:
    """Derived keys for protective stop / take-profit orders (docs/05 §1)."""
    if kind not in {"sl", "tp"}:
        raise ValueError("protective kind must be 'sl' or 'tp'")
    return f"{decision_key}:{kind}"
