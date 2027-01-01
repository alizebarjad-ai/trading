"""Deterministic multi-market strategy family registry and discovery profiles."""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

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

CANONICAL_TIMEFRAMES = tuple(str(value) for value in TIMEFRAME_SECONDS)
INTRADAY_TIMEFRAMES = tuple(value for value in CANONICAL_TIMEFRAMES if value != "1d")


@dataclass(frozen=True)
class StrategyMarketProfile:
    """Exact instrument identity and canonical decision timeframe for discovery."""

    instrument_id: str
    symbol: str
    venue: str
    asset_class: str
    timeframe: str

    def __post_init__(self) -> None:
        for name in ("instrument_id", "symbol", "venue", "asset_class", "timeframe"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{name} is required")
        try:
            UUID(self.instrument_id)
        except ValueError as exc:
            raise ValueError("instrument_id must be a canonical UUID") from exc
        if self.asset_class not in ALLOWED_ASSET_CLASSES:
            raise ValueError(f"unsupported asset_class: {self.asset_class}")
        if self.timeframe not in CANONICAL_TIMEFRAMES:
            raise ValueError(f"unsupported canonical timeframe: {self.timeframe}")


@dataclass(frozen=True)
class StrategyFamilyDescriptor:
    instrument_id: str
    symbol: str
    venue: str
    family: str
    template: str
    asset_class: str
    timeframe: str
    required_contexts: tuple[str, ...]
    parameter_schema: dict[str, object]
    default_params: dict[str, int | float]


def discover_strategy_families(
    profile: StrategyMarketProfile,
    *,
    available_contexts: tuple[str, ...] = (),
) -> tuple[StrategyFamilyDescriptor, ...]:
    """Return only families valid for the exact market profile and supplied context.

    Session families require an explicit session_context and intraday timeframe.
    No missing context is inferred, and every returned family has a unique
    template so discovery cannot emit duplicate implementations under aliases.
    """
    if len(set(FAMILY_TO_TEMPLATE.values())) != len(FAMILY_TO_TEMPLATE):
        raise RuntimeError("strategy family registry contains duplicate templates")
    if set(FAMILY_TO_TEMPLATE) != set(ALLOWED_FAMILIES):
        raise RuntimeError("strategy family registry and approved family catalogue differ")
    contexts = set(available_contexts)
    descriptors: list[StrategyFamilyDescriptor] = []
    for family in ALLOWED_FAMILIES:
        template = FAMILY_TO_TEMPLATE[family]
        if family in SESSION_CONTEXT_FAMILIES:
            if profile.asset_class not in SESSION_CONTEXT_ASSET_CLASSES:
                continue
            if profile.timeframe not in INTRADAY_TIMEFRAMES or "session_context" not in contexts:
                continue
        ranges = PARAM_RANGES[template]
        descriptors.append(
            StrategyFamilyDescriptor(
                instrument_id=profile.instrument_id,
                symbol=profile.symbol,
                venue=profile.venue,
                family=family,
                template=template,
                asset_class=profile.asset_class,
                timeframe=profile.timeframe,
                required_contexts=("session_context",) if family in SESSION_CONTEXT_FAMILIES else (),
                parameter_schema=param_schema(template),
                default_params={name: spec["default"] for name, spec in ranges.items()},
            )
        )
    return tuple(descriptors)


__all__ = [
    "CANONICAL_TIMEFRAMES",
    "INTRADAY_TIMEFRAMES",
    "StrategyFamilyDescriptor",
    "StrategyMarketProfile",
    "discover_strategy_families",
]
