"""Independent deterministic Risk & Compliance Kernel (docs/06).

No LLM, no agent code, no outbound network. Input is structured data only.
"""

from aat_risk.context import InstrumentInfo, KillSwitch, OpenPosition, RiskContext
from aat_risk.kernel import evaluate_decision
from aat_risk.policy import (
    DEFAULT_PARAMS,
    HARD_FLOOR_MAX_LEVERAGE,
    HARD_FLOOR_MAX_RISK_PER_TRADE_PCT,
    RiskPolicy,
)

__all__ = [
    "DEFAULT_PARAMS",
    "HARD_FLOOR_MAX_LEVERAGE",
    "HARD_FLOOR_MAX_RISK_PER_TRADE_PCT",
    "InstrumentInfo",
    "KillSwitch",
    "OpenPosition",
    "RiskContext",
    "RiskPolicy",
    "evaluate_decision",
]
