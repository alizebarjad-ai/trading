from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import UUID, uuid4

from aat_core.config.constants import AgentName, AgentStatus
from aat_data.canonical import Bar
from aat_intel.agents.base import AgentContext
from aat_intel.agents.session import SessionAgent


class FakeGateway:
    def __init__(self, bars: list[Bar]) -> None:
        self.bars = bars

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
            bar
            for bar in self.bars
            if bar.ts <= as_of and (start is None or bar.ts >= start) and (end is None or bar.ts <= end)
        ]


def _context(asset_class: str = "forex") -> AgentContext:
    start = datetime(2026, 12, 1, tzinfo=UTC)
    bars: list[Bar] = []
    for index in range(96):
        ts = start + timedelta(hours=index + 1)
        price = 100.0 + index * 0.01
        bars.append(
            Bar(
                ts=ts,
                open=Decimal(str(price - 0.01)),
                high=Decimal(str(price + 0.1)),
                low=Decimal(str(price - 0.1)),
                close=Decimal(str(price)),
                volume=Decimal("1000"),
            )
        )
    return AgentContext(
        graph_run_id=uuid4(),
        instrument_id=UUID("0194a0b1-0000-7000-8000-000000000102"),
        timeframe="1h",
        as_of=bars[-1].ts,
        stale_bars=0,
        gateway=FakeGateway(bars),  # type: ignore[arg-type]
        symbol="EUR-USD",
        asset_class=asset_class,
    )


def test_session_agent_emits_context_without_directional_authority() -> None:
    ctx = _context()
    message = SessionAgent()(ctx)
    assert message.agent is AgentName.SESSION
    assert message.status is AgentStatus.OK
    assert message.model_ref == "session_engine:1.3.0"
    assert message.payload["strategy_candidates"]["available"] is True
    assert message.payload["strategy_candidates"]["reference_price"] == str(ctx.gateway.bars[-1].close)
    assert message.payload["strategy_candidates"]["reference_price_semantics"] == "latest_closed_bar_close"
    assert message.payload["strategy_candidates"]["provenance"]["execution_authority"] is False
    assert message.payload["directional_vote_input"] is False
    assert message.payload["confidence_semantics"] == "feature_completeness_only"
    assert message.payload["provenance"]["future_bars_excluded"] is True


def test_crypto_session_agent_emits_utc_day_session_candidates() -> None:
    message = SessionAgent()(_context(asset_class="crypto"))

    assert message.status is AgentStatus.OK
    assert message.model_ref == "session_engine:1.3.0"
    assert message.payload["provenance"]["trading_day_timezone"] == "UTC"
    assert message.payload["provenance"]["trading_day_rollover_hour"] == 0
    candidates = message.payload["strategy_candidates"]
    assert candidates["available"] is True
    assert candidates["provenance"]["day_boundary_semantics"] == "utc_calendar_day"
    assert candidates["provenance"]["session_windows_semantics"] == "global_liquidity_windows_for_24x7_market"
    assert candidates["provenance"]["execution_authority"] is False


def test_session_agent_degrades_without_gateway() -> None:
    ctx = _context()
    ctx = AgentContext(
        graph_run_id=ctx.graph_run_id,
        instrument_id=ctx.instrument_id,
        timeframe=ctx.timeframe,
        as_of=ctx.as_of,
        stale_bars=ctx.stale_bars,
    )
    message = SessionAgent()(ctx)
    assert message.agent is AgentName.SESSION
    assert message.status is AgentStatus.DEGRADED
    assert message.confidence == 0.0
