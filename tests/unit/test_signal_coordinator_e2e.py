"""End-to-end: strategy signal -> Signal Coordinator -> Risk Kernel -> Paper fill.

Exercises the single approved path, records audit events, and reconciles the
paper position against the Risk Kernel approved quantity.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from aat_core.config.constants import IntentType, Mode, OrderSide
from aat_core.contracts.signing import verify_decision
from aat_exec.adapter import OrderRequest
from aat_exec.paper import PaperBrokerAdapter
from aat_risk.context import InstrumentInfo, KillSwitch, RiskContext
from aat_risk.kernel import evaluate_decision
from aat_risk.policy import DEFAULT_PARAMS, RiskPolicy
from aat_strategy_lab.runtime_signal_pipeline import RuntimeDecisionEvidence, process_runtime_batch
from aat_strategy_lab.signal_aggregator import SignalAggregationContext
from aat_strategy_lab.signal_coordinator import InstrumentRef, Signal, SignalCoordinator
from aat_strategy_runtime.runtime import StrategyRuntimeBatch, StrategyRuntimeCandidate

SIGNING_KEY = b"e2e-signing-key"
PORTFOLIO_ID = UUID("00000000-0000-0000-0000-000000000e01")
ACCOUNT_ID = UUID("00000000-0000-0000-0000-000000000e02")
STRATEGY_ID = UUID("00000000-0000-0000-0000-000000000e03")
INSTRUMENT_ID = UUID("00000000-0000-0000-0000-000000000e04")
BAR_TS = datetime(2026, 12, 24, 15, 0, 0, tzinfo=UTC)
NOW = BAR_TS + timedelta(seconds=5)


def _policy() -> RiskPolicy:
    return RiskPolicy.from_params(policy_id=uuid4(), version=1, params=dict(DEFAULT_PARAMS))


def _ctx() -> RiskContext:
    return RiskContext(
        now=NOW,
        environment="dev",
        portfolio_mode=Mode.PAPER,
        investor_kind="self",
        legal_activation=False,
        account_status="enabled",
        instrument=InstrumentInfo(
            symbol="EUR-USD",
            asset_class="forex",
            contract_size=Decimal("1"),
            tick_size=Decimal("0.01"),
            lot_step=Decimal("1"),
            min_notional=Decimal("100"),
            tradable=True,
            spread_bps=Decimal("2"),
            avg_bar_volume=Decimal("5000000"),
            bid=Decimal("149.985"),
            ask=Decimal("150.015"),
            spread_ts=BAR_TS,
        ),
        timeframe_seconds=3600,
        last_bar_ts=BAR_TS,
        deployment_active=True,
        deployment_mode="paper",
        strategy_family="trend_following",
        regime="bull",
        equity=Decimal("100000"),
        start_equity=Decimal("100000"),
        realized_pnl=Decimal("0"),
        unrealized_pnl=Decimal("0"),
        peak_equity=Decimal("100000"),
        open_positions=(),
        kill_switches=(),
        correlation_cluster=(),
        seen_idempotency_keys=frozenset(),
        market_open=True,
        connectivity_ok=True,
        fx_rate_quote_to_base=Decimal("1"),
        allow_pyramid=False,
    )


def test_signal_to_paper_fill_e2e() -> None:
    paper = PaperBrokerAdapter()
    audit_events: list[tuple[str, dict[str, Any]]] = []
    _claimed: set[str] = set()

    def _claim(k: str) -> bool:
        if k in _claimed:
            return False
        _claimed.add(k)
        return True

    def _release(k: str) -> None:
        _claimed.discard(k)

    def risk_evaluator(intent):  # type: ignore[no-untyped-def]
        return evaluate_decision(intent, _policy(), _ctx(), signing_key=SIGNING_KEY)

    def order_submitter(intent, decision):  # type: ignore[no-untyped-def]
        side = "buy" if intent.side is OrderSide.BUY else "sell"
        req = OrderRequest(
            client_order_id=intent.idempotency_key,
            account_ref="acct-paper",
            symbol="EUR-USD",
            side=side,
            order_type="market",
            quantity=decision.approved_quantity,
            reference_price=intent.entry_ref_price,
        )
        ack = paper.submit(req, now=NOW)
        assert ack.state == "FILLED"
        assert ack.fill is not None
        return {
            "state": ack.state,
            "venue_order_id": ack.venue_order_id,
            "filled_quantity": str(ack.fill.quantity),
            "fill_price": str(ack.fill.price),
        }

    def resolver(instrument_id: UUID):
        return InstrumentRef(
            instrument_id=instrument_id,
            symbol="EUR-USD",
            venue="forexer",
            asset_class="forex",
            market="fx",
            tradable=True,
        )

    coordinator = SignalCoordinator(
        portfolio_id=PORTFOLIO_ID,
        account_id=ACCOUNT_ID,
        mode=Mode.PAPER,
        environment="dev",
        max_data_age_s=120,
        instrument_resolver=resolver,
        risk_evaluator=risk_evaluator,
        order_submitter=order_submitter,
        now_fn=lambda: NOW,
        audit=lambda action, payload: audit_events.append((action, dict(payload))),
        signing_key=SIGNING_KEY,
        idempotency_claim=_claim,
        idempotency_release=_release,
    )

    signal = Signal(
        signal_id="sig-001",
        strategy_id=STRATEGY_ID,
        strategy_version=1,
        symbol="EUR-USD",
        instrument_id=INSTRUMENT_ID,
        venue="forexer",
        asset_class="forex",
        market="fx",
        side=OrderSide.BUY,
        signal_ts=BAR_TS,
        data_ts=BAR_TS,
        reference_price=Decimal("150"),
        intent_type=IntentType.ENTRY,
        stop_price=Decimal("147"),
        quantity_hint=Decimal("100"),
        confidence=0.8,
        reason="trend breakout",
    )

    result = coordinator.process(signal)

    assert result.status == "submitted"
    assert result.risk_decision is not None
    decision = result.risk_decision
    assert decision.verdict.value == "approve"
    assert decision.approved_quantity > 0
    assert verify_decision(decision, SIGNING_KEY, now=NOW, max_age_s=30) is None

    actions = [a for a, _ in audit_events]
    assert "signal.submitted" in actions

    positions = paper.positions("acct-paper")
    assert len(positions) == 1
    pos = positions[0]
    assert pos.side == "long"
    assert pos.quantity == decision.approved_quantity
    assert pos.avg_entry_price == Decimal("150")

    assert result.order_result is not None
    assert result.order_result["state"] == "FILLED"
    assert Decimal(result.order_result["filled_quantity"]) == decision.approved_quantity


def test_rejected_signal_does_not_reach_paper() -> None:
    paper = PaperBrokerAdapter()
    audit_events: list[tuple[str, dict[str, Any]]] = []
    _claimed: set[str] = set()

    def _claim(k: str) -> bool:
        if k in _claimed:
            return False
        _claimed.add(k)
        return True

    def _release(k: str) -> None:
        _claimed.discard(k)

    def risk_evaluator(intent):  # type: ignore[no-untyped-def]
        ctx = _ctx()
        new_ctx = RiskContext(
            **{
                **ctx.__dict__,
                "kill_switches": (
                    KillSwitch(scope="portfolio", scope_ref=str(PORTFOLIO_ID), state="triggered"),
                ),
            }
        )
        return evaluate_decision(intent, _policy(), new_ctx, signing_key=SIGNING_KEY)

    def order_submitter(intent, decision):  # type: ignore[no-untyped-def]
        raise AssertionError("must not be called")

    def resolver(instrument_id: UUID):
        return InstrumentRef(
            instrument_id=instrument_id,
            symbol="EUR-USD",
            venue="forexer",
            asset_class="forex",
            market="fx",
            tradable=True,
        )

    coordinator = SignalCoordinator(
        portfolio_id=PORTFOLIO_ID,
        account_id=ACCOUNT_ID,
        mode=Mode.PAPER,
        instrument_resolver=resolver,
        risk_evaluator=risk_evaluator,
        order_submitter=order_submitter,
        now_fn=lambda: NOW,
        audit=lambda action, payload: audit_events.append((action, dict(payload))),
        signing_key=SIGNING_KEY,
        idempotency_claim=_claim,
        idempotency_release=_release,
    )

    signal = Signal(
        signal_id="sig-002",
        strategy_id=STRATEGY_ID,
        strategy_version=1,
        symbol="EUR-USD",
        instrument_id=INSTRUMENT_ID,
        venue="forexer",
        asset_class="forex",
        market="fx",
        side=OrderSide.BUY,
        signal_ts=BAR_TS,
        data_ts=BAR_TS,
        reference_price=Decimal("150"),
        intent_type=IntentType.ENTRY,
        stop_price=Decimal("147"),
        confidence=0.8,
    )

    result = coordinator.process(signal)
    assert result.status == "rejected"
    assert result.order_result is None
    assert paper.positions("acct-paper") == ()
    assert any(a == "signal.risk_rejected" for a, _ in audit_events)



def test_runtime_pipeline_to_real_risk_kernel_and_paper_broker() -> None:
    """Exercise the actual runtime bridge, coordinator, Risk Kernel and Paper adapter.

    The synthetic candidate has no deferred execution blocker solely to test the
    downstream chain. Production runtime candidates retain that blocker until
    the separately deferred backtest gate is completed.
    """
    paper = PaperBrokerAdapter()
    audit_events: list[tuple[str, dict[str, Any]]] = []
    claimed: set[str] = set()

    def claim(key: str) -> bool:
        if key in claimed:
            return False
        claimed.add(key)
        return True

    def release(key: str) -> None:
        claimed.discard(key)

    def risk_evaluator(intent):  # type: ignore[no-untyped-def]
        return evaluate_decision(intent, _policy(), _ctx(), signing_key=SIGNING_KEY)

    def order_submitter(intent, decision):  # type: ignore[no-untyped-def]
        request = OrderRequest(
            client_order_id=intent.idempotency_key,
            account_ref="acct-paper",
            symbol="EUR-USD",
            side="buy" if intent.side is OrderSide.BUY else "sell",
            order_type="market",
            quantity=decision.approved_quantity,
            reference_price=intent.entry_ref_price,
        )
        ack = paper.submit(request, now=NOW)
        assert ack.state == "FILLED"
        assert ack.fill is not None
        return {
            "state": ack.state,
            "venue_order_id": ack.venue_order_id,
            "filled_quantity": str(ack.fill.quantity),
            "fill_price": str(ack.fill.price),
        }

    def resolver(instrument_id: UUID) -> InstrumentRef:
        return InstrumentRef(
            instrument_id=instrument_id,
            symbol="EUR-USD",
            venue="forexer",
            asset_class="forex",
            market="fx",
            tradable=True,
        )

    coordinator = SignalCoordinator(
        portfolio_id=PORTFOLIO_ID,
        account_id=ACCOUNT_ID,
        mode=Mode.PAPER,
        environment="dev",
        max_data_age_s=120,
        instrument_resolver=resolver,
        risk_evaluator=risk_evaluator,
        order_submitter=order_submitter,
        now_fn=lambda: NOW,
        audit=lambda action, payload: audit_events.append((action, dict(payload))),
        signing_key=SIGNING_KEY,
        idempotency_claim=claim,
        idempotency_release=release,
    )
    candidate = StrategyRuntimeCandidate(
        candidate_id="runtime-e2e-candidate",
        strategy_family="trend_following",
        strategy_version="strategy_generator:v1",
        template="trend_following",
        parameters={"fast_period": 10},
        parameters_sha256="b" * 64,
        instrument_id=str(INSTRUMENT_ID),
        symbol="EUR-USD",
        venue="forexer",
        asset_class="forex",
        timeframe="1h",
        direction="long",
        signal_ts=BAR_TS,
        data_ts=BAR_TS,
        as_of=NOW,
        reference_price=Decimal("150"),
        stop_price=Decimal("147"),
        take_profit_price=Decimal("156"),
        stop_distance=Decimal("3"),
        take_profit_distance=Decimal("6"),
        rationale_code="trend_confirmed",
        data_snapshot_hash="a" * 64,
        source_refs=(),
        execution_blockers=(),
    )
    batch = StrategyRuntimeBatch(
        status="ready",
        runtime_version="strategy_runtime:v1",
        instrument_id=str(INSTRUMENT_ID),
        symbol="EUR-USD",
        venue="forexer",
        asset_class="forex",
        timeframe="1h",
        as_of=NOW,
        data_ts=BAR_TS,
        data_snapshot_hash=candidate.data_snapshot_hash,
        discovered_count=1,
        candidates=(candidate,),
        family_results=(),
    )
    evidence = RuntimeDecisionEvidence(
        candidate_id=candidate.candidate_id,
        strategy_id=str(STRATEGY_ID),
        strategy_version=1,
        direction="long",
        model_status="active",
        calibration_status="accepted",
        direction_probability=0.65,
        model_ref="direction-model:e2e",
        model_version=1,
        calibration_ref="calibration:e2e",
        model_as_of=NOW,
        model_data_ts=BAR_TS,
        model_data_snapshot_hash=candidate.data_snapshot_hash,
        confidence=0.8,
        signal_strength=0.8,
        model_agreement=0.9,
        gross_payoff=Decimal("1000"),
        expected_loss=Decimal("500"),
        transaction_cost=Decimal("10"),
        valuation_currency="USD",
        economics_ref="economics:e2e",
        cost_status="verified",
        cost_source_ref="cost:e2e",
        cost_as_of=NOW,
        liquidity_status="verified",
        liquidity_source_ref="liquidity:e2e",
        liquidity_as_of=NOW,
        expiry_policy_ref="expiry:e2e",
        expires_at=NOW + timedelta(minutes=5),
        independence_group="trend-family",
        allowed_regimes=("bull",),
    )

    result = process_runtime_batch(
        coordinator,
        batch,
        {candidate.candidate_id: evidence},
        SignalAggregationContext(
            as_of=NOW,
            regime="bull",
            news_risk_status="clear",
            remaining_risk_budget=Decimal("100000"),
        ),
        aggregator_strategy_id=STRATEGY_ID,
        aggregator_strategy_version=1,
        market="fx",
    )

    assert result.status == "processed"
    assert result.pipeline_result is not None
    assert result.pipeline_result.coordinator_result is not None
    assert result.pipeline_result.coordinator_result.status == "submitted"
    decision = result.pipeline_result.coordinator_result.risk_decision
    assert decision is not None
    assert verify_decision(decision, SIGNING_KEY, now=NOW, max_age_s=30) is None
    assert len(paper.positions("acct-paper")) == 1
    assert any(action == "signal.submitted" for action, _ in audit_events)
