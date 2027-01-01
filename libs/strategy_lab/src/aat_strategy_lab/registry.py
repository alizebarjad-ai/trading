"""Compatibility exports for the canonical strategy family registry."""

from aat_core.config.constants import TIMEFRAME_SECONDS
from aat_strategy_runtime.blocks import (
    ALLOWED_ASSET_CLASSES,
    ALLOWED_FAMILIES,
    FAMILY_TO_TEMPLATE,
    PARAM_RANGES,
    SESSION_CONTEXT_ASSET_CLASSES,
    SESSION_CONTEXT_FAMILIES,
    param_schema,
)
from aat_strategy_runtime.registry import (
    CANONICAL_TIMEFRAMES,
    INTRADAY_TIMEFRAMES,
    StrategyFamilyDescriptor,
    StrategyMarketProfile,
    discover_strategy_families,
)

__all__ = [
    "ALLOWED_ASSET_CLASSES",
    "ALLOWED_FAMILIES",
    "CANONICAL_TIMEFRAMES",
    "FAMILY_TO_TEMPLATE",
    "INTRADAY_TIMEFRAMES",
    "PARAM_RANGES",
    "SESSION_CONTEXT_ASSET_CLASSES",
    "SESSION_CONTEXT_FAMILIES",
    "TIMEFRAME_SECONDS",
    "StrategyFamilyDescriptor",
    "StrategyMarketProfile",
    "discover_strategy_families",
    "param_schema",
]
