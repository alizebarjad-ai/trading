"""Database-backed, transactional idempotency claims for the Signal Coordinator.

The Signal Coordinator accepts injectable ``claim``/``release`` callables. This
module provides a factory that builds those callables on top of the
``trading.idempotency_claims`` table created by migration 0018, so duplicate
signals are blocked across workers and across process restarts.
"""

from __future__ import annotations

from collections.abc import Callable

from sqlalchemy import Engine, text


def make_db_idempotency_claim(engine: Engine) -> tuple[Callable[[str], bool], Callable[[str], None]]:
    """Return ``(claim, release)`` callables backed by the database.

    ``claim(key)`` returns ``True`` only when the key was not already active.
    ``release(key)`` marks the claim as released so it can be re-claimed.
    """

    def claim(key: str) -> bool:
        with engine.begin() as conn:
            res = conn.execute(
                text(
                    "INSERT INTO trading.idempotency_claims (claim_key) "
                    "VALUES (:k) ON CONFLICT (claim_key) DO NOTHING"
                ),
                {"k": key},
            )
            if (res.rowcount or 0) > 0:
                return True
            # Key exists: re-claim only if previously released.
            res2 = conn.execute(
                text(
                    "UPDATE trading.idempotency_claims "
                    "SET released = FALSE, claimed_at = now() "
                    "WHERE claim_key = :k AND released = TRUE"
                ),
                {"k": key},
            )
            return (res2.rowcount or 0) > 0

    def release(key: str) -> None:
        with engine.begin() as conn:
            conn.execute(
                text("UPDATE trading.idempotency_claims SET released = TRUE WHERE claim_key = :k"),
                {"k": key},
            )

    return claim, release
