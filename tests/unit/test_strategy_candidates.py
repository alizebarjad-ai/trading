from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

from aat_intel.strategy_candidates import build_session_candidates

AS_OF = datetime(2026, 12, 31, 12, 0, tzinfo=UTC)


def _message(*, status: str = "ok", payload: dict | None = None, evidence: list | None = None):
    return SimpleNamespace(
        status=SimpleNamespace(value=status),
        payload=payload or {},
        evidence=evidence or [],
        message_id=uuid4(),
    )


def _session_message(*, signals: list | None = None, provenance: dict | None = None):
    return _message(
        payload={
            "strategy_candidates": {
                "available": True,
                "last_bar_at": AS_OF.isoformat(),
                "reference_price": "1.1050",
                "reference_price_semantics": "latest_closed_bar_close",
                "signals": signals
                if signals is not None
                else [
                    {
                        "pattern": "london_momentum",
                        "direction": "long",
                        "signal_at": AS_OF.isoformat(),
                        "reference_level": 1.1040,
                        "stop_distance": 0.0010,
                        "take_profit_distance": 0.0025,
                        "adr_consumed_fraction": 0.42,
                        "rationale": "closed London expansion candle",
                    }
                ],
                "provenance": provenance
                or {
                    "closed_bars_only": True,
                    "future_bars_excluded": True,
                    "execution_authority": False,
                },
            }
        },
        evidence=[SimpleNamespace(kind="bar_window", ref="instrument:1h:window")],
    )


def _build(session=None, price_action=None, **overrides):
    args = {
        "session_message": session or _session_message(),
        "price_action_message": price_action,
        "instrument_id": "00000000-0000-0000-0000-000000000001",
        "symbol": "EUR-USD",
        "venue": "forexer",
        "asset_class": "forex",
        "timeframe": "1h",
        "as_of": AS_OF,
    }
    args.update(overrides)
    return build_session_candidates(**args)


def test_builds_deterministic_non_tradable_candidate_from_session_agent() -> None:
    first = _build()
    second = _build()

    assert first.status == "ready"
    assert len(first.candidates) == 1
    candidate = first.candidates[0]
    assert candidate.candidate_id == second.candidates[0].candidate_id
    assert candidate.strategy_family == "london_momentum"
    assert candidate.symbol == "EUR-USD"
    assert candidate.venue == "forexer"
    assert candidate.direction == "long"
    assert candidate.reference_price == Decimal("1.1050")
    assert candidate.stop_price == Decimal("1.1040")
    assert candidate.take_profit_price == Decimal("1.1075")
    payload = first.as_dict()
    item = payload["candidates"][0]
    assert item["execution_allowed"] is False
    assert item["probability"] is None
    assert item["expected_value"] is None
    assert item["expires_at"] is None
    assert "backtest_validation_deferred" in item["execution_blockers"]
    assert item["supporting_evidence"] == ["bar_window:instrument:1h:window"]


def test_crypto_session_candidate_keeps_venue_identity_and_execution_blockers() -> None:
    result = _build(asset_class="crypto", symbol="BTC-USD", venue="bybit")

    assert result.status == "ready"
    candidate = result.candidates[0]
    assert candidate.asset_class == "crypto"
    assert candidate.symbol == "BTC-USD"
    assert candidate.venue == "bybit"
    assert candidate.execution_blockers
    assert result.as_dict()["execution_allowed"] is False


def test_price_action_confirmation_and_conflict_are_kept_as_evidence() -> None:
    aligned = _message(
        payload={
            "latest_break": {"type": "bullish_bos", "direction": "bullish"},
            "multi_timeframe_alignment": "aligned",
        }
    )
    candidate = _build(price_action=aligned).candidates[0]
    assert candidate.supporting_evidence == (
        "bar_window:instrument:1h:window",
        "price_action:bullish_bos",
    )
    assert candidate.conflicting_evidence == ()

    opposed = _message(
        payload={
            "latest_break": {"type": "bearish_choch", "direction": "bearish"},
            "multi_timeframe_alignment": "conflict",
        }
    )
    candidate = _build(price_action=opposed).candidates[0]
    assert candidate.conflicting_evidence == (
        "price_action:multi_timeframe_conflict",
        "price_action_opposes:bearish_choch",
    )


def test_missing_explicit_venue_blocks_candidate_creation() -> None:
    result = _build(venue=None)
    assert result.status == "blocked"
    assert result.candidates == ()
    assert "venue" in (result.reason or "")


def test_degraded_session_agent_never_produces_candidates() -> None:
    result = _build(session=_message(status="degraded"))
    assert result.status == "blocked"
    assert result.candidates == ()


def test_candidate_with_future_or_mismatched_bar_timestamp_is_rejected() -> None:
    raw = _session_message().payload["strategy_candidates"]["signals"][0]
    raw["signal_at"] = (AS_OF + timedelta(seconds=1)).isoformat()
    result = _build(session=_session_message(signals=[raw]))
    assert result.status == "empty"
    assert result.candidates == ()
    assert "later than visible market data" in result.rejected[0].reason


def test_candidate_with_invalid_protective_distance_is_rejected() -> None:
    raw = _session_message().payload["strategy_candidates"]["signals"][0]
    raw["stop_distance"] = 0
    result = _build(session=_session_message(signals=[raw]))
    assert result.status == "empty"
    assert result.candidates == ()
    assert "stop_distance" in result.rejected[0].reason


def test_incomplete_closed_bar_provenance_blocks_all_candidates() -> None:
    result = _build(
        session=_session_message(
            provenance={
                "closed_bars_only": False,
                "future_bars_excluded": True,
                "execution_authority": False,
            }
        )
    )
    assert result.status == "blocked"
    assert result.candidates == ()
    assert "closed-bar-only" in (result.reason or "")
