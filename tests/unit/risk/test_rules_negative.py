"""Negative tests for R001-R020 (docs/06 §2, docs/08 §3).

Every rule has at least one reject/resize scenario and a boundary case.
Acceptance criterion: 100% of disallowed intents are rejected.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from uuid import uuid4

from aat_core.config.constants import IntentType, Mode, OrderSide, RiskVerdict
from aat_risk.context import RiskContext
from aat_risk.rules import Evaluation, evaluate_rules

from tests.unit.risk.risk_helpers import (
    BAR_TS,
    INSTRUMENT_ID,
    NOW,
    STRATEGY_ID,
    kill_switch,
    make_ctx,
    make_instrument,
    make_intent,
    make_policy,
    open_position,
)


def check_result(evaluation: Evaluation, code: str) -> str | None:
    for check in evaluation.checks:
        if check.code == code:
            return check.result
    return None


def assert_reject(evaluation: Evaluation, code: str) -> None:
    assert evaluation.verdict is RiskVerdict.REJECT
    assert evaluation.approved_quantity is None
    assert code in evaluation.reason_codes


# ---------- baseline sanity ----------


def test_baseline_entry_is_approved_by_all_rules() -> None:
    ev = evaluate_rules(make_intent(), make_policy(), make_ctx())
    assert ev.verdict is RiskVerdict.APPROVE
    assert ev.approved_quantity == Decimal("83")
    assert ev.reason_codes == []
    assert [c.code for c in ev.checks] == [f"R{i:03d}" for i in range(1, 22)]
    assert all(c.result == "pass" for c in ev.checks)


# ---------- R001 .. R006 ----------


def test_r001_instrument_not_allowed() -> None:
    ev = evaluate_rules(make_intent(), make_policy(), make_ctx(instrument=make_instrument(symbol="DOGE-USD")))
    assert_reject(ev, "R001")
    ev2 = evaluate_rules(make_intent(), make_policy(), make_ctx(instrument=make_instrument(tradable=False)))
    assert_reject(ev2, "R001")


def test_r002_market_closed_or_disconnected() -> None:
    assert_reject(evaluate_rules(make_intent(), make_policy(), make_ctx(market_open=False)), "R002")
    assert_reject(evaluate_rules(make_intent(), make_policy(), make_ctx(connectivity_ok=False)), "R002")


def test_r003_mode_mismatch() -> None:
    ev = evaluate_rules(make_intent(mode=Mode.LIVE), make_policy(), make_ctx())
    assert_reject(ev, "R003")
    # environment "paper" with paper intent matches
    ev_ok = evaluate_rules(make_intent(), make_policy(), make_ctx(environment="paper"))
    assert ev_ok.verdict is RiskVerdict.APPROVE


def test_r004_account_not_enabled() -> None:
    assert_reject(evaluate_rules(make_intent(), make_policy(), make_ctx(account_status="read_only")), "R004")
    assert_reject(evaluate_rules(make_intent(), make_policy(), make_ctx(account_status="disabled")), "R004")


def live_ctx(**overrides: object) -> RiskContext:
    base: dict[str, object] = {
        "environment": "live",
        "portfolio_mode": Mode.LIVE,
        "deployment_mode": "live",
        "investor_kind": "third_party",
        "legal_activation": False,
    }
    base.update(overrides)
    return make_ctx(**base)


def test_r005_legal_lock_blocks_third_party_live() -> None:
    intent = make_intent(mode=Mode.LIVE)
    ev = evaluate_rules(intent, make_policy(), live_ctx())  # type: ignore[arg-type]
    assert_reject(ev, "R005")
    # boundary: legal_activation=True passes R005 and the rest of the pipeline
    ev_ok = evaluate_rules(intent, make_policy(), live_ctx(legal_activation=True))  # type: ignore[arg-type]
    assert ev_ok.verdict is RiskVerdict.APPROVE
    assert check_result(ev_ok, "R005") == "pass"


def test_r006_kill_switch_blocks_matching_scopes() -> None:
    intent = make_intent()
    for ks in (
        kill_switch("global", None),
        kill_switch("portfolio"),
        kill_switch("strategy", str(STRATEGY_ID)),
    ):
        ev = evaluate_rules(intent, make_policy(), make_ctx(kill_switches=(ks,)))
        assert_reject(ev, "R006")
    # boundary: another portfolio's switch does not block
    other = kill_switch("portfolio", "00000000-0000-0000-0000-000000000999")
    ev_ok = evaluate_rules(intent, make_policy(), make_ctx(kill_switches=(other,)))
    assert ev_ok.verdict is RiskVerdict.APPROVE


# ---------- R007 .. R010 ----------


def test_r007_daily_loss_limit_boundary() -> None:
    intent = make_intent()
    policy = make_policy()
    # 1% of 100,000 = 1,000 => pnl == -1000 rejects (<=), -999.99 passes
    ev = evaluate_rules(intent, policy, make_ctx(realized_pnl=Decimal("-1000")))
    assert_reject(ev, "R007")
    assert ev.halted is True
    assert check_result(ev, "R007") == "reject"
    ev_ok = evaluate_rules(intent, policy, make_ctx(realized_pnl=Decimal("-999.99")))
    assert ev_ok.verdict is RiskVerdict.APPROVE
    assert check_result(ev_ok, "R007") == "pass"


def test_r008_drawdown_stop_boundary_and_halt_flag() -> None:
    policy = make_policy()
    intent = make_intent()
    # drawdown exactly 10% -> reject
    ev = evaluate_rules(intent, policy, make_ctx(equity=Decimal("90000"), peak_equity=Decimal("100000")))
    assert_reject(ev, "R008")
    assert ev.halted is True
    # just below 10% passes R008 (and only halves via R009 warning)
    ev_ok = evaluate_rules(
        intent, policy, make_ctx(equity=Decimal("90000.01"), peak_equity=Decimal("100000"))
    )
    assert ev_ok.verdict is RiskVerdict.RESIZE
    assert check_result(ev_ok, "R008") == "pass"
    assert "R008" not in ev_ok.reason_codes


def test_r009_drawdown_warning_halves_quantity() -> None:
    policy = make_policy()
    intent = make_intent()
    ev = evaluate_rules(intent, policy, make_ctx(equity=Decimal("95000"), peak_equity=Decimal("100000")))
    assert ev.verdict is RiskVerdict.RESIZE
    assert ev.reason_codes == ["R009"]
    assert ev.approved_quantity == Decimal("39")  # 0.25% of 95,000 / 3 = 79 -> half = 39
    assert check_result(ev, "R009") == "resize"
    # below 5% warning boundary: no resize
    ev_ok = evaluate_rules(
        intent, policy, make_ctx(equity=Decimal("95000.01"), peak_equity=Decimal("100000"))
    )
    assert ev_ok.verdict is RiskVerdict.APPROVE
    assert ev_ok.approved_quantity == Decimal("79")


def test_r010_regime_block() -> None:
    policy = make_policy()
    intent = make_intent()
    assert_reject(evaluate_rules(intent, policy, make_ctx(regime="crisis_shock")), "R010")
    assert_reject(evaluate_rules(intent, policy, make_ctx(regime="sideways")), "R010")
    # boundary: bull allows trend_following
    ev_ok = evaluate_rules(intent, policy, make_ctx(regime="bull"))
    assert check_result(ev_ok, "R010") == "pass"


# ---------- R011 .. R012 ----------


def test_r011_strategy_deployment_gate() -> None:
    policy = make_policy()
    intent = make_intent()
    assert_reject(evaluate_rules(intent, policy, make_ctx(deployment_active=False)), "R011")
    live_intent = make_intent(mode=Mode.LIVE)
    ctx = live_ctx(deployment_mode="paper", investor_kind="self")  # type: ignore[arg-type]
    assert_reject(evaluate_rules(live_intent, policy, ctx), "R011")


def test_r012_signal_validity() -> None:
    policy = make_policy()
    # missing last bar
    assert_reject(evaluate_rules(make_intent(), policy, make_ctx(last_bar_ts=None)), "R012")
    # signal bar does not match the last closed bar
    stale_bar = make_intent(signal_bar_ts=BAR_TS - timedelta(hours=1))
    assert_reject(evaluate_rules(stale_bar, policy, make_ctx()), "R012")
    # plan older than max_decision_age_s (30s)
    ev_age = evaluate_rules(make_intent(), policy, make_ctx(now=NOW + timedelta(seconds=31)))
    assert_reject(ev_age, "R012")
    # boundary: exactly 30s old passes
    ev_ok = evaluate_rules(make_intent(), policy, make_ctx(now=NOW + timedelta(seconds=30)))
    assert check_result(ev_ok, "R012") == "pass"
    # last closed bar older than 2 bars (7200s)
    now = BAR_TS + timedelta(seconds=7201)
    intent = make_intent(as_of=now - timedelta(seconds=1))
    assert_reject(evaluate_rules(intent, policy, make_ctx(now=now)), "R012")


def test_signed_emergency_flatten_is_position_bound_and_survives_entry_halts() -> None:
    position_id = uuid4()
    intent = make_intent(
        intent_type=IntentType.FLATTEN,
        side=OrderSide.SELL,
        stop_price=None,
        requested_quantity=Decimal("1"),
        position_id=position_id,
        emergency_exit=True,
    )
    position = open_position(
        position_id=position_id,
        instrument_id=INSTRUMENT_ID,
        strategy_id=STRATEGY_ID,
        side="long",
        quantity=Decimal("2"),
    )
    ctx = make_ctx(
        open_positions=(position,),
        kill_switches=(kill_switch("global", None),),
        deployment_active=False,
        last_bar_ts=None,
    )
    ev = evaluate_rules(intent, make_policy(), ctx)
    assert ev.verdict is RiskVerdict.APPROVE
    assert ev.approved_quantity == Decimal("1")
    assert check_result(ev, "R006") == "pass"
    assert check_result(ev, "R011") == "pass"
    assert check_result(ev, "R012") == "pass"


def test_flatten_rejects_wrong_position_side_and_excess_quantity() -> None:
    position_id = __import__("uuid").uuid4()
    base = {
        "intent_type": IntentType.FLATTEN,
        "side": OrderSide.SELL,
        "stop_price": None,
        "requested_quantity": Decimal("3"),
        "position_id": position_id,
    }
    position = open_position(
        position_id=position_id,
        instrument_id=INSTRUMENT_ID,
        strategy_id=STRATEGY_ID,
        side="long",
        quantity=Decimal("2"),
    )
    ev = evaluate_rules(make_intent(**base), make_policy(), make_ctx(open_positions=(position,)))
    assert_reject(ev, "R013")

    wrong_side = make_intent(**{**base, "side": OrderSide.BUY, "requested_quantity": Decimal("1")})
    ev_side = evaluate_rules(wrong_side, make_policy(), make_ctx(open_positions=(position,)))
    assert_reject(ev_side, "R013")

    wrong_position = make_intent(
        **{**base, "position_id": __import__("uuid").uuid4(), "requested_quantity": Decimal("1")}
    )
    ev_position = evaluate_rules(wrong_position, make_policy(), make_ctx(open_positions=(position,)))
    assert_reject(ev_position, "R013")


# ---------- R013 .. R017 ----------


def test_r013_per_trade_risk_resize_and_min_size() -> None:
    policy = make_policy()
    # request far above 0.5% cap -> resize down to risk cap (then R016 cap applies)
    ev = evaluate_rules(make_intent(requested_quantity=Decimal("1000")), policy, make_ctx())
    assert ev.verdict is RiskVerdict.RESIZE
    assert "R013" in ev.reason_codes
    assert check_result(ev, "R013") == "resize"
    # boundary: requested risk == exactly max risk (0.5% of 90,000 = 450 => 150 shares * 3)
    ctx = make_ctx(equity=Decimal("90000"), start_equity=Decimal("90000"), peak_equity=Decimal("90000"))
    ev_ok = evaluate_rules(make_intent(requested_quantity=Decimal("150")), policy, ctx)
    assert check_result(ev_ok, "R013") == "pass"
    # below minimum notional -> reject
    ctx_min = make_ctx(instrument=make_instrument(min_notional=Decimal("20000")))
    ev_min = evaluate_rules(make_intent(), policy, ctx_min)
    assert_reject(ev_min, "R013")
    assert ev_min.checks[-1].detail == "R013_BELOW_MIN_SIZE"
    # quantity rounds to zero -> reject
    ev_zero = evaluate_rules(make_intent(requested_quantity=Decimal("0.4")), policy, make_ctx())
    assert_reject(ev_zero, "R013")


def test_r014_open_risk_cap() -> None:
    policy = make_policy()
    intent = make_intent()
    # boundary: 1750 open risk + 249 new = 1999 <= 2000 -> passes
    ok_pos = open_position(open_risk=Decimal("1750"))
    ev_ok = evaluate_rules(intent, policy, make_ctx(open_positions=(ok_pos,)))
    assert check_result(ev_ok, "R014") == "pass"
    # resize: 1990 open -> 10 USD room -> floor(10/3) = 3 shares
    ev = evaluate_rules(intent, policy, make_ctx(open_positions=(open_position(open_risk=Decimal("1990")),)))
    assert ev.verdict is RiskVerdict.RESIZE
    assert ev.reason_codes == ["R014"]
    assert ev.approved_quantity == Decimal("3")
    # reject: cap fully consumed
    ev_reject = evaluate_rules(
        intent, policy, make_ctx(open_positions=(open_position(open_risk=Decimal("2000")),))
    )
    assert_reject(ev_reject, "R014")


def test_r015_leverage_cap() -> None:
    policy = make_policy()
    # resize: 83 shares * 1500 = 124,500 > equity 100,000 -> capped at 66 shares
    ev = evaluate_rules(
        make_intent(entry_ref_price=Decimal("1500"), stop_price=Decimal("1497")), policy, make_ctx()
    )
    assert ev.verdict is RiskVerdict.RESIZE
    assert "R015" in ev.reason_codes
    assert check_result(ev, "R015") == "resize"
    # reject: notional cap smaller than one lot step -> zero quantity
    ctx_small = make_ctx(equity=Decimal("100"), start_equity=Decimal("100"), peak_equity=Decimal("100"))
    ev_reject = evaluate_rules(
        make_intent(entry_ref_price=Decimal("150"), stop_price=Decimal("149.99")), policy, ctx_small
    )
    assert_reject(ev_reject, "R015")
    # policy hard floor: max_leverage can never exceed 0
    assert make_policy(max_leverage="5").max_leverage == Decimal("0")


def test_r016_concentration_caps() -> None:
    policy = make_policy()
    intent = make_intent()
    # instrument cap: same symbol, 19,500 already open of 20,000 cap -> room 500 -> 3 shares
    same_symbol = open_position(instrument_id=INSTRUMENT_ID, symbol="EUR-USD", notional=Decimal("19500"))
    ev = evaluate_rules(intent, policy, make_ctx(open_positions=(same_symbol,)))
    assert ev.verdict is RiskVerdict.RESIZE
    assert ev.reason_codes == ["R016"]
    assert ev.approved_quantity == Decimal("3")
    # family cap: other symbol same family 38,000 of 40,000 -> room 2,000 -> 13 shares
    same_family = open_position(symbol="GBP-USD", family="trend_following", notional=Decimal("38000"))
    ev_fam = evaluate_rules(intent, policy, make_ctx(open_positions=(same_family,)))
    assert ev_fam.verdict is RiskVerdict.RESIZE
    assert ev_fam.reason_codes == ["R016"]
    assert ev_fam.approved_quantity == Decimal("13")
    # reject: instrument room fully used
    full = open_position(instrument_id=INSTRUMENT_ID, symbol="EUR-USD", notional=Decimal("20000"))
    assert_reject(evaluate_rules(intent, policy, make_ctx(open_positions=(full,))), "R016")


def test_r017_correlation_cap() -> None:
    policy = make_policy()
    intent = make_intent()
    cluster = ("EUR-USD", "GBP-USD")
    # resize: correlated MSFT notional 39,000 of 40,000 -> room 1,000 -> 6 shares
    pos = open_position(symbol="GBP-USD", family="momentum", notional=Decimal("39000"))
    ev = evaluate_rules(intent, policy, make_ctx(open_positions=(pos,), correlation_cluster=cluster))
    assert ev.verdict is RiskVerdict.RESIZE
    assert ev.reason_codes == ["R017"]
    assert ev.approved_quantity == Decimal("6")
    # boundary: room == desired notional (12,450) -> passes
    pos_ok = open_position(symbol="GBP-USD", family="momentum", notional=Decimal("27550"))
    ev_ok = evaluate_rules(intent, policy, make_ctx(open_positions=(pos_ok,), correlation_cluster=cluster))
    assert check_result(ev_ok, "R017") == "pass"
    assert ev_ok.verdict is RiskVerdict.APPROVE
    # reject: correlated cap fully used
    pos_full = open_position(symbol="GBP-USD", family="momentum", notional=Decimal("40000"))
    assert_reject(
        evaluate_rules(intent, policy, make_ctx(open_positions=(pos_full,), correlation_cluster=cluster)),
        "R017",
    )


# ---------- R018 .. R020 ----------


def test_r018_liquidity_spread_and_participation() -> None:
    policy = make_policy()
    # boundary: spread == max passes
    ev_ok = evaluate_rules(
        make_intent(),
        policy,
        make_ctx(
            instrument=make_instrument(
                spread_bps=Decimal("10"),
                bid=Decimal("149.925"),
                ask=Decimal("150.075"),
                spread_ts=BAR_TS,
            )
        ),
    )
    assert check_result(ev_ok, "R018") == "pass"
    # spread above max -> reject
    assert_reject(
        evaluate_rules(
            make_intent(),
            policy,
            make_ctx(
                instrument=make_instrument(
                    spread_bps=Decimal("11"),
                    bid=Decimal("149.9175"),
                    ask=Decimal("150.0825"),
                    spread_ts=BAR_TS,
                )
            ),
        ),
        "R018",
    )
    # participation: 83 shares > 1% of 100 volume -> reject
    assert_reject(
        evaluate_rules(
            make_intent(), policy, make_ctx(instrument=make_instrument(avg_bar_volume=Decimal("100")))
        ),
        "R018",
    )


def test_r019_duplicate_key_or_open_position() -> None:
    policy = make_policy()
    intent = make_intent()
    # repeated idempotency key
    ev_key = evaluate_rules(
        intent, policy, make_ctx(seen_idempotency_keys=frozenset({intent.idempotency_key}))
    )
    assert_reject(ev_key, "R019")
    # same strategy/instrument/side already open
    same = open_position(
        instrument_id=INSTRUMENT_ID,
        symbol="EUR-USD",
        family="trend_following",
        strategy_id=STRATEGY_ID,
        side="long",
        notional=Decimal("150"),
        open_risk=Decimal("3"),
    )
    assert_reject(evaluate_rules(intent, policy, make_ctx(open_positions=(same,))), "R019")
    # boundary: opposite side allowed
    opposite = open_position(
        instrument_id=INSTRUMENT_ID,
        symbol="EUR-USD",
        family="trend_following",
        strategy_id=STRATEGY_ID,
        side="short",
        notional=Decimal("150"),
        open_risk=Decimal("3"),
    )
    ev_opp = evaluate_rules(intent, policy, make_ctx(open_positions=(opposite,)))
    assert check_result(ev_opp, "R019") == "pass"
    # explicit pyramid policy allows the same direction
    ev_pyr = evaluate_rules(intent, policy, make_ctx(open_positions=(same,), allow_pyramid=True))
    assert ev_pyr.verdict is RiskVerdict.APPROVE


def test_r020_protective_order_side_and_tick_boundary() -> None:
    policy = make_policy()
    # buy stop above entry -> wrong side
    assert_reject(
        evaluate_rules(make_intent(stop_price=Decimal("151")), policy, make_ctx()),
        "R020",
    )
    # sell stop below entry -> wrong side
    assert_reject(
        evaluate_rules(make_intent(side=OrderSide.SELL, stop_price=Decimal("149")), policy, make_ctx()),
        "R020",
    )
    # boundary: distance == tick_size passes
    ev_ok = evaluate_rules(
        make_intent(stop_price=Decimal("147")),
        policy,
        make_ctx(instrument=make_instrument(tick_size=Decimal("3"))),
    )
    assert check_result(ev_ok, "R020") == "pass"
    # distance smaller than tick -> reject
    ev_bad = evaluate_rules(
        make_intent(stop_price=Decimal("148")),
        policy,
        make_ctx(instrument=make_instrument(tick_size=Decimal("3"))),
    )
    assert_reject(ev_bad, "R020")
    # valid sell stop above entry
    ev_sell = evaluate_rules(make_intent(side=OrderSide.SELL, stop_price=Decimal("153")), policy, make_ctx())
    assert ev_sell.verdict is RiskVerdict.APPROVE


# ---------- exits: risk-reducing intents pass through the smaller subset ----------


def test_exit_allowed_while_daily_loss_halted() -> None:
    intent = make_intent(intent_type=IntentType.EXIT, stop_price=None, requested_quantity=Decimal("10"))
    ev = evaluate_rules(intent, make_policy(), make_ctx(realized_pnl=Decimal("-1000")))
    assert ev.verdict is RiskVerdict.APPROVE
    assert ev.approved_quantity == Decimal("10")
    assert ev.halted is True
    assert [c.code for c in ev.checks] == [
        "R001",
        "R002",
        "R003",
        "R004",
        "R005",
        "R006",
        "R007",
        "R008",
        "R011",
        "R012",
        "R018",
    ]


def test_exit_allowed_on_drawdown_stop_and_regime_block() -> None:
    intent = make_intent(intent_type=IntentType.EXIT, stop_price=None, requested_quantity=Decimal("10"))
    ev = evaluate_rules(
        intent,
        make_policy(),
        make_ctx(
            equity=Decimal("80000"),
            peak_equity=Decimal("100000"),
            regime="crisis_shock",
            deployment_mode="paper",
        ),
    )
    assert ev.verdict is RiskVerdict.APPROVE
    assert ev.halted is True


def test_exit_ignores_entry_kill_switch_but_obeys_staleness_and_spread_bypass() -> None:
    intent = make_intent(intent_type=IntentType.EXIT, stop_price=None, requested_quantity=Decimal("10"))
    policy = make_policy()
    # Kill switch halts new entries but must not prevent a risk-reducing exit.
    ev_halted = evaluate_rules(intent, policy, make_ctx(kill_switches=(kill_switch("global", None),)))
    assert ev_halted.verdict is RiskVerdict.APPROVE
    assert check_result(ev_halted, "R006") == "pass"
    assert ev_halted.checks[5].detail == "R006_EXIT_REDUCES_RISK"
    # Normal exits still require a fresh decision even though emergency flatten
    # has a narrowly scoped, explicitly signed stale-bar exception.
    ev_stale = evaluate_rules(intent, policy, make_ctx(now=NOW + timedelta(seconds=6)))
    assert_reject(ev_stale, "R012")

    # Missing, stale, malformed or unusually wide spread must not prevent a
    # reduce-only exit. R018 remains visible as a non-blocking audit check.
    for instrument in (
        make_instrument(spread_bps=None, bid=None, ask=None, spread_ts=None),
        make_instrument(spread_bps=Decimal("11")),
        make_instrument(spread_ts=NOW - timedelta(seconds=120)),
    ):
        ev_exit = evaluate_rules(intent, policy, make_ctx(instrument=instrument))
        assert ev_exit.verdict is RiskVerdict.APPROVE
        assert ev_exit.approved_quantity == Decimal("10")
        assert check_result(ev_exit, "R018") == "pass"
        assert ev_exit.checks[-1].detail == "R018_EXIT_BYPASS"


def test_exit_uses_open_position_quantity_when_not_requested() -> None:
    pos = open_position(
        instrument_id=INSTRUMENT_ID,
        symbol="EUR-USD",
        strategy_id=STRATEGY_ID,
        quantity=Decimal("5"),
    )
    intent = make_intent(intent_type=IntentType.EXIT, stop_price=None, position_id=pos.position_id)
    ev = evaluate_rules(intent, make_policy(), make_ctx(open_positions=(pos,)))
    assert ev.verdict is RiskVerdict.APPROVE
    assert ev.approved_quantity == Decimal("5")
