from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from aat_core.config.constants import AgentName, AgentStatus
from aat_core.contracts.agent import AgentMessage, EvidenceRef, InputRefs
from aat_strategy_lab.agent_hypotheses import generate_agent_hypotheses
from aat_strategy_lab.alpha_discovery import compose_candidate

AS_OF = datetime(2026, 12, 30, 12, 0, tzinfo=UTC)
RUN_ID = uuid4()


def _message(
    agent: AgentName,
    payload: dict,
    *,
    confidence: float = 0.8,
    status: AgentStatus = AgentStatus.OK,
    as_of: datetime = AS_OF,
    evidence: list | None = None,
) -> AgentMessage:
    return AgentMessage(
        message_id=uuid4(),
        graph_run_id=RUN_ID,
        agent=agent,
        agent_version="test-1",
        as_of=as_of,
        status=status,
        input_refs=InputRefs(as_of=as_of),
        confidence=confidence,
        horizon="intraday",
        payload=payload,
        evidence=evidence or [],
        model_ref=f"model:{agent.value}",
        created_at=AS_OF,
    )


def test_agent_hypotheses_require_independent_directional_agreement_and_keep_lineage() -> None:
    messages = [
        _message(AgentName.TECHNICAL, {"trend_direction": "up"}),
        _message(AgentName.MARKET_REGIME, {"regime": "bull"}),
        _message(
            AgentName.DIRECTION_MODEL,
            {
                "direction": "up",
                "probability_up": 0.72,
                "probability_down": 0.18,
                "probability_flat": 0.10,
                "confidence": 0.72,
            },
            confidence=0.72,
        ),
        _message(AgentName.MACRO, {"regime_bias": "risk_off"}),
        _message(AgentName.NEWS, {"events": [{"sentiment": -0.9}]}),
    ]

    hypotheses = generate_agent_hypotheses(
        messages, instrument="XAU-USD", asset_class="gold", timeframe="1h", decision_as_of=AS_OF
    )

    assert [item.family for item in hypotheses] == ["trend_following"]
    hypothesis = hypotheses[0]
    assert hypothesis.evidence["instrument"] == "XAU-USD"
    assert hypothesis.evidence["asset_class"] == "gold"
    assert len(hypothesis.evidence["decision_sources"]) == 3
    assert {item["agent"] for item in hypothesis.evidence["context_sources"]} == {
        AgentName.MACRO.value,
        AgentName.NEWS.value,
    }
    candidate = compose_candidate(hypothesis, "gold")
    assert candidate.hypothesis.hypothesis_id == hypothesis.hypothesis_id
    assert candidate.spec.family == "trend_following"


def test_news_and_macro_alone_never_create_directional_hypotheses() -> None:
    messages = [
        _message(AgentName.MACRO, {"regime_bias": "risk_on"}),
        _message(AgentName.NEWS, {"events": [{"sentiment": 1.0}]}),
    ]
    assert (
        generate_agent_hypotheses(
            messages, instrument="BTC-USD", asset_class="crypto", timeframe="1h", decision_as_of=AS_OF
        )
        == []
    )


def test_price_action_requires_independent_directional_corroboration() -> None:
    messages = [
        _message(AgentName.TECHNICAL, {"trend_direction": "up"}),
        _message(
            AgentName.PRICE_ACTION,
            {
                "structure": {"trend": "bullish", "structure_confirmed": True},
                "latest_break": {"type": "bullish_bos", "direction": "bullish"},
                "higher_timeframe_alignment": "aligned",
            },
        ),
    ]
    hypotheses = generate_agent_hypotheses(
        messages, instrument="EUR-USD", asset_class="forex", timeframe="1h", decision_as_of=AS_OF
    )
    assert [item.family for item in hypotheses] == ["price_action_structure"]
    assert hypotheses[0].evidence["signals"]["higher_timeframe_alignment"] == "aligned"


def test_session_hypothesis_requires_active_session_and_adr_history() -> None:
    messages = [
        _message(
            AgentName.SESSION,
            {
                "active_sessions": ["london"],
                "adr_samples": 10,
                "adr_consumed_fraction": 0.45,
            },
        )
    ]
    hypotheses = generate_agent_hypotheses(
        messages, instrument="GBP-USD", asset_class="forex", timeframe="15m", decision_as_of=AS_OF
    )
    assert len(hypotheses) == 1
    assert hypotheses[0].family == "session_adr"


@pytest.mark.parametrize(
    "messages",
    [
        [
            _message(AgentName.TECHNICAL, {"trend_direction": "up"}),
            _message(
                AgentName.MARKET_REGIME,
                {"regime": "bear"},
            ),
        ],
        [
            _message(
                AgentName.DIRECTION_MODEL,
                {
                    "direction": "up",
                    "probability_up": 0.55,
                    "probability_down": 0.30,
                    "probability_flat": 0.15,
                    "confidence": 0.55,
                },
                confidence=0.55,
            ),
            _message(AgentName.TECHNICAL, {"trend_direction": "up"}),
        ],
    ],
)
def test_conflicting_or_weak_directional_evidence_does_not_create_trend_hypothesis(
    messages: list[AgentMessage],
) -> None:
    hypotheses = generate_agent_hypotheses(
        messages, instrument="BTC-USD", asset_class="crypto", timeframe="1h", decision_as_of=AS_OF
    )
    assert all(item.family != "trend_following" for item in hypotheses)


def test_future_messages_and_future_evidence_fail_closed() -> None:
    future = AS_OF + timedelta(minutes=1)
    with pytest.raises(ValueError, match="future agent message"):
        generate_agent_hypotheses(
            [_message(AgentName.TECHNICAL, {"trend_direction": "up"}, as_of=future)],
            instrument="EUR-USD",
            asset_class="forex",
            timeframe="1h",
            decision_as_of=AS_OF,
        )


def test_future_evidence_is_rejected_even_when_message_timestamp_is_valid() -> None:
    future_evidence = EvidenceRef(
        kind="macro_release",
        ref="release:future",
        published_at=AS_OF + timedelta(seconds=1),
    )
    with pytest.raises(ValueError, match="future evidence"):
        generate_agent_hypotheses(
            [_message(AgentName.MACRO, {"regime_bias": "risk_on"}, evidence=[future_evidence])],
            instrument="XAU-USD",
            asset_class="gold",
            timeframe="1h",
            decision_as_of=AS_OF,
        )


def test_agent_messages_with_different_as_of_timestamps_are_rejected() -> None:
    later = AS_OF + timedelta(minutes=1)
    with pytest.raises(ValueError, match="share one as_of"):
        generate_agent_hypotheses(
            [
                _message(AgentName.TECHNICAL, {"trend_direction": "up"}),
                _message(AgentName.MARKET_REGIME, {"regime": "bull"}, as_of=later),
            ],
            instrument="EUR-USD",
            asset_class="forex",
            timeframe="1h",
            decision_as_of=later,
        )


def test_mixed_graph_runs_and_duplicate_agents_are_rejected() -> None:
    first = _message(AgentName.TECHNICAL, {"trend_direction": "up"})
    other = first.model_copy(update={"graph_run_id": uuid4()})
    with pytest.raises(ValueError, match="one graph_run_id"):
        generate_agent_hypotheses(
            [first, other], instrument="EUR-USD", asset_class="forex", timeframe="1h", decision_as_of=AS_OF
        )
    with pytest.raises(ValueError, match="duplicate agent"):
        generate_agent_hypotheses(
            [first, first], instrument="EUR-USD", asset_class="forex", timeframe="1h", decision_as_of=AS_OF
        )
