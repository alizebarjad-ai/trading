"""Contract tests: JSON roundtrip, schema version, extra-field rejection, event envelope."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

import pytest
from aat_core import SCHEMA_VERSION
from aat_core.config.constants import AgentName, AgentStatus, MarketRegime
from aat_core.contracts.agent import (
    AgentMessage,
    EvidenceRef,
    InputRefs,
    MarketRegimePayload,
    TechnicalPayload,
)
from aat_core.contracts.events import EventEnvelope, Subject
from pydantic import ValidationError

T0 = datetime(2026, 12, 24, 15, 0, 0, tzinfo=UTC)


def test_schema_version_constant() -> None:
    assert SCHEMA_VERSION == "1.0"


def test_agent_message_roundtrip() -> None:
    msg = AgentMessage(
        message_id=uuid4(),
        graph_run_id=uuid4(),
        agent=AgentName.TECHNICAL,
        as_of=T0,
        status=AgentStatus.OK,
        input_refs=InputRefs(as_of=T0, data_versions=["dv-1"]),
        confidence=0.63,
        horizon="days",
        payload=TechnicalPayload(
            trend_direction="up",
            timeframe="1h",
            key_levels_resistance=[Decimal("1.09100")],
            indicators={"ema20": Decimal("1.08310")},
        ).model_dump(mode="json"),
        evidence=[EvidenceRef(kind="bar", ref="EURUSD:1h:2026-12-24T15:00Z", published_at=T0)],
        created_at=T0,
    )
    raw = msg.model_dump_json()
    again = AgentMessage.model_validate_json(raw)
    assert again == msg
    assert '"schema_version":"1.0"' in raw


def test_agent_message_rejects_extra_top_level_field() -> None:
    base = {
        "message_id": uuid4(),
        "graph_run_id": uuid4(),
        "agent": AgentName.NEWS,
        "as_of": T0,
        "status": AgentStatus.DEGRADED,
        "input_refs": InputRefs(as_of=T0),
        "confidence": 0.0,
        "horizon": "intraday",
        "payload": {},
        "created_at": T0,
    }
    with pytest.raises(ValidationError):
        AgentMessage(**{**base, "order": {"side": "buy", "qty": 1}})  # type: ignore[arg-type]


def test_rationale_is_length_limited() -> None:
    with pytest.raises(ValidationError):
        AgentMessage(
            message_id=uuid4(),
            graph_run_id=uuid4(),
            agent=AgentName.NEWS,
            as_of=T0,
            status=AgentStatus.OK,
            input_refs=InputRefs(as_of=T0),
            confidence=0.5,
            horizon="intraday",
            payload={},
            rationale="x" * 501,
            created_at=T0,
        )


def test_regime_payload_probabilities() -> None:
    payload = MarketRegimePayload(
        regime=MarketRegime.BULL,
        regime_probabilities={"bull": 0.7, "sideways": 0.2, "bear": 0.1},
        model_ref="hmm:v0",
    )
    assert payload.regime is MarketRegime.BULL
    with pytest.raises(ValidationError):
        MarketRegimePayload(
            regime=MarketRegime.BULL,
            regime_probabilities={"bull": 0.7, "bear": 0.4},
            model_ref="hmm:v0",
        )


def test_event_envelope_dedup_id() -> None:
    env = EventEnvelope(
        event_id=uuid4(),
        subject=Subject.RISK_KILL_SWITCH_TRIGGERED.value,
        producer="risk-kernel",
        occurred_at=T0,
        payload={"scope": "global"},
    )
    assert env.nats_msg_id == str(env.event_id)
    assert EventEnvelope.model_validate_json(env.model_dump_json()) == env
