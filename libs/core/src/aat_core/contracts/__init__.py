"""Public contracts of the platform. Import concrete models from submodules."""

from aat_core.contracts.agent import (
    AgentMessage,
    EvidenceRef,
    FundamentalPayload,
    HistoricalAnalog,
    InputRefs,
    MacroPayload,
    MarketRegimePayload,
    NewsEvent,
    NewsPayload,
    SentimentPayload,
    TechnicalPayload,
)
from aat_core.contracts.common import Contract, utc_now
from aat_core.contracts.events import EventEnvelope, Subject
from aat_core.contracts.idempotency import (
    decision_idempotency_key,
    protective_order_key,
)
from aat_core.contracts.risk import RiskCheckResult, RiskDecision, TradeIntent
from aat_core.contracts.signing import canonical_json, sign_decision, verify_decision

__all__ = [
    "AgentMessage",
    "Contract",
    "EventEnvelope",
    "EvidenceRef",
    "FundamentalPayload",
    "HistoricalAnalog",
    "InputRefs",
    "MacroPayload",
    "MarketRegimePayload",
    "NewsEvent",
    "NewsPayload",
    "RiskCheckResult",
    "RiskDecision",
    "SentimentPayload",
    "Subject",
    "TechnicalPayload",
    "TradeIntent",
    "canonical_json",
    "decision_idempotency_key",
    "protective_order_key",
    "sign_decision",
    "utc_now",
    "verify_decision",
]
