"""Canonical JSON and HMAC signing for RiskDecision (docs/06 §1).

The signing key lives only inside the risk kernel and the execution service.
Agents never hold it.
"""

from __future__ import annotations

import hashlib
import hmac
import json
from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from aat_core.contracts.risk import RiskDecision

SIGNATURE_PREFIX = "hmac-sha256:"
SIGNED_FIELDS_EXCLUDED = frozenset({"signature"})


def _json_default(value: Any) -> Any:
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, UUID):
        return str(value)
    raise TypeError(f"cannot canonically encode {type(value).__name__}")


def canonical_json(payload: Any) -> str:
    """Stable JSON: sorted keys, no whitespace, deterministic numbers."""
    return json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=_json_default
    )


def decision_payload(decision: RiskDecision) -> dict[str, Any]:
    data = decision.model_dump(mode="python")
    for key in SIGNED_FIELDS_EXCLUDED:
        data.pop(key, None)
    return dict(data)


def sign_payload(payload: Any, key: bytes) -> str:
    digest = hmac.new(key, canonical_json(payload).encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{SIGNATURE_PREFIX}{digest}"


def sign_decision(decision: RiskDecision, key: bytes) -> RiskDecision:
    """Return a copy of the decision carrying a valid signature."""
    signature = sign_payload(decision_payload(decision), key)
    return decision.model_copy(update={"signature": signature})


def verify_decision(decision: RiskDecision, key: bytes, *, now: datetime, max_age_s: int) -> str | None:
    """Verify signature and freshness. Returns an error code or None when valid.

    Error codes: SIGNATURE_INVALID, SIGNATURE_FORMAT, DECISION_EXPIRED.
    """
    if not decision.signature.startswith(SIGNATURE_PREFIX):
        return "SIGNATURE_FORMAT"
    expected = sign_payload(decision_payload(decision), key)
    if not hmac.compare_digest(expected, decision.signature):
        return "SIGNATURE_INVALID"
    age = (now - decision.decided_at).total_seconds()
    if age < 0 or age > max_age_s:
        return "DECISION_EXPIRED"
    return None
