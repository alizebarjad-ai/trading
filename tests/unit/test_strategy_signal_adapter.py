from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from aat_strategy_lab.signal_aggregator import SignalAggregationContext, aggregate_strategy_signals
from aat_strategy_lab.signal_aggregator_adapter import to_coordinator_signal
from aat_strategy_lab.strategy_signal_adapter import StrategySignalContext, build_strategy_signal

AS_OF = datetime(2026, 12, 31, 12, 0, tzinfo=UTC)
INSTRUMENT_ID = UUID("00000000-0000-0000-0000-000000000101")


def _context() -> StrategySignalContext:
    return StrategySignalContext(
        strategy_id="ema-cross-eurusd",
        strategy_version=3,
        instrument="EURUSD",
        instrument_id=INSTRUMENT_ID,
        venue="forexer",
        timeframe="1h",
        signal_ts=AS_OF,
        data_ts=AS_OF,
        expires_at=AS_OF + timedelta(minutes=5),
        confidence=0.85,
        signal_strength=0.8,
        model_agreement=0.9,
        expected_value=Decimal("0.02"),
        expected_risk=Decimal("0.01"),
        independence_group="trend-family",
        allowed_regimes=("trend",),
        data_snapshot_hash="a" * 64,
        direction_probability=0.62,
        model_ref="direction-model:v1",
        model_version=1,
        calibration_ref="calibration:v1",
        valuation_currency="USD",
        economics_ref="economics:fixture:v1",
        cost_source_ref="cost:fixture:v1",
        liquidity_source_ref="liquidity:fixture:v1",
        expiry_policy_ref="expiry:fixture:v1",
        model_status="active",
        calibration_status="accepted",
        model_as_of=AS_OF,
        cost_status="verified",
        cost_as_of=AS_OF,
        liquidity_status="verified",
        liquidity_as_of=AS_OF,
    )


def test_strategy_output_flows_through_aggregator_to_signal_coordinator() -> None:
    output = {
        "direction": "long",
        "stop_distance": 0.001,
        "take_profit_distance": 0.002,
        "rationale_code": "ema_cross_up",
    }
    signal = build_strategy_signal(output, _context())
    assert signal is not None
    assert signal.direction == "long"
    assert signal.stop_distance == Decimal("0.001")
    assert signal.take_profit_distance == Decimal("0.002")
    assert signal.reason_codes == ("ema_cross_up",)
    assert signal.signal_id == build_strategy_signal(output, _context()).signal_id

    aggregate = aggregate_strategy_signals(
        [signal],
        SignalAggregationContext(
            as_of=AS_OF,
            regime="trend",
            news_risk_status="clear",
            remaining_risk_budget=Decimal("0.05"),
        ),
    )
    coordinator_signal = to_coordinator_signal(
        aggregate,
        strategy_id=uuid4(),
        strategy_version=1,
        asset_class="forex",
        market="spot",
        reference_price=Decimal("1.1050"),
    )

    assert coordinator_signal is not None
    assert coordinator_signal.symbol == "EURUSD"
    assert coordinator_signal.instrument_id == INSTRUMENT_ID
    assert coordinator_signal.venue == "forexer"
    assert coordinator_signal.stop_price == Decimal("1.1040")
    assert coordinator_signal.take_profit_price == Decimal("1.1070")
    assert coordinator_signal.metadata["source_signal_ids"] == [signal.signal_id]


def test_strategy_adapter_ignores_no_signal_and_flat_outputs() -> None:
    assert build_strategy_signal(None, _context()) is None
    assert build_strategy_signal({"direction": "flat"}, _context()) is None


@pytest.mark.parametrize(
    ("output", "message"),
    [
        ({"direction": "sideways", "stop_distance": 1, "take_profit_distance": 2}, "direction"),
        ({"direction": "long", "stop_distance": 0, "take_profit_distance": 2}, "stop_distance"),
        ({"direction": "short", "stop_distance": 1, "take_profit_distance": -1}, "take_profit_distance"),
    ],
)
def test_strategy_adapter_rejects_invalid_engine_output(output: dict[str, object], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        build_strategy_signal(output, _context())


def test_strategy_adapter_rejects_future_data_and_missing_economic_evidence() -> None:
    future = StrategySignalContext(
        **{
            **_context().__dict__,
            "data_ts": AS_OF + timedelta(seconds=1),
        }
    )
    with pytest.raises(ValueError, match="data_ts cannot be later"):
        build_strategy_signal(
            {"direction": "long", "stop_distance": 1, "take_profit_distance": 2},
            future,
        )

    no_expected_value = StrategySignalContext(
        **{
            **_context().__dict__,
            "expected_value": Decimal("0"),
        }
    )
    with pytest.raises(ValueError, match="expected_value"):
        build_strategy_signal(
            {"direction": "long", "stop_distance": 1, "take_profit_distance": 2},
            no_expected_value,
        )
