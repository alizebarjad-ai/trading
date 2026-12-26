"""Execution service settings from the environment (docs/03 §4, §6)."""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    aat_env: Literal["dev", "paper", "live"] = Field(validation_alias="AAT_ENV")
    database_url: str = Field(validation_alias="DATABASE_URL")
    risk_signing_key: SecretStr = Field(validation_alias="RISK_SIGNING_KEY")
    # Service token check is enabled only when the token is configured.
    internal_service_token: SecretStr | None = Field(default=None, validation_alias="INTERNAL_SERVICE_TOKEN")
    decision_max_age_s: int = Field(default=30, validation_alias="DECISION_MAX_AGE_S")
    exit_decision_max_age_s: int = Field(default=5, validation_alias="EXIT_DECISION_MAX_AGE_S")
    service_name: str = "execution"
    service_version: str = "0.1.0"
    risk_kernel_url: str | None = Field(default=None, validation_alias="RISK_KERNEL_URL")
    risk_kernel_token: SecretStr | None = Field(default=None, validation_alias="RISK_KERNEL_SERVICE_TOKEN")


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()  # values come from env aliases
