"""Errors raised by the execution engine."""

from __future__ import annotations


class ExecutionError(Exception):
    """Request was rejected before or during execution; carries an HTTP-ish status and code."""

    def __init__(self, code: str, detail: str, *, status: int = 422) -> None:
        super().__init__(detail)
        self.code = code
        self.detail = detail
        self.status = status


class StaleTransition(ValueError):
    """Optimistic-locking update matched no row: duplicate or stale order event."""
