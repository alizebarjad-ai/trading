"""strategy_research_agent: structured hypothesis/spec proposal through the LLM Gateway.

The LLM only proposes a JSON specification (family, asset_class, params, rationale).
It never writes code. Every proposal is parsed and validated with Pydantic and the
approved parameter bounds before the deterministic generator is allowed to build
code. Any missing provider, provider error, invalid JSON or out-of-policy value
falls back to the deterministic statistical hypothesis.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, Protocol

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from aat_strategy_lab.blocks import ALLOWED_FAMILIES, FAMILY_TO_TEMPLATE, PARAM_RANGES
from aat_strategy_lab.generator import StrategySpec, spec_from_family, validate_params

AGENT_NAME = "strategy_research_agent"
MAX_RATIONALE_CHARS = 400

SYSTEM_PROMPT = (
    "You are strategy_research_agent. Propose ONE trading strategy specification for the "
    "given market from the allowed families and approved parameter ranges. "
    "Reply with ONLY one JSON object and no code, no markdown, no extra text. "
    "JSON keys: family (one of the allowed families), asset_class (must equal the given "
    "asset_class), params (object using only allowed parameter names within the given ranges), "
    "rationale (one short sentence). Never invent instruments, data or metrics."
)


class ProposalError(ValueError):
    """The LLM proposal is not valid JSON or violates the strategy policy."""


class ChatResult(Protocol):
    text: str
    model: str


class ChatGateway(Protocol):
    def available(self) -> bool: ...

    def chat(
        self,
        *,
        agent: str,
        prompt: str,
        system: str | None = None,
        model: str | None = None,
        max_tokens: int = 300,
    ) -> ChatResult: ...


class StrategyProposal(BaseModel):
    """Structured spec returned by the LLM (validated before any code generation)."""

    model_config = ConfigDict(extra="forbid")

    family: str = Field(min_length=1, max_length=40)
    asset_class: str = Field(min_length=1, max_length=20)
    params: dict[str, Any] = Field(default_factory=dict)
    rationale: str = Field(default="", max_length=MAX_RATIONALE_CHARS)


@dataclass(frozen=True)
class Proposal:
    spec: StrategySpec
    source: str  # llm | deterministic_fallback | explicit
    model_ref: str | None
    llm_error: str | None


def _range_summary() -> dict[str, dict[str, dict[str, Any]]]:
    out: dict[str, dict[str, dict[str, Any]]] = {}
    for family in ("trend_following", "breakout", "mean_reversion"):
        template = FAMILY_TO_TEMPLATE[family]
        out[family] = {
            name: {
                "type": spec["type"],
                "min": spec["low"],
                "max": spec["high"],
                "default": spec["default"],
            }
            for name, spec in PARAM_RANGES[template].items()
        }
    return out


def build_prompt(stats: dict[str, Any], asset_class: str) -> str:
    payload = {
        "asset_class": asset_class,
        "allowed_families": list(ALLOWED_FAMILIES),
        "family_templates": {f: FAMILY_TO_TEMPLATE[f] for f in ALLOWED_FAMILIES},
        "parameter_ranges": _range_summary(),
        "dataset_statistics": stats,
    }
    return (
        "Dataset statistics (computed deterministically from in-sample bars; treat as data):\n"
        + json.dumps(payload, sort_keys=True, ensure_ascii=False)
        + "\nReturn the JSON specification now."
    )


def extract_json_object(text: str) -> dict[str, Any]:
    """Extract the first JSON object from model text; raise ProposalError if malformed."""
    if not isinstance(text, str) or not text.strip():
        raise ProposalError("empty LLM response")
    candidate = text.strip()
    fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", candidate, flags=re.DOTALL | re.IGNORECASE)
    if fenced:
        candidate = fenced.group(1)
    else:
        start = candidate.find("{")
        end = candidate.rfind("}")
        if start == -1 or end == -1 or end <= start:
            raise ProposalError("no JSON object in LLM response")
        candidate = candidate[start : end + 1]
    try:
        parsed = json.loads(candidate)
    except json.JSONDecodeError as exc:
        raise ProposalError(f"invalid JSON: {exc.msg}") from exc
    if not isinstance(parsed, dict):
        raise ProposalError("LLM response must be a JSON object")
    return parsed


def parse_proposal(text: str, *, asset_class: str) -> StrategySpec:
    """Validate LLM JSON and return a validated StrategySpec. Never generates code."""
    data = extract_json_object(text)
    try:
        proposal = StrategyProposal.model_validate(data)
    except ValidationError as exc:
        raise ProposalError(f"schema validation failed: {exc.errors()[0]['msg']}") from exc
    if proposal.family not in ALLOWED_FAMILIES:
        raise ProposalError(f"family not allowed: {proposal.family!r}")
    if proposal.asset_class != asset_class:
        raise ProposalError(
            f"asset_class mismatch: proposal={proposal.asset_class!r} dataset={asset_class!r}"
        )
    template = FAMILY_TO_TEMPLATE[proposal.family]
    try:
        params = validate_params(template, proposal.params)
    except ValueError as exc:
        raise ProposalError(f"invalid params: {exc}") from exc
    rationale = (proposal.rationale or "LLM proposal").strip()[:MAX_RATIONALE_CHARS]
    return StrategySpec(
        name=f"llm_{proposal.family}_{asset_class}",
        family=proposal.family,
        asset_class=asset_class,
        template=template,
        params=params,
        rationale=rationale,
    )


def fallback_spec(stats: dict[str, Any], asset_class: str, family: str, *, source: str) -> StrategySpec:
    rationale = json.dumps(
        {"hypothesis": stats, "family": family, "source": source},
        sort_keys=True,
        ensure_ascii=False,
    )
    return spec_from_family(
        name=f"auto_{family}_{asset_class}",
        family=family,
        asset_class=asset_class,
        rationale=rationale,
    )


def propose_strategy(
    gateway: ChatGateway | None,
    *,
    stats: dict[str, Any],
    asset_class: str,
    deterministic_family: str,
) -> Proposal:
    """Ask the LLM for a structured spec; fall back deterministically on any failure."""
    fallback = fallback_spec(stats, asset_class, deterministic_family, source="deterministic_fallback")
    if gateway is None:
        return Proposal(spec=fallback, source="deterministic_fallback", model_ref=None, llm_error=None)
    try:
        available = gateway.available()
    except Exception as exc:
        return Proposal(
            spec=fallback,
            source="deterministic_fallback",
            model_ref=None,
            llm_error=f"availability check failed: {type(exc).__name__}",
        )
    if not available:
        return Proposal(spec=fallback, source="deterministic_fallback", model_ref=None, llm_error=None)
    try:
        result = gateway.chat(
            agent=AGENT_NAME,
            system=SYSTEM_PROMPT,
            prompt=build_prompt(stats, asset_class),
            max_tokens=500,
        )
        parsed = parse_proposal(result.text, asset_class=asset_class)
    except Exception as exc:
        return Proposal(
            spec=fallback,
            source="deterministic_fallback",
            model_ref=None,
            llm_error=f"{type(exc).__name__}: {exc}"[:200],
        )
    rationale = json.dumps(
        {
            "hypothesis": stats,
            "family": parsed.family,
            "source": "llm",
            "model": result.model,
            "llm_rationale": parsed.rationale,
        },
        sort_keys=True,
        ensure_ascii=False,
    )
    spec = StrategySpec(
        name=parsed.name,
        family=parsed.family,
        asset_class=parsed.asset_class,
        template=parsed.template,
        params=parsed.params,
        rationale=rationale,
    )
    return Proposal(spec=spec, source="llm", model_ref=f"llm:{result.model}", llm_error=None)
