"""Deterministic rule pipeline R001-R020 (docs/06 §2).

Rules run in the documented order. The first `reject` is final. `resize` rules
only shrink the quantity. Exit/reduce/flatten intents are checked against the
smaller subset (R001-R006, R011, R012). R018 is entry-only and is recorded as
non-blocking telemetry for risk-reducing exits; R007/R008 still record the halt state.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from aat_core.config.constants import IntentType, OrderSide, RiskVerdict
from aat_core.contracts.risk import RiskCheckResult, TradeIntent
from aat_core.symbols import normalize_symbol

from aat_risk.context import RiskContext
from aat_risk.cross_portfolio import check_cross_portfolio
from aat_risk.policy import RiskPolicy
from aat_risk.sizing import floor_to_step, notional_per_unit, position_size, risk_per_unit

ZERO = Decimal("0")


@dataclass(frozen=True)
class Evaluation:
    verdict: RiskVerdict
    reason_codes: list[str]
    approved_quantity: Decimal | None
    checks: list[RiskCheckResult]
    halted: bool


def _kill_switch_triggered(intent: TradeIntent, ctx: RiskContext) -> tuple[bool, list[str]]:
    hits: list[str] = []
    for ks in ctx.kill_switches:
        if ks.state != "triggered":
            continue
        if ks.scope == "global":
            hits.append("global")
        elif ks.scope == "portfolio" and ks.scope_ref == str(intent.portfolio_id):
            hits.append(f"portfolio:{ks.scope_ref}")
        elif ks.scope == "strategy" and ks.scope_ref == str(intent.strategy_id):
            hits.append(f"strategy:{ks.scope_ref}")
    return (bool(hits), hits)


def _daily_loss_breached(policy: RiskPolicy, ctx: RiskContext) -> tuple[bool, dict[str, Any]]:
    pnl = ctx.realized_pnl + ctx.unrealized_pnl
    limit = ctx.start_equity * policy.daily_loss_limit_pct / Decimal("100")
    return (
        pnl <= -limit,
        {
            "realized_pnl": str(ctx.realized_pnl),
            "unrealized_pnl": str(ctx.unrealized_pnl),
            "start_equity": str(ctx.start_equity),
            "daily_loss_limit": str(limit),
        },
    )


def _drawdown_pct(ctx: RiskContext) -> Decimal:
    if ctx.peak_equity <= 0:
        return ZERO
    return (ctx.peak_equity - ctx.equity) / ctx.peak_equity * Decimal("100")


def evaluate_rules(intent: TradeIntent, policy: RiskPolicy, ctx: RiskContext) -> Evaluation:
    checks: list[RiskCheckResult] = []
    inst = ctx.instrument
    is_entry = intent.intent_type is IntentType.ENTRY
    is_exit = not is_entry
    side_sign = Decimal("1") if intent.side is OrderSide.BUY else Decimal("-1")

    def reject(code: str, inputs: dict[str, Any], detail: str | None = None) -> Evaluation:
        checks.append(RiskCheckResult(code=code, result="reject", inputs=inputs, detail=detail))
        return Evaluation(RiskVerdict.REJECT, [code], None, checks, halted)

    def pass_check(code: str, inputs: dict[str, Any], detail: str | None = None) -> None:
        checks.append(RiskCheckResult(code=code, result="pass", inputs=inputs, detail=detail))

    halted = False

    # R001 INSTRUMENT_ALLOWED
    r001_ok = inst.tradable and normalize_symbol(inst.symbol) in {
        normalize_symbol(s) for s in policy.allowed_instruments
    }
    if not r001_ok:
        return reject("R001", {"symbol": inst.symbol, "tradable": inst.tradable})
    pass_check("R001", {"symbol": inst.symbol})

    # R002 MARKET_OPEN (also fails when venue connectivity is lost)
    if not ctx.market_open or not ctx.connectivity_ok:
        return reject("R002", {"market_open": ctx.market_open, "connectivity_ok": ctx.connectivity_ok})
    pass_check("R002", {"market_open": ctx.market_open})

    # R003 MODE_MATCH
    r003_ok = intent.mode == ctx.portfolio_mode and (
        ctx.environment == "dev" or intent.mode.value == ctx.environment
    )
    if not r003_ok:
        return reject(
            "R003",
            {
                "intent_mode": intent.mode.value,
                "portfolio_mode": ctx.portfolio_mode.value,
                "environment": ctx.environment,
            },
        )
    pass_check("R003", {"mode": intent.mode.value, "environment": ctx.environment})

    # R004 ACCOUNT_ENABLED
    if ctx.account_status != "enabled":
        return reject("R004", {"account_status": ctx.account_status})
    pass_check("R004", {"account_status": ctx.account_status})

    # R005 LEGAL_LOCK
    legal_locked = (
        intent.mode.value == "live" and ctx.investor_kind == "third_party" and not ctx.legal_activation
    )
    if legal_locked:
        return reject(
            "R005",
            {"mode": intent.mode.value, "investor_kind": ctx.investor_kind, "legal_activation": False},
        )
    pass_check(
        "R005",
        {
            "mode": intent.mode.value,
            "investor_kind": ctx.investor_kind,
            "legal_activation": ctx.legal_activation,
        },
    )

    # R006 KILL_SWITCH
    ks_hit, ks_hits = _kill_switch_triggered(intent, ctx)
    if ks_hit and is_entry:
        return reject("R006", {"triggered": ks_hits})
    pass_check(
        "R006",
        {"triggered": ks_hits, "exit_allowed": is_exit},
        "R006_EXIT_REDUCES_RISK" if ks_hit and is_exit else None,
    )

    # R007 DAILY_LOSS_LIMIT (halts new entries; exits remain allowed)
    r007_breach, r007_inputs = _daily_loss_breached(policy, ctx)
    if r007_breach:
        halted = True
        if is_entry:
            return reject("R007", r007_inputs, "R007_DAILY_LOSS_LIMIT")
        pass_check("R007", {**r007_inputs, "breach": True, "exit_allowed": True})
    else:
        pass_check("R007", r007_inputs)

    # R008 DRAWDOWN_STOP (halts new entries; exits remain allowed)
    dd = _drawdown_pct(ctx)
    r008_inputs = {
        "drawdown_pct": str(dd),
        "drawdown_stop_pct": str(policy.drawdown_stop_pct),
        "peak_equity": str(ctx.peak_equity),
        "equity": str(ctx.equity),
    }
    r008_breach = dd >= policy.drawdown_stop_pct
    if r008_breach:
        halted = True
        if is_entry:
            return reject("R008", r008_inputs, "R008_DRAWDOWN_STOP")
        pass_check("R008", {**r008_inputs, "breach": True, "exit_allowed": True})
    else:
        pass_check("R008", r008_inputs)

    # ---------------- exit / reduce / flatten path ----------------
    if is_exit:
        # R011 is an entry-admission control; an existing position must remain closable.
        pass_check(
            "R011",
            {
                "deployment_active": ctx.deployment_active,
                "deployment_mode": ctx.deployment_mode,
                "exit_allowed": True,
            },
            "R011_EXIT_ALLOWED_WHEN_DEPLOYMENT_INACTIVE" if not ctx.deployment_active else None,
        )

        # R012 SIGNAL_VALIDITY
        max_age_s = policy.max_exit_decision_age_s
        plan_age = (ctx.now - intent.as_of).total_seconds()
        bar_age = (ctx.now - ctx.last_bar_ts).total_seconds() if ctx.last_bar_ts is not None else None
        bar_is_fresh = (
            ctx.last_bar_ts is not None
            and intent.signal_bar_ts == ctx.last_bar_ts
            and bar_age is not None
            and bar_age <= policy.max_bar_staleness_bars * ctx.timeframe_seconds
        )
        r012_ok = 0 <= plan_age <= max_age_s and (bar_is_fresh or intent.emergency_exit)
        r012_inputs = {
            "last_bar_ts": ctx.last_bar_ts.isoformat() if ctx.last_bar_ts else None,
            "signal_bar_ts": intent.signal_bar_ts.isoformat(),
            "bar_age_s": bar_age,
            "plan_age_s": plan_age,
            "max_age_s": max_age_s,
            "emergency_exit": intent.emergency_exit,
        }
        if not r012_ok:
            return reject("R012", r012_inputs, "R012_SIGNAL_VALIDITY")
        pass_check("R012", r012_inputs)

        # R018 is an entry-admission guard. Risk-reducing exits must remain possible
        # when spread/book data is missing, stale or unusually wide. Preserve any
        # available observation for audit, but never reject an exit on R018.
        exit_spread_inputs = {
            "spread_bps": str(inst.spread_bps) if inst.spread_bps is not None else None,
            "bid": str(inst.bid) if inst.bid is not None else None,
            "ask": str(inst.ask) if inst.ask is not None else None,
            "spread_ts": inst.spread_ts.isoformat() if inst.spread_ts is not None else None,
            "enforcement": "entry_only",
            "risk_reducing_exit": True,
        }
        pass_check("R018", exit_spread_inputs, "R018_EXIT_BYPASS")

        qty = intent.requested_quantity
        if intent.intent_type is IntentType.FLATTEN:
            matching = [
                p
                for p in ctx.open_positions
                if p.position_id == intent.position_id
                and p.instrument_id == intent.instrument_id
                and p.strategy_id == intent.strategy_id
            ]
            if len(matching) != 1:
                return reject(
                    "R013",
                    {"position_id": str(intent.position_id), "matches": len(matching)},
                    "R013_FLATTEN_POSITION_NOT_FOUND_OR_AMBIGUOUS",
                )
            position = matching[0]
            expected_side = OrderSide.SELL if position.side == "long" else OrderSide.BUY
            if intent.side is not expected_side:
                return reject(
                    "R013",
                    {
                        "position_id": str(intent.position_id),
                        "position_side": position.side,
                        "intent_side": intent.side.value,
                    },
                    "R013_FLATTEN_SIDE_MISMATCH",
                )
            if qty is None or qty <= ZERO or qty > position.quantity:
                return reject(
                    "R013",
                    {"requested_quantity": str(qty), "open_quantity": str(position.quantity)},
                    "R013_FLATTEN_QUANTITY_EXCEEDS_POSITION",
                )
        elif qty is None:
            matching = [p for p in ctx.open_positions if p.strategy_id == intent.strategy_id]
            if len(matching) == 1:
                qty = matching[0].quantity
        if qty is None or qty <= ZERO:
            return reject("R013", {"requested_quantity": None}, "R013_NO_QUANTITY")
        return Evaluation(RiskVerdict.APPROVE, [], qty, checks, halted)

    # ---------------- entry path ----------------
    # R009 DRAWDOWN_WARNING (half size; enters only reduced until review)
    half_factor = Decimal("1")
    resize_codes: list[str] = []
    if dd >= policy.drawdown_warning_pct:
        half_factor = Decimal("0.5")
        checks.append(
            RiskCheckResult(
                code="R009",
                result="resize",
                inputs={
                    "drawdown_pct": str(dd),
                    "drawdown_warning_pct": str(policy.drawdown_warning_pct),
                },
                detail="R009_DRAWDOWN_WARNING",
            )
        )
    else:
        pass_check(
            "R009", {"drawdown_pct": str(dd), "drawdown_warning_pct": str(policy.drawdown_warning_pct)}
        )

    # R010 REGIME_BLOCK
    allowed_families = policy.allowed_families_by_regime.get(ctx.regime, ())
    r010_ok = ctx.regime != "crisis_shock" and ctx.strategy_family in allowed_families
    if not r010_ok:
        return reject(
            "R010",
            {
                "regime": ctx.regime,
                "strategy_family": ctx.strategy_family,
                "allowed_families": list(allowed_families),
            },
        )
    pass_check("R010", {"regime": ctx.regime, "strategy_family": ctx.strategy_family})

    # R011 STRATEGY_DEPLOYMENT
    if not ctx.deployment_active:
        return reject("R011", {"deployment_active": False})
    if ctx.deployment_mode == "paper" and intent.mode.value == "live":
        return reject("R011", {"deployment_mode": "paper", "intent_mode": "live"})
    pass_check("R011", {"deployment_active": True, "deployment_mode": ctx.deployment_mode})

    # R012 SIGNAL_VALIDITY
    max_age_s = policy.max_decision_age_s
    plan_age = (ctx.now - intent.as_of).total_seconds()
    bar_age = (ctx.now - ctx.last_bar_ts).total_seconds() if ctx.last_bar_ts is not None else None
    r012_ok = (
        ctx.last_bar_ts is not None
        and intent.signal_bar_ts == ctx.last_bar_ts
        and bar_age is not None
        and bar_age <= policy.max_bar_staleness_bars * ctx.timeframe_seconds
        and 0 <= plan_age <= max_age_s
    )
    r012_inputs = {
        "last_bar_ts": ctx.last_bar_ts.isoformat() if ctx.last_bar_ts else None,
        "signal_bar_ts": intent.signal_bar_ts.isoformat(),
        "bar_age_s": bar_age,
        "plan_age_s": plan_age,
        "max_age_s": max_age_s,
    }
    if not r012_ok:
        return reject("R012", r012_inputs, "R012_SIGNAL_VALIDITY")
    pass_check("R012", r012_inputs)

    if intent.stop_price is None:
        return reject("R013", {"stop_price": None}, "R013_STOP_REQUIRED")

    entry = intent.entry_ref_price
    stop = intent.stop_price
    per_unit_risk = risk_per_unit(
        entry_price=entry,
        stop_price=stop,
        contract_size=inst.contract_size,
        fx_rate_quote_to_base=ctx.fx_rate_quote_to_base,
    )
    price_per_lot = notional_per_unit(
        entry_price=entry,
        contract_size=inst.contract_size,
        fx_rate_quote_to_base=ctx.fx_rate_quote_to_base,
    )

    def below_min(qty: Decimal) -> bool:
        if qty <= ZERO:
            return True
        if qty < inst.lot_step:
            return True
        return qty * price_per_lot < inst.min_notional

    def floor_qty(value: Decimal) -> Decimal:
        return floor_to_step(value, inst.lot_step)

    # R013 PER_TRADE_RISK
    if intent.requested_quantity is not None:
        desired = floor_qty(intent.requested_quantity)
    else:
        desired = position_size(
            equity=ctx.equity,
            risk_pct=policy.risk_per_trade_pct,
            entry_price=entry,
            stop_price=stop,
            contract_size=inst.contract_size,
            lot_step=inst.lot_step,
            fx_rate_quote_to_base=ctx.fx_rate_quote_to_base,
        )
    if half_factor != Decimal("1"):
        desired = floor_qty(desired * half_factor)
        resize_codes.append("R009")

    max_risk_amount = ctx.equity * policy.max_risk_per_trade_pct / Decimal("100")
    cap_by_risk = floor_qty(max_risk_amount / per_unit_risk)
    r013_inputs = {
        "desired_qty": str(desired),
        "max_risk_amount": str(max_risk_amount),
        "risk_per_unit": str(per_unit_risk),
        "cap_by_risk_qty": str(cap_by_risk),
    }
    if desired > cap_by_risk:
        desired = cap_by_risk
        if "R013" not in resize_codes:
            resize_codes.append("R013")
        checks.append(
            RiskCheckResult(code="R013", result="resize", inputs=r013_inputs, detail="R013_PER_TRADE_RISK")
        )
    else:
        pass_check("R013", r013_inputs)
    if below_min(desired):
        return reject(
            "R013",
            {**r013_inputs, "qty": str(desired)},
            "R013_BELOW_MIN_SIZE",
        )

    # R014 OPEN_RISK_CAP
    open_risk = sum((p.open_risk for p in ctx.open_positions), ZERO) + ctx.reserved_risk
    max_open_risk = ctx.equity * policy.max_open_risk_pct / Decimal("100")
    remaining_risk = max_open_risk - open_risk
    new_risk = desired * per_unit_risk
    r014_inputs = {
        "open_risk": str(open_risk),
        "reserved_risk": str(ctx.reserved_risk),
        "max_open_risk": str(max_open_risk),
        "new_risk": str(new_risk),
    }
    if new_risk > remaining_risk:
        cap = floor_qty(remaining_risk / per_unit_risk) if remaining_risk > ZERO else ZERO
        if cap <= ZERO:
            return reject("R014", r014_inputs, "R014_OPEN_RISK_CAP")
        desired = min(desired, cap)
        resize_codes.append("R014")
        checks.append(
            RiskCheckResult(code="R014", result="resize", inputs=r014_inputs, detail="R014_OPEN_RISK_CAP")
        )
        if below_min(desired):
            return reject("R013", {"qty": str(desired)}, "R013_BELOW_MIN_SIZE")
    else:
        pass_check("R014", r014_inputs)

    # R015 LEVERAGE_CAP (max_leverage=0 means cash only: notional <= equity)
    notional_cap = ctx.equity * (Decimal("1") + policy.max_leverage)
    notional = desired * price_per_lot
    r015_inputs = {
        "notional": str(notional),
        "notional_cap": str(notional_cap),
        "max_leverage": str(policy.max_leverage),
    }
    if notional > notional_cap:
        cap = floor_qty(notional_cap / price_per_lot)
        if cap <= ZERO:
            return reject("R015", r015_inputs, "R015_LEVERAGE_CAP")
        desired = min(desired, cap)
        resize_codes.append("R015")
        checks.append(
            RiskCheckResult(code="R015", result="resize", inputs=r015_inputs, detail="R015_LEVERAGE_CAP")
        )
        if below_min(desired):
            return reject("R013", {"qty": str(desired)}, "R013_BELOW_MIN_SIZE")
    else:
        pass_check("R015", r015_inputs)

    # R016 CONCENTRATION (instrument and strategy family)
    existing_instrument_notional = sum(
        (p.notional for p in ctx.open_positions if p.symbol == inst.symbol), ZERO
    )
    existing_family_notional = sum(
        (p.notional for p in ctx.open_positions if p.family == ctx.strategy_family), ZERO
    )
    instr_room = (
        ctx.equity * policy.max_instrument_concentration_pct / Decimal("100") - existing_instrument_notional
    )
    family_room = ctx.equity * policy.max_family_concentration_pct / Decimal("100") - existing_family_notional
    room_notional = min(instr_room, family_room)
    r016_inputs = {
        "existing_instrument_notional": str(existing_instrument_notional),
        "existing_family_notional": str(existing_family_notional),
        "instrument_room": str(instr_room),
        "family_room": str(family_room),
        "desired_notional": str(desired * price_per_lot),
    }
    if desired * price_per_lot > room_notional:
        cap = floor_qty(room_notional / price_per_lot) if room_notional > ZERO else ZERO
        if cap <= ZERO:
            return reject("R016", r016_inputs, "R016_CONCENTRATION")
        desired = min(desired, cap)
        resize_codes.append("R016")
        checks.append(
            RiskCheckResult(code="R016", result="resize", inputs=r016_inputs, detail="R016_CONCENTRATION")
        )
        if below_min(desired):
            return reject("R013", {"qty": str(desired)}, "R013_BELOW_MIN_SIZE")
    else:
        pass_check("R016", r016_inputs)

    # R017 CORRELATION_CAP
    cluster = set(ctx.correlation_cluster) | {inst.symbol}
    correlated_notional = sum((p.notional for p in ctx.open_positions if p.symbol in cluster), ZERO)
    corr_room = ctx.equity * policy.max_correlated_exposure_pct / Decimal("100") - correlated_notional
    r017_inputs = {
        "cluster": sorted(cluster),
        "correlated_notional": str(correlated_notional),
        "correlated_room": str(corr_room),
        "desired_notional": str(desired * price_per_lot),
    }
    if desired * price_per_lot > corr_room:
        cap = floor_qty(corr_room / price_per_lot) if corr_room > ZERO else ZERO
        if cap <= ZERO:
            return reject("R017", r017_inputs, "R017_CORRELATION_CAP")
        desired = min(desired, cap)
        resize_codes.append("R017")
        checks.append(
            RiskCheckResult(code="R017", result="resize", inputs=r017_inputs, detail="R017_CORRELATION_CAP")
        )
        if below_min(desired):
            return reject("R013", {"qty": str(desired)}, "R013_BELOW_MIN_SIZE")
    else:
        pass_check("R017", r017_inputs)

    # R018 LIQUIDITY_SPREAD
    r018_inputs: dict[str, Any] = {
        "spread_bps": str(inst.spread_bps) if inst.spread_bps is not None else None,
        "max_spread_bps": str(policy.max_spread_bps),
        "order_volume": str(desired * inst.contract_size),
        "avg_bar_volume": str(inst.avg_bar_volume) if inst.avg_bar_volume is not None else None,
        "max_participation": str(policy.max_participation),
    }
    if inst.spread_bps is None:
        return reject("R018", r018_inputs, "R018_NO_SPREAD")
    if inst.bid is None or inst.ask is None:
        return reject("R018", r018_inputs, "R018_NO_BOOK")
    try:
        if not inst.bid.is_finite() or not inst.ask.is_finite() or not inst.spread_bps.is_finite():
            return reject("R018", r018_inputs, "R018_NONFINITE")
    except Exception:
        return reject("R018", r018_inputs, "R018_NONFINITE")
    if inst.bid <= 0 or inst.ask <= 0:
        return reject("R018", r018_inputs, "R018_NONPOSITIVE")
    if not (inst.bid < inst.ask):
        return reject("R018", r018_inputs, "R018_INVALID_BOOK")
    if inst.spread_ts is None:
        return reject("R018", r018_inputs, "R018_NO_SPREAD_TS")
    if inst.spread_ts > ctx.now:
        return reject("R018", r018_inputs, "R018_FUTURE_TS")
    if (ctx.now - inst.spread_ts).total_seconds() > policy.max_spread_age_s:
        return reject("R018", r018_inputs, "R018_STALE_SPREAD")
    mid = (inst.bid + inst.ask) / Decimal("2")
    if mid > 0:
        computed_bps = (inst.ask - inst.bid) / mid * Decimal("10000")
        if abs(computed_bps - inst.spread_bps) > Decimal("1"):
            return reject("R018", r018_inputs, "R018_SPREAD_MISMATCH")
    if inst.spread_bps > policy.max_spread_bps:
        return reject("R018", r018_inputs, "R018_SPREAD")
    if (
        inst.avg_bar_volume is not None
        and inst.avg_bar_volume > ZERO
        and desired * inst.contract_size > policy.max_participation * inst.avg_bar_volume
    ):
        return reject("R018", r018_inputs, "R018_PARTICIPATION")
    pass_check("R018", r018_inputs)

    # R019 DUPLICATE
    same_direction_side = "long" if side_sign > 0 else "short"
    open_same = [
        p
        for p in ctx.open_positions
        if p.strategy_id == intent.strategy_id
        and p.instrument_id == intent.instrument_id
        and p.side == same_direction_side
    ]
    duplicate_key = intent.idempotency_key in ctx.seen_idempotency_keys
    duplicate_position = bool(open_same) and not ctx.allow_pyramid
    if duplicate_key or duplicate_position:
        return reject(
            "R019",
            {"duplicate_key": duplicate_key, "duplicate_position": duplicate_position},
            "R019_DUPLICATE",
        )
    pass_check("R019", {"duplicate_key": False, "duplicate_position": False})

    # R020 PROTECTIVE_ORDER
    stop_distance = abs(entry - stop)
    right_side = stop < entry if side_sign > 0 else stop > entry
    far_enough = stop_distance >= inst.tick_size
    if not right_side or not far_enough:
        return reject(
            "R020",
            {
                "side": intent.side.value,
                "entry_ref_price": str(entry),
                "stop_price": str(stop),
                "tick_size": str(inst.tick_size),
                "right_side": right_side,
                "far_enough": far_enough,
            },
            "R020_PROTECTIVE_ORDER",
        )
    pass_check("R020", {"entry_ref_price": str(entry), "stop_price": str(stop)})

    # R021 CROSS_PORTFOLIO_EXPOSURE (docs/06 §8; exits return above and skip this cap)
    cross_check = check_cross_portfolio(
        desired * price_per_lot, ctx.cross_portfolio, policy.cross_portfolio_max_exposure_pct
    )
    if not cross_check.passed:
        return reject("R021", cross_check.inputs, "R021_CROSS_PORTFOLIO_EXPOSURE")
    pass_check("R021", cross_check.inputs)

    verdict = RiskVerdict.RESIZE if resize_codes else RiskVerdict.APPROVE
    return Evaluation(verdict, resize_codes if resize_codes else [], desired, checks, halted)


def feed_disruption_detected(ctx: RiskContext, policy: RiskPolicy) -> bool:
    """Independent feed-disruption detector (docs/06 emergency-flatten path).

    Returns True when the last bar is older than ``feed_staleness_threshold_bars``
    bar-periods, or no bar has ever been observed. This is intentionally
    separate from the per-decision staleness check so a disruption can trigger
    an emergency flatten even when no new order is being evaluated.
    """
    if ctx.last_bar_ts is None:
        return True
    if ctx.timeframe_seconds <= 0:
        return False
    age_s = (ctx.now - ctx.last_bar_ts).total_seconds()
    threshold_s = policy.feed_staleness_threshold_bars * ctx.timeframe_seconds
    return age_s > threshold_s
