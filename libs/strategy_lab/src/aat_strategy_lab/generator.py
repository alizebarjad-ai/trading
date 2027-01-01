"""Compatibility exports for the canonical deterministic strategy generator."""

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
    "GENERATOR_VERSION",
    "StrategySpec",
    "artifact_signature",
    "generate_strategy_code",
    "manifest_for",
    "spec_from_family",
    "validate_params",
    "write_artifact",
]
