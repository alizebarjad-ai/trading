"""Backtest adapter that evaluates entries with the production Risk Kernel rules.

The adapter deliberately supplies a deterministic historical context and calls
`evaluate_rules` directly. It does not create signed execution decisions or
touch persistence, broker adapters, or live execution.
"""

from __future__ import annotations

import math
from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import NAMESPACE_URL, UUID, uuid5

from aat_core.config.constants import Mode, OrderSide
from aat_core.contracts.risk import TradeIntent
from aat_risk.context import InstrumentInfo, OpenPosition, RiskContext
from aat_risk.policy import DEFAULT_ALLOWED_FAMILIES_BY_REGIME, RiskPolicy
from aat_risk.rules import Evaluation, evaluate_rules

from aat_strategy_lab.costs import CostModel
from aat_strategy_lab.market_context import InstrumentMarketSpec


def _stable_uuid(value: str) -> UUID:
    try:
        return UUID(value)
    except ValueError:
        return uuid5(NAMESPACE_URL, f"aat-backtest:{value}")


def evaluate_backtest_entry(
    *,
    symbol: str,
    signal: dict[str, Any],
    signal_bar_ts: datetime,
    timeframe_seconds: int,
    family: str | None,
    regime: str,
    equity: float,
    start_equity: float,
    realized_pnl: float,
    unrealized_pnl: float,
    peak_equity: float,
    strategy_id: str,
    strategy_version: int,
    cost_model: CostModel,
    params: dict[str, Any],
    fx_rate: float,
    open_positions: list[dict[str, Any]],
    allowed_symbols: tuple[str, ...],
    instrument_spec: InstrumentMarketSpec | None = None,
) -> Evaluation:
    """Run the same R001-R020 policy pipeline used by the execution risk service."""
    selected_family = family or str(params.get("strategy_family", "mean_reversion"))
    policy_params = dict(params)
    policy_params["allowed_instruments"] = list(params.get("allowed_instruments", allowed_symbols))
    if family is None and "strategy_family" not in params:
        # Low-level engine callers may omit strategy metadata. Keep their tests
        # usable, while research runs always pass the generated strategy family.
        policy_params["allowed_families_by_regime"] = {
            key: list(dict.fromkeys((*values, selected_family)))
            for key, values in DEFAULT_ALLOWED_FAMILIES_BY_REGIME.items()
        }
    if "risk_per_trade_pct" not in policy_params:
        policy_params["risk_per_trade_pct"] = float(policy_params.get("risk_per_trade", 0.01)) * 100.0

    policy = RiskPolicy.from_params(
        policy_id=uuid5(NAMESPACE_URL, "aat-backtest-risk-policy"),
        version=1,
        params=policy_params,
    )
    strategy_uuid = _stable_uuid(strategy_id)
    instrument_uuid = uuid5(NAMESPACE_URL, f"aat-instrument:{symbol}")
    entry_price = Decimal(str(signal["entry_price"]))
    stop_price = Decimal(str(signal["stop_price"]))
    asset_class = cost_model.asset_class.strip().lower()
    if asset_class in {"forex", "gold"} and instrument_spec is None:
        raise ValueError(f"{asset_class} risk evaluation requires broker instrument specifications")
    if instrument_spec is not None:
        if instrument_spec.symbol.strip().upper() != symbol.strip().upper():
            raise ValueError("risk instrument specification symbol mismatch")
        if instrument_spec.venue.strip().lower() != cost_model.venue.strip().lower():
            raise ValueError("risk instrument specification venue mismatch")
        if (
            instrument_spec.contract_size is None
            or instrument_spec.contract_size <= 0
            or instrument_spec.tick_size is None
            or instrument_spec.tick_size <= 0
            or instrument_spec.volume_step is None
            or instrument_spec.volume_step <= 0
        ):
            raise ValueError(
                "risk instrument specification requires positive contract_size, tick_size and volume_step"
            )
        if not math.isclose(
            float(instrument_spec.contract_size), cost_model.contract_size, rel_tol=1e-9, abs_tol=1e-12
        ):
            raise ValueError("risk instrument contract_size conflicts with cost model")
        if not math.isclose(
            float(instrument_spec.volume_step), cost_model.lot_step, rel_tol=1e-9, abs_tol=1e-12
        ):
            raise ValueError("risk instrument volume_step conflicts with cost model lot_step")
        contract_size = Decimal(str(instrument_spec.contract_size))
        tick_size = Decimal(str(instrument_spec.tick_size))
        lot_step = Decimal(str(instrument_spec.volume_step))
        min_notional = Decimal(str(instrument_spec.min_notional))
    else:
        contract_size = Decimal(str(cost_model.contract_size))
        tick_size = Decimal("0.00000001")
        lot_step = Decimal(str(cost_model.lot_step))
        min_notional = Decimal("0")
    spread = max(Decimal(str(cost_model.spread_bps)), Decimal("0.000001"))
    half_spread = entry_price * spread / Decimal("20000")
    instrument = InstrumentInfo(
        symbol=symbol,
        asset_class=cost_model.asset_class,
        contract_size=contract_size,
        tick_size=tick_size,
        lot_step=lot_step,
        min_notional=min_notional,
        tradable=True,
        spread_bps=spread,
        bid=entry_price - half_spread,
        ask=entry_price + half_spread,
        spread_ts=signal_bar_ts,
        data_source="historical_backtest",
    )
    positions = tuple(
        OpenPosition(
            instrument_id=uuid5(NAMESPACE_URL, f"aat-instrument:{item['symbol']}"),
            symbol=str(item["symbol"]),
            family=str(item["family"]),
            strategy_id=_stable_uuid(str(item["strategy_id"])),
            side=str(item["side"]),
            quantity=Decimal(str(item["quantity"])),
            notional=Decimal(str(item["notional"])),
            open_risk=Decimal(str(item["open_risk"])),
        )
        for item in open_positions
    )
    intent = TradeIntent(
        portfolio_id=uuid5(NAMESPACE_URL, "aat-backtest-portfolio"),
        account_id=uuid5(NAMESPACE_URL, "aat-backtest-account"),
        mode=Mode.BACKTEST,
        strategy_id=strategy_uuid,
        strategy_version=max(1, strategy_version),
        instrument_id=instrument_uuid,
        side=OrderSide.BUY if signal["direction"] == "long" else OrderSide.SELL,
        signal_bar_ts=signal_bar_ts,
        entry_ref_price=entry_price,
        stop_price=stop_price,
        take_profit_price=(
            Decimal(str(signal["take_profit_price"])) if signal.get("take_profit_price") is not None else None
        ),
        as_of=signal_bar_ts,
        signal={"source": "historical_backtest"},
    )
    context = RiskContext(
        now=signal_bar_ts,
        environment="dev",
        portfolio_mode=Mode.BACKTEST,
        investor_kind="self",
        legal_activation=True,
        account_status="enabled",
        instrument=instrument,
        timeframe_seconds=max(1, timeframe_seconds),
        last_bar_ts=signal_bar_ts,
        deployment_active=True,
        deployment_mode="paper",
        strategy_family=selected_family,
        regime=regime,
        equity=Decimal(str(equity)),
        start_equity=Decimal(str(start_equity)),
        realized_pnl=Decimal(str(realized_pnl)),
        unrealized_pnl=Decimal(str(unrealized_pnl)),
        peak_equity=Decimal(str(peak_equity)),
        open_positions=positions,
        fx_rate_quote_to_base=Decimal(str(fx_rate)),
    )
    return evaluate_rules(intent, policy, context)
