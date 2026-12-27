"""Autonomous strategy research lab (docs/07)."""

from aat_strategy_lab.blocks import ALLOWED_FAMILIES
from aat_strategy_lab.costs import CostModel, CostModelError, load_cost_model
from aat_strategy_lab.engine import run_backtest
from aat_strategy_lab.gates.evaluator import evaluate_gates, load_policy
from aat_strategy_lab.generator import (
    StrategySpec,
    generate_strategy_code,
    spec_from_family,
    validate_params,
    write_artifact,
)
from aat_strategy_lab.market_structure import market_structure
from aat_strategy_lab.models import BacktestResult, Signal, Trade
from aat_strategy_lab.price_action import *  # noqa: F403
from aat_strategy_lab.sandbox import SandboxError, scan_source
from aat_strategy_lab.session_adr import *  # noqa: F403
from aat_strategy_lab.session_levels import session_levels

__all__ = [
    "ALLOWED_FAMILIES",
    "BacktestResult",
    "CostModel",
    "CostModelError",
    "SandboxError",
    "Signal",
    "StrategySpec",
    "Trade",
    "evaluate_gates",
    "generate_strategy_code",
    "load_cost_model",
    "load_policy",
    "market_structure",
    "run_backtest",
    "scan_source",
    "session_levels",
    "spec_from_family",
    "validate_params",
    "write_artifact",
]
