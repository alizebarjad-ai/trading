"""Thin adapter to the platform LLM Gateway (owned by aat_intel).

This is the only module in `aat_strategy_lab` that imports from `aat_intel`
(see the import-linter contract in the root pyproject). The strategy lab still
never imports agents, graph, risk kernel, execution or API modules.
"""

from __future__ import annotations

from aat_intel.llm_gateway import (
    LLMBudgetExceeded,
    LLMConfig,
    LLMGateway,
    LLMProviderError,
    LLMResult,
    LLMUnavailable,
    gateway_from_env,
)

__all__ = [
    "LLMBudgetExceeded",
    "LLMConfig",
    "LLMGateway",
    "LLMProviderError",
    "LLMResult",
    "LLMUnavailable",
    "gateway_from_env",
]
