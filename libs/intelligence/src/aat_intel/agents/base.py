"""Agent callable protocol and shared context (docs/04 §1, §8)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol
from uuid import UUID

from aat_core.contracts.agent import AgentMessage


@dataclass(frozen=True)
class AgentContext:
    """Everything an agent may see for one run. Untrusted text is passed only inside payload data."""

    graph_run_id: UUID
    instrument_id: UUID
    timeframe: str
    as_of: datetime
    stale_bars: int | None
    upstream: dict[str, AgentMessage] = field(default_factory=dict)
    params: dict[str, Any] = field(default_factory=dict)


class AgentCallable(Protocol):
    name: str
    version: str

    def __call__(self, ctx: AgentContext) -> AgentMessage: ...
