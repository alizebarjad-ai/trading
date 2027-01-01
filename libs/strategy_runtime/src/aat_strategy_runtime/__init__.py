"""Dependency-light strategy discovery and online analytical runtime."""

from aat_strategy_runtime.registry import (
    StrategyFamilyDescriptor,
    StrategyMarketProfile,
    discover_strategy_families,
)
from aat_strategy_runtime.runtime import (
    StrategyRuntimeBatch,
    blocked_strategy_runtime,
    evaluate_strategy_runtime,
)

__all__ = [
    "StrategyFamilyDescriptor",
    "StrategyMarketProfile",
    "StrategyRuntimeBatch",
    "blocked_strategy_runtime",
    "discover_strategy_families",
    "evaluate_strategy_runtime",
]
