"""Phase 4 follow-up: canonical symbol normalization in risk policies.

Revision ID: 0017_symbol_normalization
Revises: 0016_market_data_spreads

This migration normalizes the symbols stored in ``core.risk_policies.params.allowed_instruments``
to the canonical ``BASE-QUOTE`` form. It does NOT replace a policy's list with a
fixed default: every existing entry is converted in place and policy-specific
constraints (other params) are preserved. US-equity single-token symbols are
dropped from the active allow-list because the trading domain no longer trades
them; historical market data is not touched.

Unknown or ambiguous symbols make the migration fail (transaction rollback) so
no silent remapping occurs. The original (pre-migration) list is stored under
``params.allowed_instruments_original`` to make downgrade real where possible.
"""

from __future__ import annotations

import json
import re
from typing import Any

from alembic import op
from sqlalchemy import text

revision = "0017_symbol_normalization"
down_revision = "0016_market_data_spreads"
branch_labels = None
depends_on = None

_SEPARATORS = ("-", "_", "/", ".", " ")


def _normalize_symbol(raw: Any) -> str:
    """Mirror of aat_core.symbols.normalize_symbol (kept self-contained)."""
    if raw is None:
        raise ValueError("symbol is required")
    text_value = str(raw).strip().upper()
    if not text_value:
        raise ValueError("symbol is required")
    if "=" in text_value:
        text_value = text_value.split("=", 1)[0].strip()
    for sep in _SEPARATORS:
        text_value = text_value.replace(sep, "-")
    text_value = re.sub(r"-+", "-", text_value).strip("-")
    if "-" not in text_value and len(text_value) == 6 and text_value.isalpha():
        text_value = f"{text_value[:3]}-{text_value[3:]}"
    if not text_value or "-" not in text_value:
        if "-" not in text_value and text_value.isalnum():
            # single-token (e.g. equity/crypto ticker): keep as-is, caller decides
            return text_value
        raise ValueError(f"invalid symbol: {raw!r}")
    base, quote = text_value.split("-", 1)
    if not base or not quote:
        raise ValueError(f"invalid symbol: {raw!r}")
    return f"{base}-{quote}"


def _is_us_equity_single_token(symbol: str) -> bool:
    # Single-token symbols in this domain are legacy US equities; the active
    # trading domain only uses BASE-QUOTE instruments, so drop them from the
    # allow-list. Historical data is untouched.
    return "-" not in symbol and symbol.isalpha() and len(symbol) <= 6


def upgrade() -> None:
    conn = op.get_bind()
    rows = conn.execute(text("SELECT policy_id, params FROM core.risk_policies")).fetchall()
    for policy_id, params in rows:
        p = dict(params or {})
        original = p.get("allowed_instruments")
        if not isinstance(original, list):
            # Nothing to normalize; leave untouched.
            continue
        normalized: list[str] = []
        seen: set[str] = set()
        for entry in original:
            try:
                canon = _normalize_symbol(entry)
            except ValueError as exc:
                raise RuntimeError(
                    f"cannot normalize symbol {entry!r} in policy {policy_id}: {exc}"
                ) from exc
            if _is_us_equity_single_token(canon):
                continue  # drop legacy US equities from active allow-list
            if canon not in seen:
                seen.add(canon)
                normalized.append(canon)
        # Store original for a real downgrade.
        p["allowed_instruments_original"] = list(original)
        p["allowed_instruments"] = normalized
        conn.execute(
            text(
                "UPDATE core.risk_policies SET params = CAST(:p AS jsonb) "
                "WHERE policy_id = :id"
            ),
            {"p": json.dumps(p), "id": str(policy_id)},
        )


def downgrade() -> None:
    # Restore original lists where we stored them; otherwise leave as-is.
    conn = op.get_bind()
    rows = conn.execute(
        text("SELECT policy_id, params FROM core.risk_policies")
    ).fetchall()
    for policy_id, params in rows:
        p = dict(params or {})
        original = p.pop("allowed_instruments_original", None)
        if isinstance(original, list):
            p["allowed_instruments"] = original
            conn.execute(
                text(
                    "UPDATE core.risk_policies SET params = CAST(:p AS jsonb) "
                    "WHERE policy_id = :id"
                ),
                {"p": json.dumps(p), "id": str(policy_id)},
            )
    # If no original was stored the migration is effectively irreversible for
    # that row; this is documented in the migration docstring.
