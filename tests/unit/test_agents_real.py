"""Unit tests for the real technical and regime agents with a fake data gateway."""

from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import UUID, uuid4

from aat_core.config.constants import AgentName, AgentStatus, MarketRegime
from aat_core.contracts.agent import MarketRegimePayload, TechnicalPayload
from aat_data.canonical import Bar
from aat_data.gateway import DataGateway
from aat_intel.agents.base import AgentContext, load_bars
from aat_intel.agents.regime import MarketRegimeAgent
from aat_intel.agents.technical import TechnicalAgent

AS_OF = datetime(2026, 12, 24, 15, 0, 0, tzinfo=UTC)
ONE_HOUR = 3600


class FakeGateway:
    """Duck-typed DataGateway: returns the synthetic bars it was given (as_of is respected)."""

    def __init__(self, bars: list[Bar]) -> None:
        self.bars = sorted(bars, key=lambda b: b.ts)

    def get_bars(
        self,
        *,
        instrument_id: str,
        timeframe: str,
        as_of: datetime,
        start: datetime | None = None,
        end: datetime | None = None,
    ) -> list[Bar]:
        out = [
            b
            for b in self.bars
            if b.ts <= as_of and (start is None or b.ts >= start) and (end is None or b.ts <= end)
        ]
        return out


def make_bars(
    count: int,
    *,
    start_price: float = 100.0,
    step: float = 0.2,
    noise: float = 0.05,
    end: datetime = AS_OF,
) -> list[Bar]:
    """Hourly bars ending at `end`, with a linear trend plus small deterministic wiggle."""
    bars: list[Bar] = []
    first_open = end - timedelta(hours=count)
    for i in range(count):
        ts = first_open + timedelta(hours=i + 1)
        price = start_price + i * step + noise * math.sin(i)
        bars.append(
            Bar(
                ts=ts,
                open=Decimal(str(round(price - step / 2, 6))),
                high=Decimal(str(round(price + 0.3, 6))),
                low=Decimal(str(round(price - 0.3, 6))),
                close=Decimal(str(round(price, 6))),
                volume=Decimal("1000"),
            )
        )
    return bars


def make_ctx(bars: list[Bar] | None, *, as_of: datetime = AS_OF, timeframe: str = "1h") -> AgentContext:
    gateway: DataGateway | None = None
    if bars is not None:
        gateway = FakeGateway(bars)  # type: ignore[assignment]
    return AgentContext(
        graph_run_id=uuid4(),
        instrument_id=UUID("0194a0b1-0000-7000-8000-000000000101"),
        timeframe=timeframe,
        as_of=as_of,
        stale_bars=0,
        gateway=gateway,
    )


def test_technical_agent_detects_uptrend_with_valid_payload() -> None:
    ctx = make_ctx(make_bars(120, step=0.4))
    msg = TechnicalAgent()(ctx)
    assert msg.status is AgentStatus.OK
    assert msg.agent is AgentName.TECHNICAL
    payload = TechnicalPayload.model_validate(msg.payload)
    assert payload.trend_direction == "up"
    assert payload.timeframe == "1h"
    assert payload.key_levels_support and payload.key_levels_resistance
    assert payload.key_levels_resistance[0] > payload.key_levels_support[0]
    assert {"close", "sma_20", "ema_20", "atr_14", "vol_20"} <= set(payload.indicators)
    assert 0.05 <= msg.confidence <= 1.0
    assert msg.evidence and msg.evidence[0].kind == "bar"
    assert msg.model_ref == "technical_v1"


def test_technical_agent_detects_downtrend() -> None:
    ctx = make_ctx(make_bars(120, start_price=200.0, step=-0.4))
    payload = TechnicalPayload.model_validate(TechnicalAgent()(ctx).payload)
    assert payload.trend_direction == "down"


def test_technical_agent_degrades_without_enough_history_or_source() -> None:
    assert TechnicalAgent()(make_ctx(None)).status is AgentStatus.DEGRADED
    short = TechnicalAgent()(make_ctx(make_bars(20)))
    assert short.status is AgentStatus.DEGRADED
    assert "insufficient history" in (short.rationale or "")


def test_regime_agent_returns_normalised_probabilities() -> None:
    for step in (0.4, -0.4, 0.0):
        ctx = make_ctx(make_bars(150, step=step))
        msg = MarketRegimeAgent()(ctx)
        assert msg.status is AgentStatus.OK
        payload = MarketRegimePayload.model_validate(msg.payload)
        assert abs(sum(payload.regime_probabilities.values()) - 1.0) < 1e-6
        assert abs(msg.confidence - payload.regime_probabilities[payload.regime.value]) < 1e-4
        assert msg.model_ref == "regime_rules:v1"


def test_regime_agent_labels_clear_trends() -> None:
    up = MarketRegimePayload.model_validate(MarketRegimeAgent()(make_ctx(make_bars(150, step=0.5))).payload)
    down = MarketRegimePayload.model_validate(
        MarketRegimeAgent()(make_ctx(make_bars(150, start_price=300.0, step=-0.5))).payload
    )
    assert up.regime is MarketRegime.BULL
    assert down.regime is MarketRegime.BEAR


def test_regime_agent_degrades_without_enough_data() -> None:
    assert MarketRegimeAgent()(make_ctx(None)).status is AgentStatus.DEGRADED
    assert MarketRegimeAgent()(make_ctx(make_bars(30))).status is AgentStatus.DEGRADED


def test_load_bars_respects_as_of_and_lookback_window() -> None:
    bars = make_bars(120)
    ctx = make_ctx(bars, as_of=AS_OF - timedelta(hours=30))
    visible = load_bars(ctx)
    assert len(visible) == 90
    assert max(b.ts for b in visible) <= ctx.as_of
    # the 2x calendar window still yields up to `count` newest visible bars
    assert len(load_bars(make_ctx(bars), count=50)) == 50
