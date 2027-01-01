"""Graph tests: data freshness gate, degraded flow, and chief aggregation (docs/04 §4)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from aat_core.config.constants import AgentName, AgentStatus
from aat_core.contracts.agent import AgentMessage, InputRefs
from aat_core.contracts.common import utc_now
from aat_intel.agents.base import AgentContext
from aat_intel.graph.build import build_graph, default_agents, default_analysis_graph

AS_OF = datetime(2026, 12, 24, 15, 0, 5, tzinfo=UTC)


def make_ctx(stale_bars: int | None) -> AgentContext:
    return AgentContext(
        graph_run_id=uuid4(),
        instrument_id=uuid4(),
        timeframe="1h",
        as_of=AS_OF,
        stale_bars=stale_bars,
    )


def test_fresh_data_without_gateway_degrades_agents_and_chief() -> None:
    ctx = make_ctx(stale_bars=0)
    graph = default_analysis_graph(ctx)
    result = graph.invoke(
        {"graph_run_id": str(ctx.graph_run_id), "stale_bars": 0}, thread_id=str(ctx.graph_run_id)
    )

    messages = result["messages"]
    assert set(messages) == {
        AgentName.TECHNICAL.value,
        AgentName.MARKET_REGIME.value,
        AgentName.DIRECTION_MODEL.value,
        AgentName.MACRO.value,
        AgentName.NEWS.value,
        AgentName.EVENT_RISK.value,
        AgentName.PRICE_ACTION.value,
        AgentName.SESSION.value,
        AgentName.SENTIMENT.value,
        AgentName.CORRELATION.value,
    }
    assert all(m.status is AgentStatus.DEGRADED for m in messages.values())
    assert messages[AgentName.MACRO.value].agent_version == "1.2.0"
    assert messages[AgentName.CORRELATION.value].agent_version == "1.3.0"
    assert messages[AgentName.EVENT_RISK.value].agent_version == "1.1.0"
    assert all(
        m.agent_version == "1.0.0"
        for name, m in messages.items()
        if name
        not in {
            AgentName.MACRO.value,
            AgentName.CORRELATION.value,
            AgentName.EVENT_RISK.value,
            AgentName.NEWS.value,
            AgentName.SENTIMENT.value,
            AgentName.PRICE_ACTION.value,
            AgentName.SESSION.value,
        }
    )

    chief = result["chief_message"]
    assert chief is not None
    assert chief.status is AgentStatus.DEGRADED
    # No direction is emitted while agents are degraded.
    assert chief.payload["direction"] is None
    assert chief.payload["degraded_agents"] == sorted(messages)
    assert len(chief.input_refs.upstream_message_ids) == 10


def test_stale_or_missing_data_fails_run_without_analysis() -> None:
    for stale in (None, 3, 100):
        ctx = make_ctx(stale_bars=stale)
        graph = default_analysis_graph(ctx)
        result = graph.invoke(
            {"graph_run_id": str(ctx.graph_run_id), "stale_bars": stale}, thread_id=str(ctx.graph_run_id)
        )
        assert result["status"] == AgentStatus.FAILED.value
        assert "DATA_STALE" in (result.get("error") or "")
        assert not result.get("messages")
        assert result.get("chief_message") is None


def _fixed_message(
    agent: AgentName,
    ctx: AgentContext,
    payload: dict[str, Any],
    confidence: float,
    model_ref: str | None = None,
) -> AgentMessage:
    return AgentMessage(
        message_id=uuid4(),
        graph_run_id=ctx.graph_run_id,
        agent=agent,
        agent_version="test",
        as_of=ctx.as_of,
        status=AgentStatus.OK,
        input_refs=InputRefs(as_of=ctx.as_of),
        confidence=confidence,
        horizon="days",
        payload=payload,
        model_ref=model_ref,
        created_at=utc_now(),
    )


class _FixedAgent:
    def __init__(
        self, name: str, payload: dict[str, Any], confidence: float, model_ref: str | None = None
    ) -> None:
        self.name = name
        self.version = "test"
        self._payload = payload
        self._confidence = confidence
        self._model_ref = model_ref

    def __call__(self, ctx: AgentContext) -> AgentMessage:
        return _fixed_message(AgentName(self.name), ctx, self._payload, self._confidence, self._model_ref)


def test_chief_does_not_turn_technical_and_regime_heuristics_into_probabilities() -> None:
    ctx = make_ctx(stale_bars=0)
    agents: list[Any] = [
        _FixedAgent(AgentName.TECHNICAL.value, {"trend_direction": "up", "timeframe": "1h"}, 0.8),
        _FixedAgent(
            AgentName.MARKET_REGIME.value,
            {"regime": "bull", "regime_probabilities": {"bull": 1.0}, "model_ref": "test-regime"},
            0.7,
        ),
    ]
    result = build_graph(agents, ctx).invoke(
        {"graph_run_id": str(ctx.graph_run_id), "stale_bars": 0}, thread_id="t-heuristic-only"
    )
    chief = result["chief_message"]
    assert chief is not None and chief.status is AgentStatus.DEGRADED
    assert chief.payload["direction"] is None
    assert chief.payload["probability_status"] == "unavailable_no_valid_calibrated_direction_model"
    assert chief.payload["technical_context"] == {
        "trend_direction": "up",
        "regime": "bull",
        "regime_model_ref": "test-regime",
        "conflict": None,
        "directional_probability_contribution": False,
    }
    assert "probability_up" not in chief.payload


def test_chief_uses_direction_model_probabilities_without_heuristic_blending() -> None:
    ctx = make_ctx(stale_bars=0)
    model_probs = {
        "direction": "down",
        "probability_up": 0.2,
        "probability_down": 0.7,
        "probability_flat": 0.1,
        "confidence": 0.7,
    }
    agents: list[Any] = [
        _FixedAgent(AgentName.TECHNICAL.value, {"trend_direction": "up", "timeframe": "1h"}, 0.99),
        _FixedAgent(
            AgentName.MARKET_REGIME.value,
            {"regime": "bull", "regime_probabilities": {"bull": 1.0}, "model_ref": "test-regime"},
            0.99,
        ),
        _FixedAgent(
            AgentName.DIRECTION_MODEL.value,
            model_probs,
            0.7,
            model_ref="direction-model:v1",
        ),
    ]
    result = build_graph(agents, ctx).invoke(
        {"graph_run_id": str(ctx.graph_run_id), "stale_bars": 0}, thread_id="t-calibrated-model"
    )
    chief = result["chief_message"]
    assert chief is not None and chief.status is AgentStatus.OK
    assert chief.payload["direction"] == "down"
    assert chief.payload["probability_up"] == 0.2
    assert chief.payload["probability_down"] == 0.7
    assert chief.payload["probability_flat"] == 0.1
    assert chief.payload["confidence"] == 0.7
    assert chief.payload["probability_status"] == "calibrated_model_output"
    assert chief.payload["model_ref"] == "direction-model:v1"
    assert chief.payload["sources"] == ["direction_model"]
    assert {"direction_model": "down", "technical": "up"} in chief.payload["conflicts"]
    assert {"direction_model": "down", "regime": "bull"} in chief.payload["conflicts"]


def test_chief_keeps_technical_regime_conflict_as_context_not_probability() -> None:
    ctx = make_ctx(stale_bars=0)
    agents: list[Any] = [
        _FixedAgent(AgentName.TECHNICAL.value, {"trend_direction": "up", "timeframe": "1h"}, 0.6),
        _FixedAgent(
            AgentName.MARKET_REGIME.value,
            {"regime": "bear", "regime_probabilities": {"bear": 1.0}, "model_ref": "test"},
            0.6,
        ),
    ]
    result = build_graph(agents, ctx).invoke(
        {"graph_run_id": str(ctx.graph_run_id), "stale_bars": 0}, thread_id="t-context-conflict"
    )
    chief = result["chief_message"]
    assert chief is not None and chief.status is AgentStatus.DEGRADED
    assert chief.payload["direction"] is None
    assert chief.payload["technical_context"]["conflict"] == {
        "technical": "up",
        "regime": "bear",
    }


def test_one_degraded_agent_blocks_direction() -> None:
    ctx = make_ctx(stale_bars=0)

    class _Failing:
        name = AgentName.MARKET_REGIME.value
        version = "test"

        def __call__(self, c: AgentContext) -> AgentMessage:
            return AgentMessage(
                message_id=uuid4(),
                graph_run_id=c.graph_run_id,
                agent=AgentName.MARKET_REGIME,
                as_of=c.as_of,
                status=AgentStatus.DEGRADED,
                input_refs=InputRefs(as_of=c.as_of),
                confidence=0.0,
                horizon="days",
                payload={},
                created_at=utc_now(),
            )

    agents: list[Any] = [
        _FixedAgent(AgentName.TECHNICAL.value, {"trend_direction": "up"}, 0.8),
        _Failing(),
    ]
    result = build_graph(agents, ctx).invoke(
        {"graph_run_id": str(ctx.graph_run_id), "stale_bars": 0}, thread_id="t-degraded"
    )
    chief = result["chief_message"]
    assert chief is not None and chief.status is AgentStatus.DEGRADED
    assert chief.payload["direction"] is None
    assert chief.payload["degraded_agents"] == [AgentName.MARKET_REGIME.value]


def test_default_agents_are_wired() -> None:
    names = {a.name for a in default_agents()}
    assert names == {
        AgentName.TECHNICAL.value,
        AgentName.MARKET_REGIME.value,
        AgentName.DIRECTION_MODEL.value,
        AgentName.MACRO.value,
        AgentName.NEWS.value,
        AgentName.EVENT_RISK.value,
        AgentName.PRICE_ACTION.value,
        AgentName.SESSION.value,
        AgentName.SENTIMENT.value,
    }
    equity = {a.name for a in default_agents("equity")}
    assert equity == names | {AgentName.FUNDAMENTAL.value}
    crypto = {a.name for a in default_agents("crypto")}
    assert crypto == names | {AgentName.DERIVATIVES.value}
    # Fundamental is equities only; derivatives context is crypto-only.
    for asset_class in ("crypto", "forex", "etf", None):
        assert AgentName.FUNDAMENTAL.value not in {a.name for a in default_agents(asset_class)}
    for asset_class in ("forex", "etf", "equity", None):
        assert AgentName.DERIVATIVES.value not in {a.name for a in default_agents(asset_class)}


def test_chief_includes_macro_and_fundamental_context() -> None:
    ctx = make_ctx(stale_bars=0)
    agents: list[Any] = [
        _FixedAgent(AgentName.TECHNICAL.value, {"trend_direction": "up", "timeframe": "1h"}, 0.8),
        _FixedAgent(
            AgentName.MARKET_REGIME.value,
            {"regime": "bull", "regime_probabilities": {"bull": 1.0}, "model_ref": "test"},
            0.7,
        ),
        _FixedAgent(
            AgentName.MACRO.value,
            {"regime_bias": "risk_off", "policy_stance": {"fed": "hawkish"}, "key_rates": {"fed_funds": 4.0}},
            0.6,
        ),
        _FixedAgent(
            AgentName.DIRECTION_MODEL.value,
            {
                "direction": "up",
                "probability_up": 0.6,
                "probability_down": 0.2,
                "probability_flat": 0.2,
                "confidence": 0.6,
            },
            0.6,
            model_ref="direction-model:test",
        ),
        _FixedAgent(
            AgentName.NEWS.value,
            {
                "events": [{"sentiment": -0.5, "importance": 0.8}],
                "contradictions": ["news-a", "news-b"],
            },
            0.7,
            model_ref="news-agent:test",
        ),
        _FixedAgent(
            AgentName.FUNDAMENTAL.value,
            {
                "valuation": {"fair_value": "200.0", "margin_of_safety": 0.1},
                "growth": {"revenue_yoy": 0.05},
                "debt": {"debt_to_equity": 1.0},
                "cash_flow": {"operating_cash_flow_ttm": 100.0},
                "sector_rank": None,
            },
            0.5,
        ),
    ]
    result = build_graph(agents, ctx).invoke(
        {"graph_run_id": str(ctx.graph_run_id), "stale_bars": 0}, thread_id="t-macro"
    )
    chief = result["chief_message"]
    assert chief is not None and chief.status is AgentStatus.OK
    assert chief.payload["macro"]["regime_bias"] == "risk_off"
    assert chief.payload["fundamental"]["sector_rank"] is None
    assert chief.payload["fundamental"]["valuation"]["margin_of_safety"] == 0.1
    assert {"macro": "risk_off", "direction": "up"} in chief.payload["conflicts"]
    # News contradictions affect contextual decision confidence, not calibrated probabilities.
    assert chief.payload["direction"] == "up"
    assert chief.payload["confidence"] == 0.6
    assert chief.payload["probability_confidence"] == 0.6
    assert chief.payload["decision_confidence"] == 0.54
    assert chief.confidence == 0.54
    assert chief.payload["probability_up"] == 0.6
