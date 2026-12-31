from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import UUID, uuid4

from aat_core.config.constants import AgentName, AgentStatus
from aat_data.canonical import Bar
from aat_intel.agents.base import AgentContext
from aat_intel.agents.price_action import PriceActionAgent


class FakeGateway:
    def __init__(
        self,
        bars: list[Bar],
        higher_bars: list[Bar] | None = None,
        daily_bars: list[Bar] | None = None,
    ) -> None:
        self.bars = bars
        self.higher_bars = higher_bars or []
        self.daily_bars = daily_bars or []

    def get_bars(
        self,
        *,
        instrument_id: str,
        timeframe: str,
        as_of: datetime,
        start: datetime | None = None,
        end: datetime | None = None,
    ) -> list[Bar]:
        source = (
            self.bars
            if timeframe == "1h"
            else self.higher_bars
            if timeframe == "4h"
            else self.daily_bars
            if timeframe == "1d"
            else []
        )
        return [
            bar
            for bar in source
            if bar.ts <= as_of and (start is None or bar.ts >= start) and (end is None or bar.ts <= end)
        ]


def _context() -> AgentContext:
    start = datetime(2026, 12, 1, tzinfo=UTC)
    bars: list[Bar] = []
    closes = [100 + (i // 3) * 0.3 + (0.8 if i % 6 in (2, 3) else 0.0) for i in range(80)]
    for i, close in enumerate(closes):
        previous = closes[i - 1] if i else close
        bars.append(
            Bar(
                ts=start + timedelta(hours=i + 1),
                open=Decimal(str(previous)),
                high=Decimal(str(max(previous, close) + 0.4)),
                low=Decimal(str(min(previous, close) - 0.4)),
                close=Decimal(str(close)),
                volume=Decimal("1000"),
            )
        )
    return AgentContext(
        graph_run_id=uuid4(),
        instrument_id=UUID("0194a0b1-0000-7000-8000-000000000101"),
        timeframe="1h",
        as_of=bars[-1].ts,
        stale_bars=0,
        gateway=FakeGateway(bars),  # type: ignore[arg-type]
        symbol="EUR-USD",
        asset_class="forex",
    )


def test_price_action_agent_emits_causal_features_not_trade_signal() -> None:
    message = PriceActionAgent()(_context())
    assert message.agent is AgentName.PRICE_ACTION
    assert message.status is AgentStatus.OK
    assert message.model_ref == "price_action_engine:1.4.0"
    assert message.payload["directional_vote_input"] is False
    assert message.payload["confidence_semantics"] == "feature_completeness_only"
    assert message.payload["provenance"]["future_bars_excluded"] is True
    assert message.evidence and message.evidence[0].kind == "bar_window"


def test_price_action_agent_degrades_without_gateway() -> None:
    ctx = _context()
    ctx = AgentContext(
        graph_run_id=ctx.graph_run_id,
        instrument_id=ctx.instrument_id,
        timeframe=ctx.timeframe,
        as_of=ctx.as_of,
        stale_bars=ctx.stale_bars,
    )
    message = PriceActionAgent()(ctx)
    assert message.agent is AgentName.PRICE_ACTION
    assert message.status is AgentStatus.DEGRADED
    assert message.confidence == 0.0


def test_price_action_agent_reports_causal_higher_timeframe_context() -> None:
    ctx = _context()
    as_of = ctx.as_of
    start = as_of - timedelta(hours=4 * 79)
    higher_bars: list[Bar] = []
    previous = 100.0
    for index in range(80):
        close = 100.0 + index * 0.15 + (0.25 if index % 4 == 2 else 0.0)
        higher_bars.append(
            Bar(
                ts=start + timedelta(hours=4 * index),
                open=Decimal(str(previous)),
                high=Decimal(str(max(previous, close) + 0.4)),
                low=Decimal(str(min(previous, close) - 0.4)),
                close=Decimal(str(close)),
                volume=Decimal("1000"),
            )
        )
        previous = close
    daily_bars: list[Bar] = []
    daily_previous = 100.0
    daily_start = as_of - timedelta(days=79)
    for index in range(80):
        daily_close = 100.0 + index * 0.4
        daily_bars.append(
            Bar(
                ts=daily_start + timedelta(days=index),
                open=Decimal(str(daily_previous)),
                high=Decimal(str(max(daily_previous, daily_close) + 0.6)),
                low=Decimal(str(min(daily_previous, daily_close) - 0.6)),
                close=Decimal(str(daily_close)),
                volume=Decimal("1000"),
            )
        )
        daily_previous = daily_close
    ctx = AgentContext(
        graph_run_id=ctx.graph_run_id,
        instrument_id=ctx.instrument_id,
        timeframe=ctx.timeframe,
        as_of=ctx.as_of,
        stale_bars=ctx.stale_bars,
        gateway=FakeGateway(ctx.gateway.bars, higher_bars, daily_bars),  # type: ignore[union-attr,arg-type]
        symbol=ctx.symbol,
        asset_class=ctx.asset_class,
    )
    message = PriceActionAgent()(ctx)
    intermediate = message.payload["intermediate_timeframe_context"]
    higher = message.payload["higher_timeframe_context"]
    assert intermediate["available"] is True
    assert intermediate["timeframe"] == "4h"
    assert intermediate["last_bar_at"] == as_of.isoformat()
    assert higher["available"] is True
    assert higher["timeframe"] == "1d"
    assert higher["last_bar_at"] == as_of.isoformat()
    for context in (intermediate, higher):
        assert "liquidity_sweeps" in context
        assert "liquidity_levels" in context
        assert "fair_value_gaps" in context
        assert "order_block" in context
        assert "order_blocks" in context
        assert "supply_demand_zones" in context
        assert all(item["confirmed_at"] <= as_of.isoformat() for item in context["supply_demand_zones"])
        assert context["directional_vote_input"] is False
    assert message.payload["directional_vote_input"] is False
    assert message.payload["multi_timeframe_alignment"] in {"aligned", "conflict", "undetermined"}
    assert message.model_ref == "price_action_engine:1.4.0"
