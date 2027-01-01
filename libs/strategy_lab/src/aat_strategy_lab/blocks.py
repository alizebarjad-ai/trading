"""Compatibility exports for the canonical strategy runtime block registry."""

from aat_strategy_runtime.blocks import (
    ALLOWED_ASSET_CLASSES,
    ALLOWED_BLOCKS,
    ALLOWED_FAMILIES,
    FAMILY_TO_TEMPLATE,
    PARAM_RANGES,
    SESSION_CONTEXT_ASSET_CLASSES,
    SESSION_CONTEXT_FAMILIES,
    param_schema,
)

__all__ = [
    "ALLOWED_ASSET_CLASSES",
    "ALLOWED_BLOCKS",
    "ALLOWED_FAMILIES",
    "FAMILY_TO_TEMPLATE",
    "PARAM_RANGES",
    "SESSION_CONTEXT_ASSET_CLASSES",
    "SESSION_CONTEXT_FAMILIES",
    "param_schema",
]
