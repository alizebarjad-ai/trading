from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from aat_data.canonical import Bar
from aat_strategy_runtime import StrategyMarketProfile, evaluate_strategy_runtime
from aat_strategy_runtime.sandbox import SandboxError, run_strategy_sequence

AS_OF = datetime(2027, 1, 2, 12, 0, tzinfo=UTC)
PROFILE = StrategyMarketProfile(
    instrument_id=str(uuid4()),
    symbol="EUR-USD",
    venue="forexer",
    asset_class="forex",
    timeframe="1h",
)


def _bars(count: int = 120) -> tuple[Bar, ...]:
    return tuple(
        Bar(
            ts=AS_OF - timedelta(hours=count - index - 1),
            open=Decimal("1.1000"),
            high=Decimal("1.1004"),
            low=Decimal("1.0998"),
            close=Decimal("1.1002"),
            volume=Decimal("1000"),
        )
        for index in range(count)
    )


def _source_refs(bars: tuple[Bar, ...], *, received_at: datetime | None = None) -> tuple[dict, ...]:
    return (
        {
            "source": "synthetic_fixture",
            "ingest_run_id": "fixture-ingest-1",
            "first_ts": bars[0].ts,
            "last_ts": bars[-1].ts,
            "received_at": received_at or bars[-1].ts,
            "row_count": len(bars),
        },
    )


def test_runtime_discovers_and_invokes_only_non_session_families_without_context() -> None:
    bars = _bars()
    result = evaluate_strategy_runtime(
        PROFILE,
        bars,
        as_of=AS_OF,
        source_refs=_source_refs(bars),
    )

    assert result.status == "degraded"
    assert result.discovered_count == 7
    assert len(result.family_results) == 7
    assert len(result.excluded_families) == 5
    assert result.candidates == ()
    assert result.data_ts == bars[-1].ts
    assert result.data_snapshot_hash is not None
    assert len(result.data_snapshot_hash) == 64
    assert result.as_dict()["execution_allowed"] is False


def test_runtime_accepts_gold_market_profile_without_session_context(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import aat_strategy_runtime.runtime as runtime

    monkeypatch.setattr(runtime, "run_strategy_sequence", lambda *args, **kwargs: None)
    gold_profile = StrategyMarketProfile(
        instrument_id=str(uuid4()),
        symbol="XAU-USD",
        venue="forexer",
        asset_class="gold",
        timeframe="1h",
    )

    result = evaluate_strategy_runtime(
        gold_profile,
        _bars(),
        as_of=AS_OF,
        source_refs=_source_refs(_bars()),
    )

    assert result.status == "degraded"
    assert result.asset_class == "gold"
    assert result.discovered_count == 7
    assert len(result.family_results) == 7


def test_runtime_preserves_missing_adr_as_unavailable_session_context() -> None:
    bars = _bars()
    session = {
        "as_of": AS_OF.isoformat(),
        "last_bar_at": bars[-1].ts.isoformat(),
        "active_sessions": ["london"],
        "session_levels": {
            "asia": {"high": 1.102, "low": 1.098},
            "london": {"high": 1.103, "low": 1.097},
            "new_york": {},
        },
        "adr": None,
        "adr_consumed_fraction": None,
        "previous_day": None,
        "provenance": {
            "future_bars_excluded": True,
            "bar_timestamp_semantics": "candle_close_time",
        },
    }
    result = evaluate_strategy_runtime(
        PROFILE,
        bars,
        as_of=AS_OF,
        source_refs=_source_refs(bars),
        session_context=session,
    )

    session_results = [
        item
        for item in result.family_results
        if item.family in result.excluded_families
        or item.family
        in {
            "asia_range_breakout",
            "session_adr",
            "london_momentum",
            "new_york_continuation",
            "session_reversal",
        }
    ]
    assert len(session_results) == 5
    assert sum(item.status == "unavailable_context" for item in session_results) == 3
    assert sum(item.status == "not_applicable" for item in session_results) == 2
    assert all(
        "ADR" in (item.reason or "") or "session levels" in (item.reason or "")
        for item in session_results
        if item.status == "unavailable_context"
    )


def test_runtime_rejects_source_receipt_after_decision_time() -> None:
    bars = _bars()
    result = evaluate_strategy_runtime(
        PROFILE,
        bars,
        as_of=AS_OF,
        source_refs=_source_refs(bars, received_at=AS_OF + timedelta(seconds=1)),
    )

    assert result.status == "blocked"
    assert result.candidates == ()
    assert "point-in-time" in (result.reason or "")


def test_runtime_candidate_identity_is_deterministic_and_non_executable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import aat_strategy_runtime.runtime as runtime

    bars = _bars()
    monkeypatch.setattr(
        runtime,
        "run_strategy_sequence",
        lambda *args, **kwargs: {
            "direction": "short",
            "stop_distance": 0.01,
            "take_profit_distance": 0.02,
            "rationale_code": "synthetic_candidate",
        },
    )
    first = evaluate_strategy_runtime(PROFILE, bars, as_of=AS_OF, source_refs=_source_refs(bars))
    second = evaluate_strategy_runtime(PROFILE, bars, as_of=AS_OF, source_refs=_source_refs(bars))

    assert len(first.candidates) == first.discovered_count
    assert [item.candidate_id for item in first.candidates] == [
        item.candidate_id for item in second.candidates
    ]
    item = first.candidates[0].as_dict()
    assert item["execution_allowed"] is False
    assert item["probability"] is None
    assert item["expected_value"] is None
    assert item["expires_at"] is None
    assert item["execution_blockers"]


def test_sequence_sandbox_keeps_state_and_returns_only_latest_bar_result() -> None:
    source = """
class TradingStrategy:
    def __init__(self, params):
        self.seen = 0

    def on_bar(self, ctx):
        self.seen += 1
        if self.seen == len(ctx["closes"]) and self.seen == 3:
            return {
                "direction": "long",
                "stop_distance": 1.0,
                "take_profit_distance": 2.0,
                "rationale_code": "sequence_state_confirmed",
            }
        return None
"""
    bars = [
        {"timestamp": float(index), "open": 1.0, "high": 1.1, "low": 0.9, "close": 1.0, "volume": 10.0}
        for index in range(3)
    ]

    result = run_strategy_sequence(source, {}, bars)

    assert result["rationale_code"] == "sequence_state_confirmed"


def test_sequence_sandbox_rejects_unsafe_imports() -> None:
    source = "import os\nclass TradingStrategy:\n    pass\n"
    bars = [{"timestamp": 1.0, "open": 1.0, "high": 1.1, "low": 0.9, "close": 1.0, "volume": 10.0}]

    with pytest.raises(SandboxError, match="import not allowed"):
        run_strategy_sequence(source, {}, bars)
