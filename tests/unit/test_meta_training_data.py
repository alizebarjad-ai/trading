"""Tests for persisted MetaLearner training snapshot boundaries."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

import pytest
from aat_core.config.constants import AgentName, AgentStatus
from aat_core.contracts.agent import AgentMessage, InputRefs
from aat_ml.meta_features import MetaMarketContext
from aat_ml.meta_training_data import (
    MetaTrainingDataError,
    _canonical_json,
    persist_meta_training_snapshot,
)
from aat_ml.meta_features import assemble_meta_feature_row


def _message(agent: AgentName) -> AgentMessage:
    timestamp = datetime(2026, 12, 31, 10, 0, tzinfo=UTC)
    return AgentMessage(
        message_id=uuid4(),
        graph_run_id=uuid4(),
        agent=agent,
        as_of=timestamp,
        status=AgentStatus.OK,
        input_refs=InputRefs(as_of=timestamp),
        confidence=0.8,
        horizon="intraday",
        payload={},
        created_at=timestamp,
    )


def test_snapshot_requires_explicit_source_refs_before_database_access() -> None:
    market = MetaMarketContext(
        instrument="EURUSD",
        instrument_id=str(uuid4()),
        asset_class="forex",
        timeframe="1h",
        volatility=0.01,
        liquidity=0.5,
        spread=0.0001,
        transaction_cost=0.0002,
    )
    with pytest.raises(MetaTrainingDataError, match="missing point-in-time source references"):
        persist_meta_training_snapshot(
            object(),  # type: ignore[arg-type]
            messages=[],
            market=market,
            source_refs={"spread": "spread:1"},
        )


def test_canonical_json_is_stable_and_rejects_non_finite_values() -> None:
    assert _canonical_json({"b": 2, "a": 1}) == _canonical_json({"a": 1, "b": 2})
    with pytest.raises(ValueError):
        _canonical_json({"invalid": float("nan")})


def test_market_context_accepts_unavailable_liquidity_and_cost_observations() -> None:
    market = MetaMarketContext(
        instrument="EURUSD",
        instrument_id=str(uuid4()),
        asset_class="forex",
        timeframe="1h",
        volatility=0.01,
        liquidity=None,
        spread=None,
        transaction_cost=None,
    )
    with pytest.raises(ValueError, match="missing required agent messages"):
        assemble_meta_feature_row([], market=market)
