"""Unit tests for strategy_research_agent: JSON validation and deterministic fallback."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

import pytest
from aat_strategy_lab.blocks import ALLOWED_FAMILIES
from aat_strategy_lab.research_agent import (
    AGENT_NAME,
    SYSTEM_PROMPT,
    ProposalError,
    build_prompt,
    extract_json_object,
    parse_proposal,
    propose_strategy,
)

STATS = {
    "avg_total_return": 0.1,
    "avg_trend_fraction": 0.6,
    "avg_volatility": 0.01,
    "chosen_family": "breakout",
}


@dataclass
class FakeResult:
    text: str
    model: str = "m1"


class FakeGateway:
    def __init__(self, *, text: str = "", available: bool = True, fail: bool = False) -> None:
        self.text = text
        self.is_available = available
        self.fail = fail
        self.calls: list[dict[str, Any]] = []

    def available(self) -> bool:
        return self.is_available

    def chat(
        self,
        *,
        agent: str,
        prompt: str,
        system: str | None = None,
        model: str | None = None,
        max_tokens: int = 300,
    ) -> FakeResult:
        self.calls.append({"agent": agent, "prompt": prompt, "system": system, "max_tokens": max_tokens})
        if self.fail:
            raise RuntimeError("provider down")
        return FakeResult(text=self.text, model="m1")


def _valid_payload(**overrides: Any) -> str:
    payload: dict[str, Any] = {
        "family": "mean_reversion",
        "asset_class": "equity",
        "params": {"rsi_period": 10, "oversold": 25.0, "overbought": 75.0, "max_bars": 12},
        "rationale": "Range-bound market with low trend persistence.",
    }
    payload.update(overrides)
    return json.dumps(payload)


def test_parse_proposal_accepts_plain_and_fenced_json() -> None:
    spec = parse_proposal(_valid_payload(), asset_class="equity")
    assert spec.family == "mean_reversion"
    assert spec.template == "mean_reversion"
    assert spec.params["rsi_period"] == 10
    assert spec.params["oversold"] == 25.0
    assert spec.params["atr_stop"] == 2.0  # default filled by validation
    assert spec.name == "llm_mean_reversion_equity"
    fenced = "Here is the spec:\n```json\n" + _valid_payload() + "\n```\nDone."
    spec2 = parse_proposal(fenced, asset_class="equity")
    assert spec2.family == "mean_reversion"
    assert spec2.params == spec.params


@pytest.mark.parametrize(
    "bad",
    [
        "",
        "no json here",
        '{"family": "trend_following", "asset_class": "equity", "params": ',
        '["not", "an", "object"]',
        _valid_payload(family="grid_trading"),
        _valid_payload(asset_class="crypto"),
        _valid_payload(params={"unknown_param": 2}),
        _valid_payload(params={"atr_stop": 99.0}),
        _valid_payload(params={"rsi_period": "ten"}),
        _valid_payload(extra_key="not allowed"),
    ],
)
def test_parse_proposal_rejects_invalid_json_and_policy_violations(bad: str) -> None:
    with pytest.raises(ProposalError):
        parse_proposal(bad, asset_class="equity")


def test_extract_json_object_handles_braces_and_errors() -> None:
    assert extract_json_object('prefix {"a": 1} suffix') == {"a": 1}
    with pytest.raises(ProposalError):
        extract_json_object("{bad")


def test_build_prompt_contains_allowed_families_and_ranges() -> None:
    prompt = build_prompt(STATS, "crypto")
    assert AGENT_NAME in SYSTEM_PROMPT
    for family in ALLOWED_FAMILIES:
        assert family in prompt
    assert "parameter_ranges" in prompt
    assert "BTC" not in prompt  # no invented data; only stats + policy


def test_propose_strategy_uses_validated_llm_json() -> None:
    gw = FakeGateway(text=_valid_payload())
    proposal = propose_strategy(gw, stats=STATS, asset_class="equity", deterministic_family="breakout")
    assert proposal.source == "llm"
    assert proposal.model_ref == "llm:m1"
    assert proposal.llm_error is None
    assert proposal.spec.family == "mean_reversion"
    assert proposal.spec.params["rsi_period"] == 10
    rationale = json.loads(proposal.spec.rationale)
    assert rationale["source"] == "llm"
    assert rationale["model"] == "m1"
    assert rationale["hypothesis"] == STATS
    assert len(gw.calls) == 1
    assert gw.calls[0]["agent"] == AGENT_NAME


def test_propose_strategy_falls_back_when_unavailable() -> None:
    gw = FakeGateway(text=_valid_payload(), available=False)
    proposal = propose_strategy(gw, stats=STATS, asset_class="equity", deterministic_family="breakout")
    assert proposal.source == "deterministic_fallback"
    assert proposal.spec.family == "breakout"
    assert proposal.model_ref is None
    assert proposal.llm_error is None
    assert gw.calls == []
    rationale = json.loads(proposal.spec.rationale)
    assert rationale["source"] == "deterministic_fallback"


def test_propose_strategy_falls_back_when_no_gateway() -> None:
    proposal = propose_strategy(
        None, stats=STATS, asset_class="equity", deterministic_family="trend_following"
    )
    assert proposal.source == "deterministic_fallback"
    assert proposal.spec.family == "trend_following"
    assert proposal.llm_error is None


def test_propose_strategy_falls_back_on_invalid_json_or_provider_error() -> None:
    bad = FakeGateway(text="not json at all")
    proposal = propose_strategy(bad, stats=STATS, asset_class="equity", deterministic_family="breakout")
    assert proposal.source == "deterministic_fallback"
    assert proposal.spec.family == "breakout"
    assert proposal.model_ref is None
    assert proposal.llm_error is not None and "ProposalError" in proposal.llm_error

    broken = FakeGateway(fail=True)
    proposal2 = propose_strategy(broken, stats=STATS, asset_class="equity", deterministic_family="breakout")
    assert proposal2.source == "deterministic_fallback"
    assert proposal2.spec.family == "breakout"
    assert proposal2.llm_error is not None and "provider down" in proposal2.llm_error
