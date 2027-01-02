from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

from sqlalchemy import Engine, text

from aat_core.config.constants import Mode
from aat_data.canonical import Bar
from aat_strategy_lab.runtime_signal_pipeline import process_runtime_batch
from aat_strategy_lab.signal_aggregator import SignalAggregationContext
from aat_strategy_lab.signal_coordinator import SignalCoordinator
from aat_strategy_runtime import StrategyMarketProfile, evaluate_strategy_runtime


def test_real_runtime_candidate_cannot_bypass_deferred_backtest_gate(engine: Engine) -> None:
    """Exercise the real runtime-to-pipeline boundary and prove no coordinator side effect occurs."""
    with engine.connect() as conn:
        assert conn.execute(text("SELECT 1")).scalar_one() == 1

    as_of = datetime(2027, 1, 2, 12, 0, tzinfo=UTC)
    instrument_id = uuid4()
    profile = StrategyMarketProfile(
        instrument_id=str(instrument_id),
        symbol="EUR-USD",
        venue="forexer",
        asset_class="forex",
        timeframe="1h",
    )

    bars: list[Bar] = []
    for index in range(119):
        close = Decimal("1.10000") + (
            Decimal("0.00002") if index % 2 else Decimal("-0.00002")
        )
        bars.append(
            Bar(
                ts=as_of - timedelta(hours=119 - index),
                open=close,
                high=close + Decimal("0.00004"),
                low=close - Decimal("0.00004"),
                close=close,
                volume=Decimal("1000"),
            )
        )
    bars.append(
        Bar(
            ts=as_of,
            open=Decimal("1.10000"),
            high=Decimal("1.10025"),
            low=Decimal("1.09999"),
            close=Decimal("1.10020"),
            volume=Decimal("1500"),
        )
    )
    visible_bars = tuple(bars)
    source_refs = (
        {
            "source": "integration_fixture",
            "ingest_run_id": "runtime-pipeline-ingest-1",
            "first_ts": visible_bars[0].ts,
            "last_ts": visible_bars[-1].ts,
            "received_at": as_of,
            "row_count": len(visible_bars),
        },
    )
    session_context = {
        "as_of": as_of.isoformat(),
        "last_bar_at": visible_bars[-1].ts.isoformat(),
        "active_sessions": ["london"],
        "session_levels": {
            "asia": {"high": 1.10010, "low": 1.09760},
            "london": {"high": 1.10020, "low": 1.09980},
            "new_york": {"high": 1.10030, "low": 1.09970},
        },
        "adr": 0.005,
        "adr_consumed_fraction": 0.3,
        "previous_day": {"high": 1.101, "low": 1.099},
        "provenance": {
            "future_bars_excluded": True,
            "bar_timestamp_semantics": "candle_close_time",
        },
    }

    batch = evaluate_strategy_runtime(
        profile,
        visible_bars,
        as_of=as_of,
        source_refs=source_refs,
        session_context=session_context,
    )
    assert batch.status == "ready"
    assert batch.candidates
    assert any(item.strategy_family == "asia_range_breakout" for item in batch.candidates)

    def unexpected_call(*_args: object, **_kwargs: object) -> object:
        raise AssertionError("a deferred-backtest candidate reached the coordinator")

    coordinator = SignalCoordinator(
        portfolio_id=uuid4(),
        account_id=uuid4(),
        mode=Mode.PAPER,
        environment="dev",
        instrument_resolver=unexpected_call,
        risk_evaluator=unexpected_call,
        order_submitter=unexpected_call,
        now_fn=lambda: as_of,
        idempotency_claim=lambda _key: True,
        signing_key=b"runtime-pipeline-integration-test-key",
    )
    aggregation_context = SignalAggregationContext(
        as_of=as_of,
        regime="unknown",
        news_risk_status="clear",
        remaining_risk_budget=Decimal("1000"),
    )

    result = process_runtime_batch(
        coordinator,
        batch,
        {},
        aggregation_context,
        aggregator_strategy_id=uuid4(),
        aggregator_strategy_version=1,
        market="forex",
    )

    assert result.status == "blocked"
    assert "backtest_validation_deferred" in result.blockers
    assert "decision_evidence_missing" in result.blockers
    assert coordinator.results() == []
