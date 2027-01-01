"""Compatibility exports for the canonical deterministic strategy generator."""

from aat_strategy_runtime.blocks import (
    ALLOWED_ASSET_CLASSES,
    ALLOWED_FAMILIES,
    FAMILY_TO_TEMPLATE,
    PARAM_RANGES,
    SESSION_CONTEXT_ASSET_CLASSES,
    SESSION_CONTEXT_FAMILIES,
    param_schema,
)
from aat_strategy_runtime.generator import (
    GENERATOR_VERSION,
    StrategySpec,
    artifact_signature,
    generate_strategy_code,
    manifest_for,
    spec_from_family,
    validate_params,
    write_artifact,
)

__all__ = [
    "ALLOWED_ASSET_CLASSES",
    "ALLOWED_FAMILIES",
    "FAMILY_TO_TEMPLATE",
    "GENERATOR_VERSION",
    "PARAM_RANGES",
    "SESSION_CONTEXT_ASSET_CLASSES",
    "SESSION_CONTEXT_FAMILIES",
    "StrategySpec",
    "artifact_signature",
    "generate_strategy_code",
    "manifest_for",
    "param_schema",
    "spec_from_family",
    "validate_params",
    "write_artifact",
]
