"""Unit tests for the correlation agent (cross-instrument matrix, fake gateway)."""

from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from aat_core.config.constants import AgentName, AgentStatus
from aat_core.contracts.agent import AgentMessage, CorrelationPayload, EvidenceRef, InputRefs
from aat_core.contracts.common import utc_now
from aat_data.canonical import Bar
from aat_data.gateway import Instrument
from aat_intel.agents.base import AgentContext
from aat_intel.agents.correlation import CorrelationAgent

AS_OF = datetime(2026, 12, 24, 15, 0, 0, tzinfo=UTC)
INSTRUMENT_IDS = {
    "A": "0194a0b1-0000-7000-8000-000000000101",
    "B": "0194a0b1-0000-7000-8000-000000000102",
    "C": "0194a0b1-0000-7000-8000-000000000201",
}


def _bars(start_price: float, drift: float, noise: float, count: int = 90) -> list[Bar]:
    """Bars whose 1-bar returns are drift + noise*sin(i), so shapes are controllable."""
    first_open = AS_OF - timedelta(hours=count)
    out: list[Bar] = []
    price = start_price
    for i in range(count):
        prev = price
        price = prev * (1.0 + drift + noise * math.sin(i + 1))
        out.append(
            Bar(
                ts=first_open + timedelta(hours=i + 1),
                open=Decimal(str(round(prev, 6))),
                high=Decimal(str(round(max(prev, price) + 0.1, 6))),
                low=Decimal(str(round(min(prev, price) - 0.1, 6))),
                close=Decimal(str(round(price, 6))),
                volume=Decimal("100"),
            )
        )
    return out


class FakeMultiGateway:
    def __init__(self, data: dict[str, list[Bar]]) -> None:
        self.data = {INSTRUMENT_IDS[s]: sorted(bars, key=lambda b: b.ts) for s, bars in data.items()}

    def list_instruments(self) -> list[Instrument]:
        out = []
        for symbol, iid in INSTRUMENT_IDS.items():
            if iid not in self.data:
                continue
            out.append(
                Instrument(
                    instrument_id=iid,
                    symbol=symbol,
                    asset_class="forex",
                    venue="test",
                    venue_symbol=symbol,
                    tick_size=Decimal("0.0001"),
                    lot_step=Decimal("0.01"),
                    contract_size=Decimal("1"),
                    min_notional=Decimal("1"),
                    base_ccy=symbol,
                    quote_ccy="USD",
                )
            )
        return out

    def get_bars(
        self,
        *,
        instrument_id: str,
        timeframe: str,
        as_of: datetime,
        start: datetime | None = None,
        end: datetime | None = None,
    ) -> list[Bar]:
        return [
            b
            for b in self.data.get(instrument_id, [])
            if b.ts <= as_of and (start is None or b.ts >= start) and (end is None or b.ts <= end)
        ]


def _ctx(gateway: Any, upstream: dict[str, AgentMessage] | None = None) -> AgentContext:
    return AgentContext(
        graph_run_id=uuid4(),
        instrument_id=UUID(INSTRUMENT_IDS["A"]),
        timeframe="1h",
        as_of=AS_OF,
        stale_bars=0,
        gateway=gateway,
        upstream=upstream or {},
    )


def _regime_message(ctx: AgentContext, regime: str) -> AgentMessage:
    return AgentMessage(
        message_id=uuid4(),
        graph_run_id=ctx.graph_run_id,
        agent=AgentName.MARKET_REGIME,
        agent_version="test",
        as_of=ctx.as_of,
        status=AgentStatus.OK,
        input_refs=InputRefs(as_of=ctx.as_of),
        confidence=0.7,
        horizon="days",
        payload={"regime": regime, "regime_probabilities": {regime: 1.0}, "model_ref": "test"},
        evidence=[EvidenceRef(kind="bars", ref="x")],
        created_at=utc_now(),
    )


def test_correlation_matrix_and_top_pairs() -> None:
    gw = FakeMultiGateway(
        {
            "A": _bars(100.0, 0.001, 0.003),
            "B": _bars(200.0, 0.002, 0.006),  # same shape as A -> corr ~ +1
            "C": _bars(300.0, -0.001, -0.003),  # mirror image of A -> corr ~ -1
        }
    )
    ctx = _ctx(gw, upstream={})
    msg = CorrelationAgent()(ctx)
    assert msg.status is AgentStatus.OK
    payload = CorrelationPayload.model_validate(msg.payload)
    assert payload.instruments == ["A", "B", "C"]
    assert payload.matrix["A"]["A"] == 1.0
    assert payload.matrix["A"]["B"] > 0.8
    assert payload.matrix["A"]["C"] < -0.8
    assert abs(payload.matrix["A"]["B"] - payload.matrix["B"]["A"]) < 1e-9
    assert payload.top_pairs
    assert {payload.top_pairs[0].a, payload.top_pairs[0].b} == {"A", "B"}
    assert payload.top_pairs[0].correlation > 0.8
    assert "lead_lag" in payload.cross_market
    assert "divergence" in payload.cross_market
    assert payload.cross_market["contagion"]["total_pairs"] == 3
    assert payload.window_bars == 60  # 90 bars -> 60-return window
    assert payload.last_bar_ts == AS_OF
    assert payload.matrix_ref.startswith("corr:v2:1h:")
    assert 0.0 < msg.confidence <= 1.0
    assert msg.evidence[0].kind == "correlation_matrix"
    assert msg.model_ref == "correlation_pearson_cross_market:v2"


def test_regime_conditioned_comes_from_upstream_regime_agent() -> None:
    gw = FakeMultiGateway({"A": _bars(100.0, 0.001, 0.003), "B": _bars(200.0, 0.002, 0.006)})
    ctx = _ctx(gw, upstream={AgentName.MARKET_REGIME.value: _regime_message(_ctx(gw), "bull")})
    payload = CorrelationPayload.model_validate(CorrelationAgent()(ctx).payload)
    assert payload.regime_conditioned == "bull"


def test_correlation_degrades_on_missing_or_thin_data() -> None:
    assert CorrelationAgent()(_ctx(None)).status is AgentStatus.DEGRADED
    one = FakeMultiGateway({"A": _bars(100.0, 0.001, 0.003)})
    msg = CorrelationAgent()(_ctx(one))
    assert msg.status is AgentStatus.DEGRADED
    assert "need 2 instruments" in (msg.rationale or "")
    # two instruments with disjoint timestamps have no common bars
    bars_a = _bars(100.0, 0.001, 0.003)
    shifted = _bars(200.0, 0.001, 0.003)
    shifted = [
        Bar(
            ts=b.ts + timedelta(minutes=30),
            open=b.open,
            high=b.high,
            low=b.low,
            close=b.close,
            volume=b.volume,
        )
        for b in shifted
    ]
    thin = FakeMultiGateway({"A": bars_a, "B": shifted})
    assert CorrelationAgent()(_ctx(thin)).status is AgentStatus.DEGRADED
