"""Thin client for the internal Execution service (docs/03 §4, §2.7).

The public API never touches venue adapters directly; cancel and flatten are
delegated to the Execution service over its internal HTTP API.
"""

from __future__ import annotations

from typing import Any, Protocol
from uuid import UUID

import httpx


class ExecutionClient(Protocol):
    def cancel_order(self, order_id: UUID, *, actor: str) -> dict[str, Any]: ...

    def flatten_position(self, position_id: UUID, *, actor: str) -> dict[str, Any]: ...


class HttpExecutionClient:
    def __init__(self, base_url: str, token: str | None = None, timeout: float = 10.0) -> None:
        self._base_url = base_url.rstrip("/")
        self._token = token
        self._timeout = timeout

    def _headers(self) -> dict[str, str]:
        headers: dict[str, str] = {}
        if self._token:
            headers["X-Service-Token"] = self._token
        return headers

    def cancel_order(self, order_id: UUID, *, actor: str) -> dict[str, Any]:
        with httpx.Client(timeout=self._timeout) as client:
            response = client.post(
                f"{self._base_url}/internal/execution/orders/{order_id}/cancel",
                headers={**self._headers(), "X-Actor": actor},
            )
        response.raise_for_status()
        data: dict[str, Any] = response.json()
        return data

    def flatten_position(self, position_id: UUID, *, actor: str) -> dict[str, Any]:
        with httpx.Client(timeout=self._timeout) as client:
            response = client.post(
                f"{self._base_url}/internal/execution/positions/{position_id}/flatten",
                headers={**self._headers(), "X-Actor": actor},
            )
        response.raise_for_status()
        data: dict[str, Any] = response.json()
        return data


class UnconfiguredExecutionClient:
    def cancel_order(self, order_id: UUID, *, actor: str) -> dict[str, Any]:
        del order_id, actor
        raise RuntimeError("execution service is not configured")

    def flatten_position(self, position_id: UUID, *, actor: str) -> dict[str, Any]:
        del position_id, actor
        raise RuntimeError("execution service is not configured")
