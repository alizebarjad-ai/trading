"""Agent message envelope and core payload schemas (docs/04)."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from pydantic import Field, field_validator

from aat_core import SCHEMA_VERSION
from aat_core.config.constants import AgentName, AgentStatus, MarketRegime
from aat_core.contracts.common import Contract


class InputRefs(Contract):
    """What the agent actually read. Required for reproducibility."""

    data_versions: list[str] = Field(default_factory=list)
    release_ids: list[UUID] = Field(default_factory=list)
    upstream_message_ids: list[UUID] = Field(default_factory=list)
    as_of: datetime


class EvidenceRef(Contract):
    kind: str  # bar, news, filing, macro_release, model
    ref: str
    published_at: datetime | None = None
    note: str | None = Field(default=None, max_length=200)


class AgentMessage(Contract):
    """Envelope every agent must return. Text fields are never inputs to sizing."""

    schema_version: str = SCHEMA_VERSION
    message_id: UUID
    graph_run_id: UUID
    agent: AgentName
    agent_version: str = "1.0.0"
    as_of: datetime
    status: AgentStatus
    input_refs: InputRefs
    confidence: float = Field(ge=0, le=1)
    horizon: str = Field(pattern="^(intraday|days|weeks|months)$")
    payload: dict[str, Any]
    evidence: list[EvidenceRef] = Field(default_factory=list)
    rationale: str | None = Field(default=None, max_length=500)
    model_ref: str | None = None
    created_at: datetime


class TechnicalPayload(Contract):
    trend_direction: str = Field(pattern="^(up|down|sideways)$")
    timeframe: str
    key_levels_support: list[Decimal] = Field(default_factory=list)
    key_levels_resistance: list[Decimal] = Field(default_factory=list)
    indicators: dict[str, Decimal] = Field(default_factory=dict)


class MarketRegimePayload(Contract):
    regime: MarketRegime
    regime_probabilities: dict[str, float]
    model_ref: str

    @field_validator("regime_probabilities")
    @classmethod
    def _probabilities_sum_to_one(cls, value: dict[str, float]) -> dict[str, float]:
        if not value:
            raise ValueError("regime_probabilities must not be empty")
        if any(p < 0 or p > 1 for p in value.values()):
            raise ValueError("probabilities must be in [0, 1]")
        if abs(sum(value.values()) - 1.0) > 1e-6:
            raise ValueError("regime_probabilities must sum to 1")
        return value


class DirectionalProbabilities(Contract):
    """Calibrated probabilities; never a bare up/down claim (architecture §4.1)."""

    direction: str = Field(pattern="^(up|down|flat)$")
    probability_up: float = Field(ge=0, le=1)
    probability_down: float = Field(ge=0, le=1)
    probability_flat: float = Field(ge=0, le=1)
    confidence: float = Field(ge=0, le=1)

    @field_validator("probability_flat")
    @classmethod
    def _sum(cls, value: float, info: Any) -> float:
        up = info.data.get("probability_up")
        down = info.data.get("probability_down")
        if up is not None and down is not None and abs(up + down + value - 1.0) > 1e-6:
            raise ValueError("probabilities must sum to 1")
        return value
