"""Integration tests for the phase 3 strategy lab on real PostgreSQL (docs/07, docs/08)."""

from __future__ import annotations

import math
import os
import tempfile
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import pytest
from aat_core.db.session import make_engine
from aat_data.canonical import Bar
from aat_data.gateway import DataGateway
from aat_data.ingest import RawCapture, ingest_bars
from aat_strategy_lab.research import ResearchConfig, run_research_cycle
from aat_strategy_lab.store import (
    LifecycleError,
    PaperActivationError,
    activate_paper,
    create_strategy,
    latest_combined_report,
    list_strategies,
    record_validation,
    transition,
)
from sqlalchemy import Engine, text

TEST_DB_URL = os.environ.get("AAT_TEST_DATABASE_URL")

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not TEST_DB_URL, reason="AAT_TEST_DATABASE_URL is not set"),
]


@pytest.fixture(scope="module")
def engine() -> Iterator[Engine]:
    assert TEST_DB_URL is not None
    from alembic import command
    from alembic.config import Config

    os.environ["AAT_MIGRATION_DATABASE_URL"] = TEST_DB_URL
    command.upgrade(Config("infra/migrations/alembic.ini"), "head")
    eng = make_engine(TEST_DB_URL)
    with eng.begin() as conn:
        conn.execute(
            text(
                "TRUNCATE ml.trade_outcome_attributions, ml.trade_learning_proposals, "
                "strategy.deployments, strategy.validation_reports, "
                "strategy.backtest_runs, strategy.strategy_versions, strategy.strategies"
            )
        )
    yield eng
    eng.dispose()


def _make_bars(n: int = 700) -> list[Bar]:
    t = datetime(2022, 1, 1, tzinfo=UTC)
    price = 150.0
    bars: list[Bar] = []
    for i in range(n):
        price *= 1.0 + 0.0007 + 0.007 * math.sin(i / 11.0) + 0.003 * math.sin(i / 4.0)
        bars.append(
            Bar(
                ts=t + timedelta(days=i + 1),
                open=Decimal(str(round(price * 0.999, 4))),
                high=Decimal(str(round(price * 1.003, 4))),
                low=Decimal(str(round(price * 0.997, 4))),
                close=Decimal(str(round(price, 4))),
                volume=Decimal("100000"),
            )
        )
    return bars


def _seed_aapl(engine: Engine) -> datetime:
    gateway = DataGateway(engine)
    inst = gateway.get_instrument("AAPL", "yahoo")
    assert inst is not None
    bars = _make_bars()
    with engine.begin() as conn:
        conn.execute(
            text(
                "DELETE FROM market_data.bars WHERE instrument_id = :i AND timeframe = '1d' "
                "AND ts BETWEEN :a AND :b"
            ),
            {
                "i": inst.instrument_id,
                "a": bars[0].ts - timedelta(days=1),
                "b": bars[-1].ts + timedelta(days=1),
            },
        )
    ingest_bars(
        engine,
        source="test",
        venue=inst.venue,
        instrument_id=inst.instrument_id,
        timeframe="1d",
        bars=bars,
        raw_captures=[RawCapture(url="test://strategy-lab", body="aapl", fetched_at=bars[-1].ts)],
        now=bars[-1].ts + timedelta(seconds=1),
    )
    return bars[-1].ts + timedelta(hours=1)


def test_research_cycle_persists_and_activation_is_gated(engine: Engine) -> None:
    as_of = _seed_aapl(engine)
    tmp_dir = tempfile.TemporaryDirectory()
    tmp_path = Path(tmp_dir.name)
    config = ResearchConfig(
        symbols=("AAPL",),
        timeframe="1d",
        as_of=as_of,
        family="breakout",
        trials=4,
        walk_forward_folds=2,
        seed=11,
        root=tmp_path / "strategies",
        reports_root=tmp_path / "reports",
    )
    summary = run_research_cycle(engine, config)
    sid = str(summary["strategy_id"])
    assert summary["status"] in {"optimized", "validated"}
    assert Path(str(summary["strategy_dir"]), "strategy.py").exists()
    assert Path(str(summary["strategy_dir"]), "manifest.json").exists()
    assert summary["technical_checks"]["ast_scan"] is True
    assert summary["technical_checks"]["no_lookahead"] is True
    assert summary["technical_checks"]["reproducible"] is True
    assert summary["technical_checks"]["strategy_contract_checks"] is True
    assert len(summary["gates"]["gates"]) == 12
    assert Path(str(config.reports_root), f"{summary['oos']['run_id']}.json").exists()

    with engine.connect() as conn:
        row = (
            conn.execute(
                text("SELECT status FROM strategy.strategy_versions WHERE strategy_id = :id AND version = 1"),
                {"id": sid},
            )
            .mappings()
            .first()
        )
        bt_count = conn.execute(
            text("SELECT count(*) FROM strategy.backtest_runs WHERE strategy_id = :id"),
            {"id": sid},
        ).scalar()
        kinds = {
            str(r[0])
            for r in conn.execute(
                text("SELECT kind FROM strategy.validation_reports WHERE strategy_id = :id"),
                {"id": sid},
            )
        }
        audit_actions = {
            str(r[0])
            for r in conn.execute(
                text("SELECT action FROM audit.events WHERE subject_id LIKE :pat"),
                {"pat": f"{sid}:%"},
            )
        }
    assert row is not None
    assert row["status"] == summary["status"]
    assert bt_count == 2
    assert {"walk_forward", "monte_carlo", "stress", "sensitivity", "combined"} <= kinds
    assert "strategy.lifecycle.changed" in audit_actions
    assert any(item["strategy_id"] == sid for item in list_strategies(engine))

    report = latest_combined_report(engine, strategy_id=sid, version=1)
    assert report is not None

    portfolio_id = str(uuid4())
    with engine.begin() as conn:
        investor_id = str(uuid4())
        conn.execute(
            text(
                "INSERT INTO core.investors (investor_id, kind, display_name, country) "
                "VALUES (:i, 'self', 'Lab', 'DE')"
            ),
            {"i": investor_id},
        )
        conn.execute(
            text(
                "INSERT INTO core.portfolios (portfolio_id, investor_id, name, mode, status) "
                "VALUES (:p, :i, 'Paper Lab', 'paper', 'draft')"
            ),
            {"p": portfolio_id, "i": investor_id},
        )

    with pytest.raises(PaperActivationError):
        activate_paper(
            engine,
            strategy_id=sid,
            version=1,
            portfolio_id=portfolio_id,
            activated_by="same_user",
            second_approver="same_user",
        )
    if not report["passed"]:
        with pytest.raises(PaperActivationError):
            activate_paper(
                engine,
                strategy_id=sid,
                version=1,
                portfolio_id=portfolio_id,
                activated_by="trader_1",
                second_approver="admin_2",
            )
        # Make the combined report pass deterministically to test the activation path itself.
        record_validation(
            engine,
            strategy_id=sid,
            version=1,
            kind="combined",
            input_runs=[],
            result={"gates": {}, "passed": True},
            passed=True,
        )
    # Ensure the version is in VALIDATED before paper activation (if it already is, this is a no-op).
    with engine.connect() as conn:
        status = conn.execute(
            text("SELECT status FROM strategy.strategy_versions WHERE strategy_id = :id"),
            {"id": sid},
        ).scalar()
    if status == "optimized":
        transition(engine, strategy_id=sid, version=1, to_status="validated", actor="test")
    deployment_id = activate_paper(
        engine,
        strategy_id=sid,
        version=1,
        portfolio_id=portfolio_id,
        activated_by="trader_1",
        second_approver="admin_2",
        capital_alloc=1000.0,
    )
    with engine.connect() as conn:
        dep = (
            conn.execute(
                text("SELECT status, mode, activated_by FROM strategy.deployments WHERE deployment_id = :d"),
                {"d": deployment_id},
            )
            .mappings()
            .first()
        )
        status_after = conn.execute(
            text("SELECT status FROM strategy.strategy_versions WHERE strategy_id = :id"),
            {"id": sid},
        ).scalar()
    assert dep is not None
    assert dep["status"] == "active"
    assert dep["mode"] == "paper"
    assert status_after == "paper"


class _FakeLLMProvider:
    name = "fake"

    def __init__(self, text: str) -> None:
        self.text = text
        self.calls = 0

    def complete(
        self, *, model: str, system: str | None, prompt: str, max_tokens: int
    ) -> tuple[str, int, int]:
        self.calls += 1
        return self.text, 120, 60


def test_research_cycle_uses_validated_llm_proposal(engine: Engine) -> None:
    import json

    from aat_intel.llm_gateway import LLMConfig, LLMGateway

    as_of = _seed_aapl(engine)
    with engine.begin() as conn:
        conn.execute(
            text(
                "TRUNCATE ml.trade_outcome_attributions, ml.trade_learning_proposals, "
                "strategy.deployments, strategy.validation_reports, "
                "strategy.backtest_runs, strategy.strategy_versions, strategy.strategies"
            )
        )
    proposal_text = json.dumps(
        {
            "family": "mean_reversion",
            "asset_class": "equity",
            "params": {"rsi_period": 10, "oversold": 28.0, "overbought": 72.0, "max_bars": 12},
            "rationale": "Range-bound behavior in the in-sample statistics.",
        }
    )
    provider = _FakeLLMProvider(proposal_text)
    config = LLMConfig(allowed_models=("m1",), default_model="m1", daily_budget_usd=5.0)
    gateway = LLMGateway(engine, config, provider)
    with tempfile.TemporaryDirectory() as td:
        run_config = ResearchConfig(
            symbols=("AAPL",),
            timeframe="1d",
            as_of=as_of,
            family=None,
            trials=2,
            walk_forward_folds=2,
            seed=5,
            root=Path(td) / "strategies",
            reports_root=Path(td) / "reports",
            llm=gateway,
        )
        summary = run_research_cycle(engine, run_config)
        manifest = json.loads(Path(str(summary["strategy_dir"]), "manifest.json").read_text(encoding="utf-8"))
    assert provider.calls == 1
    assert summary["proposal"]["source"] == "llm"
    assert summary["proposal"]["model_ref"] == "llm:m1"
    assert summary["proposal"]["llm_error"] is None
    assert summary["family"] == "mean_reversion"
    assert summary["template"] == "mean_reversion"
    assert summary["optimization"]["best_params"]["rsi_period"] >= 7
    rationale = json.loads(manifest["rationale"])
    assert rationale["source"] == "llm"
    assert rationale["model"] == "m1"
    with engine.connect() as conn:
        usage = (
            conn.execute(
                text(
                    "SELECT agent, ok, model FROM ops.llm_usage "
                    "WHERE agent = 'strategy_research_agent' ORDER BY usage_id DESC LIMIT 1"
                )
            )
            .mappings()
            .first()
        )
    assert usage is not None
    assert usage["agent"] == "strategy_research_agent"
    assert usage["ok"] is True
    assert usage["model"] == "m1"


def test_invalid_lifecycle_transition_is_rejected(engine: Engine) -> None:
    sid, version = create_strategy(
        engine,
        name="lifecycle_test",
        family="breakout",
        asset_class="equity",
        origin="generated",
        code_hash="x",
        entrypoint="strategy.py:TradingStrategy",
        params_schema={},
        manifest={},
        created_by="test",
    )
    with pytest.raises(LifecycleError):
        transition(engine, strategy_id=sid, version=version, to_status="validated", actor="test")
    transition(engine, strategy_id=sid, version=version, to_status="hypothesis", actor="test")
    with pytest.raises(LifecycleError):
        transition(engine, strategy_id=sid, version=version, to_status="paper", actor="test")
    assert all(
        item["strategy_id"] != sid or item["status"] == "hypothesis" for item in list_strategies(engine)
    )
