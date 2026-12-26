"""Unit tests for public API bearer-token auth and role bindings (docs/03 §6)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from aat_api.auth import AuthError, decode_token, issue_token
from aat_portfolio.domain import RoleBinding

SECRET = "api-test-secret"
NOW = datetime(2026, 12, 24, 15, 0, 0, tzinfo=UTC)
SCOPE = uuid4()


def _token(bindings: tuple[RoleBinding, ...] | None = None, *, expires_at: datetime | None = None) -> str:
    return issue_token(
        SECRET,
        sub="alice",
        bindings=bindings or (RoleBinding(role="trader", scope_portfolio=SCOPE),),
        expires_at=expires_at or NOW + timedelta(minutes=15),
    )


def test_token_roundtrip_carries_roles_and_scope() -> None:
    principal = decode_token(_token(), SECRET, now=NOW)
    assert principal.sub == "alice"
    assert principal.roles == {"trader"}
    assert principal.bindings[0].scope_portfolio == SCOPE
    assert principal.has_role(frozenset({"trader", "risk_admin"})) is True
    assert principal.has_role(frozenset({"compliance"})) is False


def test_token_rejects_wrong_secret_tampering_expiry_and_unknown_roles() -> None:
    token = _token()
    with pytest.raises(AuthError) as wrong:
        decode_token(token, "other-secret", now=NOW)
    assert wrong.value.status == 401

    header, payload, signature = token.split(".")
    tampered = f"{header}.{payload[:-2]}AA.{signature}"
    with pytest.raises(AuthError):
        decode_token(tampered, SECRET, now=NOW)

    with pytest.raises(AuthError) as expired:
        decode_token(token, SECRET, now=NOW + timedelta(minutes=16))
    assert expired.value.detail == "token expired"

    with pytest.raises(AuthError):
        decode_token("not-a-token", SECRET, now=NOW)

    bad_role = issue_token(
        SECRET,
        sub="mallory",
        bindings=(RoleBinding(role="superuser", scope_portfolio=None),),
        expires_at=NOW + timedelta(minutes=5),
    )
    with pytest.raises(AuthError):
        decode_token(bad_role, SECRET, now=NOW)
