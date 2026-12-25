"""Secret resolution. Values are referenced by ref, never stored in DB or contracts.

Production uses a Vault provider (added when the deployment target is fixed).
The env provider exists for local development only and is refused when AAT_ENV=live.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from typing import Protocol

from aat_core.errors import SecretAccessDenied, SecretNotFound

_REF_RE = re.compile(r"^vault://(?P<path>[a-z0-9][a-z0-9/_-]{1,120})$")


class SecretProvider(Protocol):
    def resolve(self, ref: str) -> str: ...


@dataclass(frozen=True)
class EnvSecretProvider:
    """Dev-only provider: vault://aat/dev/foo_bar -> env AAT_SECRET_FOO_BAR."""

    environment: str = "dev"
    prefix: str = "AAT_SECRET_"

    def resolve(self, ref: str) -> str:
        if self.environment == "live":
            raise SecretAccessDenied("env secret provider is disabled in live")
        match = _REF_RE.match(ref)
        if not match:
            raise SecretNotFound(f"invalid secret ref: {ref!r}")
        name = match.group("path").rsplit("/", 1)[-1].upper().replace("-", "_")
        value = os.environ.get(f"{self.prefix}{name}")
        if value is None:
            raise SecretNotFound(f"secret {ref!r} is not set (env {self.prefix}{name})")
        return value


def redact(value: str, keep: int = 4) -> str:
    """Mask a secret for logs. Short values are fully masked."""
    if len(value) <= keep * 2:
        return "***"
    return f"{value[:keep]}…[{len(value)} chars]…"


class SecretBox:
    """Holds resolved values in memory and refuses to print them."""

    def __init__(self, provider: SecretProvider, allowed_prefixes: tuple[str, ...]) -> None:
        self._provider = provider
        self._allowed = allowed_prefixes

    def get(self, ref: str) -> str:
        if not any(ref.startswith(p) for p in self._allowed):
            raise SecretAccessDenied(f"ref {ref!r} outside allowed scope {self._allowed}")
        return self._provider.resolve(ref)

    def __repr__(self) -> str:
        return f"SecretBox(allowed={self._allowed!r})"
