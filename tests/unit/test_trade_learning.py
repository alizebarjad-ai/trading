"""Contract tests for the advisory trade-outcome learning workflow."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from aat_ml.trade_learning import (
    TradeLearningError,
    _validate_source_ref,
    evaluate_trade_learning_drift,
)


def test_cost_event_source_reference_is_exactly_scoped() -> None:
    observed = datetime(2027, 1, 2, 10, 0, tzinfo=UTC)
    received = observed + timedelta(seconds=2)
    ref = {
        "source": "forexer",
        "observation_id": "swap-transaction-1",
        "instrument_id": "instrument-1",
        "venue": "forexer",
        "data_version": "a" * 64,
        "observed_at": observed.isoformat(),
        "received_at": received.isoformat(),
    }
    _validate_source_ref(
        ref,
        source="forexer",
        observation_id="swap-transaction-1",
        instrument_id="instrument-1",
        venue="FOREXER",
        data_version="a" * 64,
        observed_at=observed,
        received_at=received,
    )
    with pytest.raises(TradeLearningError, match="identity"):
        _validate_source_ref(
            {**ref, "instrument_id": "instrument-2"},
            source="forexer",
            observation_id="swap-transaction-1",
            instrument_id="instrument-1",
            venue="forexer",
            data_version="a" * 64,
            observed_at=observed,
            received_at=received,
        )


def _proposal_engine(rows: list[dict[str, object]]) -> tuple[MagicMock, str]:
    engine = MagicMock()
    read_connection = engine.connect.return_value.__enter__.return_value
    read_connection.execute.return_value.mappings.return_value.all.return_value = rows
    insert_result = MagicMock()
    insert_result.scalar_one_or_none.return_value = None
    select_result = MagicMock()
    proposal_id = str(uuid4())
    select_result.scalar_one.return_value = proposal_id
    write_connection = engine.begin.return_value.__enter__.return_value
    write_connection.execute.side_effect = [insert_result, select_result]
    return engine, proposal_id


def test_trade_learning_proposal_waits_for_two_complete_windows() -> None:
    engine, proposal_id = _proposal_engine([])
    result = evaluate_trade_learning_drift(
        engine,
        instrument_id=str(uuid4()),
        strategy_id=str(uuid4()),
        as_of=datetime(2027, 1, 2, 12, 0, tzinfo=UTC),
    )
    assert result.proposal_id == proposal_id
    assert result.status == "insufficient_data"
    assert result.severity == "insufficient_data"
    assert result.recommendation == "collect_more_outcomes"
    assert result.report["eligible_outcomes"] == 0


def test_trade_learning_drift_proposes_only_an_inactive_candidate() -> None:
    now = datetime(2027, 1, 2, 12, 0, tzinfo=UTC)
    rows = [
        {"attribution_id": str(uuid4()), "net_return": 0.001, "exit_at": now - timedelta(days=40 - i)}
        for i in range(20)
    ] + [
        {"attribution_id": str(uuid4()), "net_return": -0.2, "exit_at": now - timedelta(days=20 - i)}
        for i in range(20)
    ]
    engine, proposal_id = _proposal_engine(rows)
    result = evaluate_trade_learning_drift(
        engine,
        instrument_id=str(uuid4()),
        strategy_id=str(uuid4()),
        as_of=now,
    )
    assert result.proposal_id == proposal_id
    assert result.status == "drift_detected"
    assert result.severity == "high"
    assert result.recommendation == "propose_inactive_candidate"
