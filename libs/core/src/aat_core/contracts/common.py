"""Base model for every contract: frozen, extra fields forbidden, UTC-only datetimes."""

from __future__ import annotations

from datetime import UTC, datetime

from pydantic import BaseModel, ConfigDict, field_validator


def utc_now() -> datetime:
    return datetime.now(UTC)


def require_utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("naive datetime is not allowed; use timezone-aware UTC")
    return value.astimezone(UTC)


class Contract(BaseModel):
    """Immutable, strict contract base."""

    model_config = ConfigDict(frozen=True, extra="forbid", populate_by_name=True)

    @field_validator("*", mode="after")
    @classmethod
    def _normalize_datetime(cls, value: object) -> object:
        if isinstance(value, datetime):
            return require_utc(value)
        return value
