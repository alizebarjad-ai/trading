"""Global constants. Single source of truth for values listed in docs/README.md."""

from __future__ import annotations

from enum import StrEnum

SCHEMA_VERSION = "1.0"
UTC = "UTC"

ENVIRONMENTS = ("dev", "paper", "live")

# doc 06 §5: data may not be older than this many bars of the strategy timeframe
MAX_BAR_STALENESS_BARS = 2

# doc 06 §1: a RiskDecision is unusable after this age unless policy overrides it
DEFAULT_MAX_DECISION_AGE_S = 30
DEFAULT_MAX_EXIT_DECISION_AGE_S = 5


class Environment(StrEnum):
    DEV = "dev"
    PAPER = "paper"
    LIVE = "live"


class AssetClass(StrEnum):
    FOREX = "forex"
    EQUITY = "equity"
    ETF = "etf"
    CRYPTO = "crypto"


class Mode(StrEnum):
    BACKTEST = "backtest"
    PAPER = "paper"
    LIVE = "live"


class OrderSide(StrEnum):
    BUY = "buy"
    SELL = "sell"


class IntentType(StrEnum):
    ENTRY = "entry"
    EXIT = "exit"
    REDUCE = "reduce"
    FLATTEN = "flatten"


class OrderType(StrEnum):
    MARKET = "market"
    LIMIT = "limit"
    STOP = "stop"
    STOP_LIMIT = "stop_limit"


class TimeInForce(StrEnum):
    GTC = "GTC"
    DAY = "DAY"
    IOC = "IOC"
    FOK = "FOK"


class OrderState(StrEnum):
    RISK_APPROVED = "RISK_APPROVED"
    SUBMITTING = "SUBMITTING"
    UNKNOWN_SUBMIT = "UNKNOWN_SUBMIT"
    ACKNOWLEDGED = "ACKNOWLEDGED"
    PARTIALLY_FILLED = "PARTIALLY_FILLED"
    FILLED = "FILLED"
    CANCELED = "CANCELED"
    REJECTED = "REJECTED"
    FAILED = "FAILED"


class PositionState(StrEnum):
    PENDING_PROTECTION = "PENDING_PROTECTION"
    OPEN_PROTECTED = "OPEN_PROTECTED"
    PARTIALLY_CLOSED = "PARTIALLY_CLOSED"
    EXITING = "EXITING"
    CLOSED = "CLOSED"
    ERROR_UNPROTECTED = "ERROR_UNPROTECTED"


class PositionSide(StrEnum):
    LONG = "long"
    SHORT = "short"


class RiskVerdict(StrEnum):
    APPROVE = "approve"
    RESIZE = "resize"
    REJECT = "reject"


class StrategyFamily(StrEnum):
    TREND_FOLLOWING = "trend_following"
    MOMENTUM = "momentum"
    MEAN_REVERSION = "mean_reversion"
    BREAKOUT = "breakout"
    STAT_ARB = "stat_arb"
    VOLATILITY = "volatility"
    EVENT_DRIVEN = "event_driven"
    CROSS_ASSET = "cross_asset"
    MULTI_TIMEFRAME = "multi_timeframe"


class StrategyStatus(StrEnum):
    DRAFT = "draft"
    HYPOTHESIS = "hypothesis"
    CODED = "coded"
    BACKTESTED = "backtested"
    OPTIMIZED = "optimized"
    VALIDATED = "validated"
    PAPER = "paper"
    LIVE_CANDIDATE = "live_candidate"
    LIVE = "live"
    SUSPENDED = "suspended"
    RETIRED = "retired"


class MarketRegime(StrEnum):
    BULL = "bull"
    BEAR = "bear"
    SIDEWAYS = "sideways"
    HIGH_VOLATILITY = "high_volatility"
    LOW_VOLATILITY = "low_volatility"
    CRISIS_SHOCK = "crisis_shock"
    TREND_TRANSITION = "trend_transition"


class AgentStatus(StrEnum):
    OK = "ok"
    DEGRADED = "degraded"
    FAILED = "failed"


class AgentName(StrEnum):
    MACRO = "macro_agent"
    FUNDAMENTAL = "fundamental_agent"
    TECHNICAL = "technical_agent"
    PRICE_ACTION = "price_action_agent"
    SESSION = "session_agent"
    DIRECTION_MODEL = "direction_model_agent"
    NEWS = "news_agent"
    EVENT_RISK = "event_risk_agent"
    DERIVATIVES = "derivatives_agent"
    SENTIMENT = "sentiment_agent"
    MARKET_REGIME = "market_regime_agent"
    CORRELATION = "correlation_agent"
    CHIEF_INTELLIGENCE = "chief_intelligence_agent"
    STRATEGY_RESEARCH = "strategy_research_agent"
    STRATEGY_EVALUATION = "strategy_evaluation_agent"
    PORTFOLIO = "portfolio_agent"
    TRADE_PLANNING = "trade_planning_agent"
    MONITORING = "monitoring_agent"
    LEARNING = "learning_agent"
    COMPLIANCE = "compliance_agent"


class Timeframe(StrEnum):
    M1 = "1m"
    M5 = "5m"
    M15 = "15m"
    H1 = "1h"
    H4 = "4h"
    D1 = "1d"


TIMEFRAME_SECONDS: dict[str, int] = {
    Timeframe.M1: 60,
    Timeframe.M5: 300,
    Timeframe.M15: 900,
    Timeframe.H1: 3600,
    Timeframe.H4: 4 * 3600,
    Timeframe.D1: 24 * 3600,
}
