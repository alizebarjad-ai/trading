"""Agent message envelope and core payload schemas (docs/04)."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

from pydantic import Field, field_validator, model_validator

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
    kind: str  # bar, news, filing, macro_release, market_positioning, model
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


class TopPair(Contract):
    a: str
    b: str
    correlation: float = Field(ge=-1, le=1)


class ChangeAlert(Contract):
    a: str
    b: str
    short_correlation: float = Field(ge=-1, le=1)
    long_correlation: float = Field(ge=-1, le=1)
    delta: float = Field(ge=-2, le=2)


class CorrelationPayload(Contract):
    """Output of correlation_agent (docs/04 §3). Pearson correlation of 1-bar returns."""

    matrix_ref: str
    timeframe: str
    window_bars: int = Field(ge=2)
    last_bar_ts: datetime
    # Matrix keys are stable venue-qualified instrument keys, not bare symbols.
    instruments: list[str] = Field(min_length=2)
    instrument_ids: dict[str, str] = Field(default_factory=dict)
    instrument_symbols: dict[str, str] = Field(default_factory=dict)
    instrument_venues: dict[str, str] = Field(default_factory=dict)
    matrix: dict[str, dict[str, float]]
    top_pairs: list[TopPair] = Field(default_factory=list)
    regime_conditioned: str | None = None
    change_alerts: list[ChangeAlert] = Field(default_factory=list)
    cross_market: dict[str, Any] = Field(default_factory=dict)

    @field_validator("instrument_ids", "instrument_symbols", "instrument_venues")
    @classmethod
    def _instrument_metadata_keys_match(cls, value: dict[str, str], info: Any) -> dict[str, str]:
        instruments = info.data.get("instruments")
        if value and instruments is not None and set(value) != set(instruments):
            raise ValueError("instrument metadata keys must match instruments")
        if info.field_name == "instrument_ids" and len(set(value.values())) != len(value):
            raise ValueError("instrument_ids must be unique")
        if any(not item.strip() for item in value.values()):
            raise ValueError("instrument metadata values must not be blank")
        return value

    @model_validator(mode="after")
    def _correlation_identity_is_complete(self) -> CorrelationPayload:
        metadata_present = (
            bool(self.instrument_ids),
            bool(self.instrument_symbols),
            bool(self.instrument_venues),
        )
        if any(metadata_present) and not all(metadata_present):
            raise ValueError(
                "instrument_ids, instrument_symbols and instrument_venues must be supplied together"
            )
        for pair in self.top_pairs:
            if pair.a not in self.instruments or pair.b not in self.instruments:
                raise ValueError("top_pairs must reference canonical instrument keys")
        for alert in self.change_alerts:
            if alert.a not in self.instruments or alert.b not in self.instruments:
                raise ValueError("change_alerts must reference canonical instrument keys")
        return self

    @field_validator("matrix")
    @classmethod
    def _matrix_is_square_and_symmetric(
        cls, value: dict[str, dict[str, float]], info: Any
    ) -> dict[str, dict[str, float]]:
        instruments = info.data.get("instruments")
        if instruments is None:
            return value
        if set(value) != set(instruments):
            raise ValueError("matrix rows must match instruments")
        for a in instruments:
            if set(value[a]) != set(instruments):
                raise ValueError(f"matrix row {a} has wrong columns")
            for b in instruments:
                if not -1.0 <= value[a][b] <= 1.0:
                    raise ValueError("correlation must be in [-1, 1]")
                if a == b and value[a][b] != 1.0:
                    raise ValueError("diagonal must be 1.0")
                if abs(value[a][b] - value[b][a]) > 1e-9:
                    raise ValueError("matrix must be symmetric")
        return value


class MacroEvent(Contract):
    """A scheduled macro release with source and timezone-normalized release time."""

    date: str
    name: str
    impact: str = Field(pattern="^(high|medium|low)$")
    scheduled_at: datetime | None = None
    timezone: str | None = None
    currency: str | None = None
    source: str | None = None
    event_code: str | None = None
    event_key: str | None = None
    country: str | None = None
    category: str | None = None
    source_url: str | None = None
    reference_period: str | None = None
    time_precision: str | None = None
    related_indicators: list[str] = Field(default_factory=list)
    event_status: str = "scheduled"
    actual: float | None = None
    forecast: float | None = None
    previous: float | None = None
    revised: float | None = None


class MacroPayload(Contract):
    """Output of macro_agent (docs/04 §3): deterministic read of FRED series."""

    regime_bias: str = Field(pattern="^(risk_on|risk_off|neutral)$")
    policy_stance: dict[str, str] = Field(default_factory=dict)
    key_rates: dict[str, float] = Field(default_factory=dict)
    upcoming_events: list[MacroEvent] = Field(default_factory=list)


class ValuationInfo(Contract):
    fair_value: Decimal | None = None
    margin_of_safety: float | None = None


class FundamentalPayload(Contract):
    """Output of fundamental_agent (docs/04 §3): deterministic read of SEC XBRL facts.

    A null value means the metric is not available from the source; it is never
    filled with a fabricated number.
    """

    valuation: ValuationInfo = Field(default_factory=ValuationInfo)
    growth: dict[str, float | None] = Field(default_factory=dict)
    debt: dict[str, float | None] = Field(default_factory=dict)
    cash_flow: dict[str, float | None] = Field(default_factory=dict)
    sector_rank: int | None = None


class HistoricalAnalog(Contract):
    """Event Impact Learning summary; only present when sample_size >= 30."""

    mean_return: float
    hit_rate: float = Field(ge=0, le=1)
    sample_size: int = Field(ge=30)


class NewsEvent(Contract):
    news_id: str
    title: str = Field(max_length=300)
    source: str
    importance: float = Field(ge=0, le=1)
    sentiment: float = Field(ge=-1, le=1)
    instruments: list[str] = Field(default_factory=list)
    impact_horizon: str = Field(pattern="^(intraday|days|weeks)$")
    event_class: str
    historical_analog: HistoricalAnalog | None = None
    sentiment_confidence: float | None = Field(default=None, ge=0, le=1)


class NewsPayload(Contract):
    """Output of news_agent (docs/04 §3)."""

    events: list[NewsEvent] = Field(default_factory=list)
    contradictions: list[str] = Field(default_factory=list)
    window_days: int = Field(ge=1)


class SentimentPayload(Contract):
    """Output of sentiment_agent (docs/04 §3)."""

    score: float = Field(ge=-1, le=1)
    dispersion: float = Field(ge=0)
    sources: list[str] = Field(default_factory=list)
    anomaly: bool = False
    model_confidence: float | None = Field(default=None, ge=0, le=1)
    model_coverage: float = Field(default=0.0, ge=0, le=1)


class DerivativesPayload(Contract):
    """Venue-specific derivatives context; it is not a directional probability or trade signal."""

    venue: str
    category: str
    funding_rate: float | None = None
    open_interest: float | None = None
    open_interest_change_pct: float | None = None
    open_interest_change_window_hours: float | None = Field(default=None, gt=0)
    long_short_account_ratio: float | None = None
    orderbook_size_imbalance: float | None = Field(default=None, ge=-1, le=1)
    orderbook_notional_imbalance: float | None = Field(default=None, ge=-1, le=1)
    orderbook_spread_bps: float | None = Field(default=None, ge=0)
    taker_buy_volume: float | None = Field(default=None, ge=0)
    taker_sell_volume: float | None = Field(default=None, ge=0)
    taker_net_volume: float | None = None
    taker_buy_sell_ratio: float | None = Field(default=None, ge=0)
    liquidation_buy_order_size: float | None = Field(default=None, ge=0)
    liquidation_sell_order_size: float | None = Field(default=None, ge=0)
    coverage: dict[str, bool] = Field(default_factory=dict)
    freshness_seconds: dict[str, float | None] = Field(default_factory=dict)
    latest_observed_at: datetime | None = None
    evidence_count: int = Field(default=0, ge=0)
    advisory_only: Literal[True] = True
    directional_vote: None = None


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
