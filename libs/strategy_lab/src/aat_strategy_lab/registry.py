"""Compatibility exports for the canonical strategy family registry."""

from aat_strategy_runtime.registry import (
    CANONICAL_TIMEFRAMES,
    INTRADAY_TIMEFRAMES,
    StrategyFamilyDescriptor,
    StrategyMarketProfile,
    discover_strategy_families,
)

__all__ = [
    "CANONICAL_TIMEFRAMES",
    "INTRADAY_TIMEFRAMES",
    "StrategyFamilyDescriptor",
    "StrategyMarketProfile",
    "discover_strategy_families",
]
