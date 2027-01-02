"""Risk policy parameters and hard safety floors (docs/06 §3, §8)."""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any
from uuid import UUID

from aat_core.symbols import normalize_symbol

HARD_FLOOR_MAX_RISK_PER_TRADE_PCT = Decimal("0.50")
HARD_FLOOR_MAX_LEVERAGE = Decimal("0")

DEFAULT_ALLOWED_INSTRUMENTS: tuple[str, ...] = (
    "EUR-USD",
    "GBP-USD",
    "USD-JPY",
    "BTC-USD",
    "ETH-USD",
)

DEFAULT_ALLOWED_FAMILIES_BY_REGIME: dict[str, tuple[str, ...]] = {
    "bull": (
        "trend_following",
        "momentum",
        "breakout",
        "multi_timeframe",
        "adx_trend",
        "price_action",
        "price_action_structure",
        "session_adr",
        "london_momentum",
        "new_york_continuation",
    ),
    "bear": (
        "trend_following",
        "breakout",
        "volatility",
        "adx_trend",
        "price_action",
        "price_action_structure",
        "session_adr",
        "london_momentum",
        "new_york_continuation",
    ),
    "sideways": (
        "mean_reversion",
        "stat_arb",
        "price_action",
        "price_action_structure",
        "asia_range_breakout",
        "session_adr",
        "session_reversal",
    ),
    "high_volatility": ("volatility", "breakout"),
    "low_volatility": (
        "mean_reversion",
        "stat_arb",
        "asia_range_breakout",
        "session_reversal",
    ),
    "crisis_shock": (),
    "trend_transition": (
        "trend_following",
        "breakout",
        "adx_trend",
        "price_action",
        "price_action_structure",
        "asia_range_breakout",
        "london_momentum",
        "new_york_continuation",
    ),
}

# Defaults follow docs/06 §3. max_spread_bps, max_participation and
# cross_portfolio_max_exposure_pct are fixed here because docs/06 names them
# without numeric defaults (ADR-0004).
DEFAULT_PARAMS: dict[str, Any] = {
    "risk_per_trade_pct": "0.25",
    "max_risk_per_trade_pct": "0.50",
    "max_open_risk_pct": "2.0",
    "daily_loss_limit_pct": "1.0",
    "drawdown_warning_pct": "5.0",
    "drawdown_stop_pct": "10.0",
    "max_leverage": "0",
    "max_instrument_concentration_pct": "20",
    "max_family_concentration_pct": "40",
    "max_correlated_exposure_pct": "40",
    "correlation_threshold": "0.7",
    "correlation_window_days": 60,
    "max_decision_age_s": 30,
    "max_exit_decision_age_s": 5,
    "max_bar_staleness_bars": 2,
    "feed_staleness_threshold_bars": 5,
    "feed_disruption_flatten": True,
    "max_spread_age_s": 60,
    "max_spread_bps": "10",
    "max_participation": "0.01",
    "cross_portfolio_max_exposure_pct": "50",
    "allowed_instruments": list(DEFAULT_ALLOWED_INSTRUMENTS),
    "allowed_families_by_regime": {
        regime: list(families) for regime, families in DEFAULT_ALLOWED_FAMILIES_BY_REGIME.items()
    },
    "kill_switch_on_drawdown": True,
}


def _dec(params: dict[str, Any], key: str, default: str) -> Decimal:
    return Decimal(str(params.get(key, default)))


def _int(params: dict[str, Any], key: str, default: int) -> int:
    return int(params.get(key, default))


@dataclass(frozen=True)
class RiskPolicy:
    policy_id: UUID
    version: int
    portfolio_id: UUID | None = None
    risk_per_trade_pct: Decimal = Decimal("0.25")
    max_risk_per_trade_pct: Decimal = Decimal("0.50")
    max_open_risk_pct: Decimal = Decimal("2.0")
    daily_loss_limit_pct: Decimal = Decimal("1.0")
    drawdown_warning_pct: Decimal = Decimal("5.0")
    drawdown_stop_pct: Decimal = Decimal("10.0")
    max_leverage: Decimal = Decimal("0")
    max_instrument_concentration_pct: Decimal = Decimal("20")
    max_family_concentration_pct: Decimal = Decimal("40")
    max_correlated_exposure_pct: Decimal = Decimal("40")
    correlation_threshold: Decimal = Decimal("0.7")
    correlation_window_days: int = 60
    max_decision_age_s: int = 30
    max_exit_decision_age_s: int = 5
    max_bar_staleness_bars: int = 2
    feed_staleness_threshold_bars: int = 5
    feed_disruption_flatten: bool = True
    max_spread_age_s: int = 60
    max_spread_bps: Decimal = Decimal("10")
    max_participation: Decimal = Decimal("0.01")
    cross_portfolio_max_exposure_pct: Decimal = Decimal("50")
    allowed_instruments: tuple[str, ...] = DEFAULT_ALLOWED_INSTRUMENTS
    allowed_families_by_regime: dict[str, tuple[str, ...]] = field(
        default_factory=lambda: dict(DEFAULT_ALLOWED_FAMILIES_BY_REGIME)
    )
    kill_switch_on_drawdown: bool = True

    @classmethod
    def from_params(
        cls,
        *,
        policy_id: UUID,
        version: int,
        params: dict[str, Any],
        portfolio_id: UUID | None = None,
    ) -> RiskPolicy:
        risk_per_trade = _dec(params, "risk_per_trade_pct", "0.25")
        max_risk_per_trade = _dec(params, "max_risk_per_trade_pct", "0.50")
        max_leverage = _dec(params, "max_leverage", "0")

        # Hard floors (docs/06 §8): a portfolio policy can never be looser than these.
        risk_per_trade = min(risk_per_trade, HARD_FLOOR_MAX_RISK_PER_TRADE_PCT)
        max_risk_per_trade = min(max_risk_per_trade, HARD_FLOOR_MAX_RISK_PER_TRADE_PCT)
        max_leverage = min(max_leverage, HARD_FLOOR_MAX_LEVERAGE)
        risk_per_trade = min(risk_per_trade, max_risk_per_trade)

        raw_instruments = params.get("allowed_instruments", DEFAULT_ALLOWED_INSTRUMENTS)
        allowed_instruments = tuple(normalize_symbol(s) for s in raw_instruments)
        raw_families = params.get(
            "allowed_families_by_regime",
            {k: list(v) for k, v in DEFAULT_ALLOWED_FAMILIES_BY_REGIME.items()},
        )
        allowed_families: dict[str, tuple[str, ...]] = {
            str(regime): tuple(str(f) for f in families) for regime, families in dict(raw_families).items()
        }
        return cls(
            policy_id=policy_id,
            version=version,
            portfolio_id=portfolio_id,
            risk_per_trade_pct=risk_per_trade,
            max_risk_per_trade_pct=max_risk_per_trade,
            max_open_risk_pct=_dec(params, "max_open_risk_pct", "2.0"),
            daily_loss_limit_pct=_dec(params, "daily_loss_limit_pct", "1.0"),
            drawdown_warning_pct=_dec(params, "drawdown_warning_pct", "5.0"),
            drawdown_stop_pct=_dec(params, "drawdown_stop_pct", "10.0"),
            max_leverage=max_leverage,
            max_instrument_concentration_pct=_dec(params, "max_instrument_concentration_pct", "20"),
            max_family_concentration_pct=_dec(params, "max_family_concentration_pct", "40"),
            max_correlated_exposure_pct=_dec(params, "max_correlated_exposure_pct", "40"),
            correlation_threshold=_dec(params, "correlation_threshold", "0.7"),
            correlation_window_days=_int(params, "correlation_window_days", 60),
            max_decision_age_s=_int(params, "max_decision_age_s", 30),
            max_exit_decision_age_s=_int(params, "max_exit_decision_age_s", 5),
            max_bar_staleness_bars=_int(params, "max_bar_staleness_bars", 2),
            feed_staleness_threshold_bars=_int(params, "feed_staleness_threshold_bars", 5),
            feed_disruption_flatten=bool(params.get("feed_disruption_flatten", True)),
            max_spread_age_s=_int(params, "max_spread_age_s", 60),
            max_spread_bps=_dec(params, "max_spread_bps", "10"),
            max_participation=_dec(params, "max_participation", "0.01"),
            cross_portfolio_max_exposure_pct=_dec(params, "cross_portfolio_max_exposure_pct", "50"),
            allowed_instruments=allowed_instruments,
            allowed_families_by_regime=allowed_families,
            kill_switch_on_drawdown=bool(params.get("kill_switch_on_drawdown", True)),
        )
