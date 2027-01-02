"""Autonomous strategy research lab (docs/07)."""

from aat_strategy_lab.alpha_discovery import (
    AlphaCandidate,
    AlphaHypothesis,
    automated_experiment,
    compose_candidate,
    compose_composite_candidate,
    generate_hypotheses,
    rank_candidates,
)
from aat_strategy_lab.blocks import ALLOWED_FAMILIES
from aat_strategy_lab.costs import CostModel, CostModelError, load_cost_model
from aat_strategy_lab.cross_market import cross_market_summary
from aat_strategy_lab.drift_detection import drift_report
from aat_strategy_lab.engine import run_backtest
from aat_strategy_lab.experiment_log import (
    ExperimentRecord,
    append_experiment,
    load_experiments,
    new_record,
    opportunity_summary,
    query_experiments,
    rejected_opportunities,
)
from aat_strategy_lab.gates.evaluator import evaluate_gates, load_policy
from aat_strategy_lab.generator import (
    StrategySpec,
    generate_strategy_code,
    spec_from_family,
    validate_params,
    write_artifact,
)
from aat_strategy_lab.liquidity import liquidity_summary
from aat_strategy_lab.macro_events import macro_event_summary
from aat_strategy_lab.market_structure import market_structure
from aat_strategy_lab.models import BacktestResult, Signal, Trade
from aat_strategy_lab.opportunity_engine import (
    Opportunity,
    RankedOpportunity,
    build_opportunity,
    contextual_bandit_select,
    filter_opportunities,
    rank_opportunities,
)
from aat_strategy_lab.paper_trading import PaperPortfolio
from aat_strategy_lab.price_action import *  # noqa: F403
from aat_strategy_lab.price_behavior import price_behavior_summary
from aat_strategy_lab.runtime_signal_pipeline import (
    RuntimeDecisionCycleResult,
    RuntimeDecisionEvidence,
    RuntimeSignalPipelineResult,
    process_runtime_batch,
    run_strategy_decision_cycle,
)
from aat_strategy_lab.registry import (
    StrategyFamilyDescriptor,
    StrategyMarketProfile,
    discover_strategy_families,
)
from aat_strategy_lab.sandbox import SandboxError, scan_source
from aat_strategy_lab.session_adr import *  # noqa: F403
from aat_strategy_lab.session_levels import forex_trading_day, session_levels, session_levels_by_day
from aat_strategy_lab.session_strategy_engine import (
    SessionStrategyConfig,
    SessionStrategySignal,
    analyze_session_strategies,
)
from aat_strategy_lab.shadow_evaluation import shadow_evaluate, shadow_summary
from aat_strategy_lab.statistical_validation import (
    deflated_sharpe_ratio,
    probability_of_backtest_overfitting,
    statistical_validation_summary,
)

__all__ = [
    "ALLOWED_FAMILIES",
    "AlphaCandidate",
    "AlphaHypothesis",
    "BacktestResult",
    "CostModel",
    "CostModelError",
    "ExperimentRecord",
    "Opportunity",
    "PaperPortfolio",
    "RankedOpportunity",
    "RuntimeDecisionCycleResult",
    "RuntimeDecisionEvidence",
    "RuntimeSignalPipelineResult",
    "SandboxError",
    "SessionStrategyConfig",
    "SessionStrategySignal",
    "Signal",
    "StrategyFamilyDescriptor",
    "StrategyMarketProfile",
    "StrategySpec",
    "Trade",
    "analyze_session_strategies",
    "append_experiment",
    "automated_experiment",
    "build_opportunity",
    "compose_candidate",
    "compose_composite_candidate",
    "contextual_bandit_select",
    "cross_market_summary",
    "deflated_sharpe_ratio",
    "discover_strategy_families",
    "drift_report",
    "evaluate_gates",
    "filter_opportunities",
    "forex_trading_day",
    "generate_hypotheses",
    "generate_strategy_code",
    "liquidity_summary",
    "load_cost_model",
    "load_experiments",
    "load_policy",
    "macro_event_summary",
    "market_structure",
    "new_record",
    "opportunity_summary",
    "price_behavior_summary",
    "probability_of_backtest_overfitting",
    "process_runtime_batch",
    "query_experiments",
    "rank_candidates",
    "rank_opportunities",
    "rejected_opportunities",
    "run_backtest",
    "run_strategy_decision_cycle",
    "scan_source",
    "session_levels",
    "session_levels_by_day",
    "shadow_evaluate",
    "shadow_summary",
    "spec_from_family",
    "statistical_validation_summary",
    "validate_params",
    "write_artifact",
]
