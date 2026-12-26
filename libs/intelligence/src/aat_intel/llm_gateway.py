"""LLM Gateway (docs/04 §4): provider-independent LLM access with hard limits.

- allowed model list: only models in `LLM_ALLOWED_MODELS` can be called
- daily budget: `LLM_DAILY_BUDGET_USD` is enforced from `ops.llm_usage` (UTC day)
- every call (ok or failed) is logged in `ops.llm_usage` with tokens, cost and latency
- circuit breaker: after N consecutive failures calls fail fast for a cooldown window
- changing provider is configuration only (`LLM_GATEWAY_URL`, `LLM_GATEWAY_TOKEN`)

When no endpoint/token is configured the gateway is simply unavailable; callers
must degrade gracefully (no LLM = degraded, never a crash).
"""

from __future__ import annotations

import json
import os
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Protocol

from sqlalchemy import Engine, text

DEFAULT_MODEL = "gpt-4o-mini"
DEFAULT_BUDGET_USD = 1.0
DEFAULT_BREAKER_THRESHOLD = 3
DEFAULT_BREAKER_COOLDOWN_S = 300
DEFAULT_PRICES_PER_MTOK: dict[str, tuple[float, float]] = {
    # model -> (input USD per 1M tokens, output USD per 1M tokens)
    "gpt-4o-mini": (0.15, 0.60),
}


class LLMUnavailable(RuntimeError):
    """Base class: no provider, breaker open, budget exhausted, disallowed model."""


class LLMBudgetExceeded(LLMUnavailable):
    pass


class LLMProviderError(RuntimeError):
    pass


@dataclass(frozen=True)
class LLMConfig:
    provider: str = "openai-compatible"
    base_url: str | None = None
    api_key: str | None = None
    allowed_models: tuple[str, ...] = (DEFAULT_MODEL,)
    default_model: str = DEFAULT_MODEL
    daily_budget_usd: float = DEFAULT_BUDGET_USD
    breaker_threshold: int = DEFAULT_BREAKER_THRESHOLD
    breaker_cooldown_s: int = DEFAULT_BREAKER_COOLDOWN_S
    prices_per_mtok: dict[str, tuple[float, float]] = field(
        default_factory=lambda: dict(DEFAULT_PRICES_PER_MTOK)
    )

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> LLMConfig:
        source = env if env is not None else dict(os.environ)
        allowed_raw = source.get("LLM_ALLOWED_MODELS", DEFAULT_MODEL)
        allowed = tuple(m.strip() for m in allowed_raw.split(",") if m.strip()) or (DEFAULT_MODEL,)
        default_model = source.get("LLM_DEFAULT_MODEL", allowed[0])
        if default_model not in allowed:
            default_model = allowed[0]
        prices = dict(DEFAULT_PRICES_PER_MTOK)
        raw_prices = source.get("LLM_PRICES_JSON")
        if raw_prices:
            try:
                parsed = json.loads(raw_prices)
                for model, pair in parsed.items():
                    if isinstance(pair, list) and len(pair) == 2:
                        prices[str(model)] = (float(pair[0]), float(pair[1]))
            except (ValueError, TypeError):
                pass
        try:
            budget = float(source.get("LLM_DAILY_BUDGET_USD", DEFAULT_BUDGET_USD))
        except ValueError:
            budget = DEFAULT_BUDGET_USD
        return cls(
            base_url=source.get("LLM_GATEWAY_URL") or None,
            api_key=source.get("LLM_GATEWAY_TOKEN") or None,
            allowed_models=allowed,
            default_model=default_model,
            daily_budget_usd=max(0.0, budget),
            prices_per_mtok=prices,
        )


@dataclass(frozen=True)
class LLMResult:
    text: str
    model: str
    provider: str
    prompt_tokens: int
    completion_tokens: int
    cost_usd: float
    latency_ms: int


class LLMProvider(Protocol):
    name: str

    def complete(
        self, *, model: str, system: str | None, prompt: str, max_tokens: int
    ) -> tuple[str, int, int]: ...


class OpenAICompatibleProvider:
    """Minimal `/chat/completions` client (OpenAI, OpenRouter, local vLLM, ...)."""

    name = "openai-compatible"

    def __init__(self, base_url: str, api_key: str | None, *, timeout_s: float = 30.0) -> None:
        self._base = base_url.rstrip("/")
        self._key = api_key
        self._timeout = timeout_s

    def complete(
        self, *, model: str, system: str | None, prompt: str, max_tokens: int
    ) -> tuple[str, int, int]:
        import httpx

        messages: list[dict[str, str]] = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})
        headers = {"Content-Type": "application/json"}
        if self._key:
            headers["Authorization"] = f"Bearer {self._key}"
        try:
            resp = httpx.post(
                f"{self._base}/chat/completions",
                json={"model": model, "messages": messages, "max_tokens": max_tokens, "temperature": 0},
                headers=headers,
                timeout=self._timeout,
            )
        except Exception as exc:  # network error
            raise LLMProviderError(f"request failed: {type(exc).__name__}") from exc
        if resp.status_code != 200:
            raise LLMProviderError(f"HTTP {resp.status_code}")
        try:
            data = resp.json()
            content = str(data["choices"][0]["message"]["content"])
            usage = data.get("usage") or {}
            prompt_tokens = int(usage.get("prompt_tokens", 0))
            completion_tokens = int(usage.get("completion_tokens", 0))
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            raise LLMProviderError(f"malformed response: {exc}") from exc
        return content, prompt_tokens, completion_tokens


class LLMGateway:
    def __init__(
        self,
        engine: Engine,
        config: LLMConfig,
        provider: LLMProvider | None = None,
        *,
        clock: Callable[[], datetime] | None = None,
        perf_counter: Callable[[], float] | None = None,
    ) -> None:
        self._engine = engine
        self._config = config
        self._provider = provider
        if self._provider is None and config.base_url:
            self._provider = OpenAICompatibleProvider(config.base_url, config.api_key)
        self._clock = clock or (lambda: datetime.now(UTC))
        self._perf = perf_counter or time.perf_counter
        self._failures = 0
        self._breaker_until: datetime | None = None

    @property
    def config(self) -> LLMConfig:
        return self._config

    def _spent_today(self, now: datetime) -> float:
        day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        with self._engine.connect() as conn:
            value = conn.execute(
                text("SELECT coalesce(sum(cost_usd), 0) FROM ops.llm_usage WHERE occurred_at >= :start"),
                {"start": day_start},
            ).scalar()
        return float(value or 0)

    def _breaker_open(self, now: datetime) -> bool:
        return self._breaker_until is not None and now < self._breaker_until

    def available(self) -> bool:
        if self._provider is None:
            return False
        now = self._clock()
        if self._breaker_open(now):
            return False
        try:
            return self._spent_today(now) < self._config.daily_budget_usd
        except Exception:
            return False

    def _price(self, model: str) -> tuple[float, float]:
        return self._config.prices_per_mtok.get(model, (0.0, 0.0))

    def chat(
        self,
        *,
        agent: str,
        prompt: str,
        system: str | None = None,
        model: str | None = None,
        max_tokens: int = 300,
    ) -> LLMResult:
        chosen = model or self._config.default_model
        if chosen not in self._config.allowed_models:
            raise LLMUnavailable(f"model {chosen!r} is not in the allowed list")
        if self._provider is None:
            raise LLMUnavailable("no LLM provider configured")
        now = self._clock()
        if self._breaker_open(now):
            raise LLMUnavailable("circuit breaker open")
        spent = self._spent_today(now)
        if spent >= self._config.daily_budget_usd:
            raise LLMBudgetExceeded(
                f"daily LLM budget reached: spent={spent:.6f} budget={self._config.daily_budget_usd:.6f}"
            )
        started = self._perf()
        try:
            text_out, prompt_tokens, completion_tokens = self._provider.complete(
                model=chosen, system=system, prompt=prompt, max_tokens=max_tokens
            )
        except Exception as exc:
            latency_ms = int((self._perf() - started) * 1000)
            self._log(
                now,
                provider=self._provider.name,
                model=chosen,
                agent=agent,
                prompt_tokens=0,
                completion_tokens=0,
                cost_usd=0.0,
                latency_ms=latency_ms,
                ok=False,
                error=str(exc)[:300],
            )
            self._failures += 1
            if self._failures >= self._config.breaker_threshold:
                self._breaker_until = now + timedelta(seconds=self._config.breaker_cooldown_s)
            raise LLMUnavailable(f"provider error: {exc}") from exc
        latency_ms = int((self._perf() - started) * 1000)
        price_in, price_out = self._price(chosen)
        cost = (prompt_tokens * price_in + completion_tokens * price_out) / 1_000_000.0
        self._failures = 0
        self._log(
            now,
            provider=self._provider.name,
            model=chosen,
            agent=agent,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            cost_usd=cost,
            latency_ms=latency_ms,
            ok=True,
            error=None,
        )
        return LLMResult(
            text=text_out,
            model=chosen,
            provider=self._provider.name,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            cost_usd=cost,
            latency_ms=latency_ms,
        )

    def _log(
        self,
        now: datetime,
        *,
        provider: str,
        model: str,
        agent: str,
        prompt_tokens: int,
        completion_tokens: int,
        cost_usd: float,
        latency_ms: int,
        ok: bool,
        error: str | None,
    ) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO ops.llm_usage (occurred_at, provider, model, agent, prompt_tokens, "
                    "completion_tokens, cost_usd, latency_ms, ok, error) "
                    "VALUES (:at, :provider, :model, :agent, :pt, :ct, :cost, :lat, :ok, :err)"
                ),
                {
                    "at": now,
                    "provider": provider,
                    "model": model,
                    "agent": agent,
                    "pt": prompt_tokens,
                    "ct": completion_tokens,
                    "cost": round(cost_usd, 6),
                    "lat": latency_ms,
                    "ok": ok,
                    "err": error,
                },
            )


def gateway_from_env(engine: Engine, env: dict[str, str] | None = None) -> LLMGateway | None:
    """Build a gateway from environment, or None when no provider is configured."""
    config = LLMConfig.from_env(env)
    if not config.base_url:
        return None
    return LLMGateway(engine, config)
