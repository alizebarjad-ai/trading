"""Agent callable protocol and shared context (docs/04 §1, §8)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Protocol
from uuid import UUID, uuid4

from aat_core.config.constants import TIMEFRAME_SECONDS, AgentName, AgentStatus
from aat_core.contracts.agent import AgentMessage, InputRefs
from aat_core.contracts.common import utc_now
from aat_data.canonical import Bar
from aat_data.gateway import DataGateway
from aat_ml.registry import ModelStore

# How many closed bars an agent reads ending at `as_of` (before warm-up losses).
DEFAULT_LOOKBACK_BARS = 260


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
    gateway: DataGateway | None = None
    model_store: ModelStore | None = None
    asset_class: str | None = None
    symbol: str | None = None
    venue: str | None = None


class AgentCallable(Protocol):
    name: str
    version: str

    def __call__(self, ctx: AgentContext) -> AgentMessage: ...


def load_bars_for(
    gateway: DataGateway,
    instrument_id: str,
    timeframe: str,
    as_of: datetime,
    count: int = DEFAULT_LOOKBACK_BARS,
) -> list[Bar]:
    """Read the last `count` closed bars visible at `as_of` (never future bars).

    The window is widened 2x in calendar time to absorb weekends/holidays for
    equities and FX, then trimmed to the newest `count` bars.
    """
    step = TIMEFRAME_SECONDS.get(timeframe)
    if step is None:
        raise ValueError(f"unsupported timeframe {timeframe!r}")
    start = as_of - timedelta(seconds=step * count * 2)
    bars = gateway.get_bars(
        instrument_id=instrument_id,
        timeframe=timeframe,
        as_of=as_of,
        start=start,
        end=as_of,
    )
    return bars[-count:]


def load_bars(ctx: AgentContext, count: int = DEFAULT_LOOKBACK_BARS) -> list[Bar]:
    """Read the last `count` closed bars for the context instrument at `ctx.as_of`."""
    if ctx.gateway is None:
        return []
    return load_bars_for(ctx.gateway, str(ctx.instrument_id), ctx.timeframe, ctx.as_of, count)


def agent_message(
    *,
    agent: AgentName,
    version: str,
    ctx: AgentContext,
    status: AgentStatus,
    confidence: float,
    horizon: str,
    payload: dict[str, Any],
    evidence: list[Any] | None = None,
    rationale: str | None = None,
    model_ref: str | None = None,
    release_ids: list[UUID] | None = None,
) -> AgentMessage:
    return AgentMessage(
        message_id=uuid4(),
        graph_run_id=ctx.graph_run_id,
        agent=agent,
        agent_version=version,
        as_of=ctx.as_of,
        status=status,
        input_refs=InputRefs(as_of=ctx.as_of, release_ids=release_ids or []),
        confidence=confidence,
        horizon=horizon,
        payload=payload,
        evidence=evidence or [],
        rationale=rationale,
        model_ref=model_ref,
        created_at=utc_now(),
    )


def degraded_message(
    *, agent: AgentName, version: str, ctx: AgentContext, reason: str, horizon: str = "days"
) -> AgentMessage:
    return agent_message(
        agent=agent,
        version=version,
        ctx=ctx,
        status=AgentStatus.DEGRADED,
        confidence=0.0,
        horizon=horizon,
        payload={},
        rationale=reason,
    )
