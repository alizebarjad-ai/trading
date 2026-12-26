"""Minimal HS256 bearer-token authentication and role checks for the public API.

docs/03 §6 requires OIDC + TOTP for humans and scoped RBAC. This module implements
the token verification and role/scope enforcement contract; the OIDC provider is
kept outside the app (an external IdP signs the same HS256 token in dev/paper,
and the JWT verifier is swapped in deployment). Missing secret fails closed.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from aat_portfolio.domain import RoleBinding

ALL_ROLES = frozenset({"viewer", "trader", "risk_admin", "compliance", "admin"})
HALT_ROLES = frozenset({"trader", "risk_admin", "admin"})
POLICY_ROLES = frozenset({"risk_admin"})
RELEASE_ROLES = frozenset({"risk_admin"})
INVESTOR_ROLES = frozenset({"compliance", "admin"})
LEGAL_ROLES = frozenset({"compliance"})


class AuthError(Exception):
    """Token missing, malformed, expired or signed with the wrong key."""

    def __init__(self, *, status: int, kind: str, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.kind = kind
        self.detail = detail


@dataclass(frozen=True)
class Principal:
    sub: str
    bindings: tuple[RoleBinding, ...]
    expires_at: datetime

    @property
    def roles(self) -> frozenset[str]:
        return frozenset(b.role for b in self.bindings)

    def has_role(self, allowed: frozenset[str]) -> bool:
        return bool(self.roles & allowed)


def _b64encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64decode(value: str) -> bytes:
    padding = "=" * (-len(value) % 4)
    return base64.urlsafe_b64decode(value + padding)


def _sign(secret: str, signing_input: str) -> str:
    digest = hmac.new(secret.encode("utf-8"), signing_input.encode("ascii"), hashlib.sha256).digest()
    return _b64encode(digest)


def issue_token(
    secret: str,
    *,
    sub: str,
    bindings: tuple[RoleBinding, ...],
    expires_at: datetime,
) -> str:
    """Build an HS256 token carrying the actor and its role bindings."""
    header = _b64encode(json.dumps({"alg": "HS256", "typ": "JWT"}, separators=(",", ":")).encode())
    claims: dict[str, Any] = {
        "sub": sub,
        "exp": int(expires_at.astimezone(UTC).timestamp()),
        "roles": [
            {"role": b.role, "scope_portfolio": str(b.scope_portfolio) if b.scope_portfolio else None}
            for b in bindings
        ],
    }
    payload = _b64encode(json.dumps(claims, separators=(",", ":"), sort_keys=True).encode())
    signing_input = f"{header}.{payload}"
    return f"{signing_input}.{_sign(secret, signing_input)}"


def decode_token(token: str, secret: str, *, now: datetime) -> Principal:
    parts = token.split(".")
    if len(parts) != 3:
        raise AuthError(status=401, kind="unauthorized", detail="malformed bearer token")
    header_b64, payload_b64, signature = parts
    expected = _sign(secret, f"{header_b64}.{payload_b64}")
    if not hmac.compare_digest(signature, expected):
        raise AuthError(status=401, kind="unauthorized", detail="invalid token signature")
    try:
        header = json.loads(_b64decode(header_b64))
        claims = json.loads(_b64decode(payload_b64))
    except (ValueError, json.JSONDecodeError) as exc:
        raise AuthError(status=401, kind="unauthorized", detail="malformed bearer token") from exc
    if header.get("alg") != "HS256":
        raise AuthError(status=401, kind="unauthorized", detail="unsupported token algorithm")
    exp = claims.get("exp")
    if not isinstance(exp, int):
        raise AuthError(status=401, kind="unauthorized", detail="token has no expiry")
    expires_at = datetime.fromtimestamp(exp, tz=UTC)
    if now.astimezone(UTC) >= expires_at:
        raise AuthError(status=401, kind="unauthorized", detail="token expired")
    sub = claims.get("sub")
    if not isinstance(sub, str) or not sub:
        raise AuthError(status=401, kind="unauthorized", detail="token has no subject")
    raw_roles = claims.get("roles", [])
    if not isinstance(raw_roles, list):
        raise AuthError(status=401, kind="unauthorized", detail="invalid roles claim")
    bindings: list[RoleBinding] = []
    for item in raw_roles:
        if not isinstance(item, dict):
            raise AuthError(status=401, kind="unauthorized", detail="invalid roles claim")
        role = item.get("role")
        if role not in ALL_ROLES:
            raise AuthError(status=401, kind="unauthorized", detail="unknown role in token")
        scope = item.get("scope_portfolio")
        scope_uuid: UUID | None = None
        if scope is not None:
            try:
                scope_uuid = UUID(str(scope))
            except ValueError as exc:
                raise AuthError(status=401, kind="unauthorized", detail="invalid portfolio scope") from exc
        bindings.append(RoleBinding(role=str(role), scope_portfolio=scope_uuid))
    return Principal(sub=sub, bindings=tuple(bindings), expires_at=expires_at)
