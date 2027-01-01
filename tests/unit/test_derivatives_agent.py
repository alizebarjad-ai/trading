"""Tests for the evidence-only Bybit derivatives intelligence agent."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

from aat_core.config.constants import AgentStatus
from aat_intel.agents.base import AgentContext
from aat_intel.agents.derivatives import DerivativesAgent

AS_OF = datetime(2026, 12, 31, 12, 0, tzinfo=UTC)


class _Gateway:
    def __init__(self, instruments, observations):
        self.instruments = instruments
        self.observations = observations

    def list_instruments(self):
        return self.instruments

    def get_derivative_observations(self, **kwargs):
        if kwargs.get("kind") == "liquidation":
            return []
        return self.observations

    def get_order_book_snapshot(self, **kwargs):
        return None


def _context(gateway, *, venue="bybit"):
    return AgentContext(
        graph_run_id=uuid4(),
        instrument_id=uuid4(),
        timeframe="1h",
        as_of=AS_OF,
        stale_bars=0,
        gateway=gateway,
        asset_class="crypto",
        symbol="BTC-USD",
        venue=venue,
    )


def test_derivatives_agent_emits_only_source_backed_advisory_context():
    instrument = SimpleNamespace(
        instrument_id=str(uuid4()),
        symbol="BTC-USD",
        venue="bybit_linear",
    )
    observation = SimpleNamespace(
        observation_id=str(uuid4()),
        kind="funding_rate",
        value=Decimal("-0.0001"),
        unit="rate",
        observed_at=AS_OF - __import__("datetime").timedelta(minutes=1),
        received_at=AS_OF - __import__("datetime").timedelta(seconds=30),
        source="bybit",
        source_version=1,
        metadata={"category": "linear"},
        side=None,
    )
    message = DerivativesAgent()(
        _context(_Gateway([instrument], [observation]))
    )
    assert message.status is AgentStatus.OK
    assert message.payload["funding"]["value"] == "-0.0001"
    assert message.payload["is_trade_signal"] is False
    assert message.payload["execution_authority"] == "none"
    assert message.payload["coverage"] == 1
    assert message.evidence[0].ref == observation.observation_id


def test_derivatives_agent_fails_closed_for_non_bybit_source():
    instrument = SimpleNamespace(
        instrument_id=str(uuid4()),
        symbol="BTC-USD",
        venue="bybit_linear",
    )
    message = DerivativesAgent()(
        _context(_Gateway([instrument], []), venue="forexer")
    )
    assert message.status is AgentStatus.DEGRADED
    assert "Bybit derivatives" in str(message.rationale)


def test_derivatives_agent_rejects_ambiguous_linear_and_inverse_instruments():
    instruments = [
        SimpleNamespace(instrument_id=str(uuid4()), symbol="BTC-USD", venue="bybit_linear"),
        SimpleNamespace(instrument_id=str(uuid4()), symbol="BTC-USD", venue="bybit_inverse"),
    ]
    message = DerivativesAgent()(_context(_Gateway(instruments, [])))
    assert message.status is AgentStatus.DEGRADED
    assert "exactly one" in str(message.rationale)
