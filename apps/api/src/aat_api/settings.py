"""API settings loaded from the environment. AAT_ENV is mandatory (docs/01 §4)."""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    aat_env: Literal["dev", "paper", "live"] = Field(validation_alias="AAT_ENV")
    database_url: str = Field(validation_alias="DATABASE_URL")
    # Secret for HS256 bearer tokens (docs/03 §6). When unset, protected routes
    # fail closed with 503 auth-not-configured.
    api_auth_secret: SecretStr | None = Field(default=None, validation_alias="API_AUTH_SECRET")
    execution_service_url: str | None = Field(default=None, validation_alias="EXECUTION_SERVICE_URL")
    execution_service_token: SecretStr | None = Field(
        default=None, validation_alias="EXECUTION_SERVICE_TOKEN"
    )
    service_name: str = "api"
    api_version: str = "0.1.0"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()  # values come from env aliases
