"""Dependency-light strategy discovery and online analytical runtime."""

from aat_strategy_runtime.registry import (
    StrategyFamilyDescriptor,
    StrategyMarketProfile,
    discover_strategy_families,
)
from aat_strategy_runtime.runtime import (
    StrategyRuntimeBatch,
    evaluate_strategy_runtime,
)

__all__ = [
    "StrategyFamilyDescriptor",
    "StrategyMarketProfile",
    "StrategyRuntimeBatch",
    "discover_strategy_families",
    "evaluate_strategy_runtime",
]
