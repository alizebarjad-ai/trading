"""UUIDv7 generation for time-sortable execution ids (docs/05 §4)."""

from __future__ import annotations

import secrets
from datetime import UTC, datetime
from uuid import UUID


def uuid7(now: datetime | None = None) -> UUID:
    """RFC 9562 UUIDv7: 48-bit Unix milliseconds + random bits."""
    when = now or datetime.now(UTC)
    ms = int(when.astimezone(UTC).timestamp() * 1000) & ((1 << 48) - 1)
    rand = secrets.randbits(74)
    rand_a = (rand >> 62) & 0xFFF
    rand_b = rand & ((1 << 62) - 1)
    value = (ms << 80) | (0x7 << 76) | (rand_a << 64) | (0b10 << 62) | rand_b
    return UUID(int=value)
