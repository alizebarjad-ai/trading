"""Secret resolution and redaction tests (docs/01 §5, docs/11.1)."""

from __future__ import annotations

import pytest
from aat_core.errors import SecretAccessDenied, SecretNotFound
from aat_core.secrets.provider import EnvSecretProvider, SecretBox, redact


def test_env_provider_resolves_dev_ref(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AAT_SECRET_BROKER_KEY", "super-secret-value")
    provider = EnvSecretProvider(environment="dev")
    assert provider.resolve("vault://aat/dev/broker_key") == "super-secret-value"


def test_env_provider_never_works_in_live(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AAT_SECRET_BROKER_KEY", "super-secret-value")
    with pytest.raises(SecretAccessDenied):
        EnvSecretProvider(environment="live").resolve("vault://aat/live/broker_key")


def test_missing_secret_and_bad_ref(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("AAT_SECRET_NOPE", raising=False)
    provider = EnvSecretProvider()
    with pytest.raises(SecretNotFound):
        provider.resolve("vault://aat/dev/nope")
    with pytest.raises(SecretNotFound):
        provider.resolve("plain-text-ref")


def test_secret_box_scope(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AAT_SECRET_BROKER_KEY", "super-secret-value")
    monkeypatch.setenv("AAT_SECRET_OTHER", "x-value-123456")
    box = SecretBox(EnvSecretProvider(), allowed_prefixes=("vault://aat/dev/broker_",))
    assert box.get("vault://aat/dev/broker_key") == "super-secret-value"
    with pytest.raises(SecretAccessDenied):
        box.get("vault://aat/dev/other")


def test_redact_hides_secret() -> None:
    masked = redact("super-secret-value")
    assert "super-secret-value" not in masked
    assert redact("abc") == "***"
