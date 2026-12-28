"""Integration tests for risk kernel persistence on real PostgreSQL (docs/02 §8, docs/06)."""

from __future__ import annotations

import os
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from aat_core.config.constants import Mode
from aat_core.contracts.signing import verify_decision
from aat_risk.context import InstrumentInfo, RiskContext
from aat_risk.kernel import evaluate_decision
from aat_risk.policy import DEFAULT_PARAMS
from aat_risk.store import (
    KillSwitchError,
    active_kill_switches,
    create_policy,
    load_policy,
    persist_decision,
    release_kill_switch,
    trigger_kill_switch,
    upsert_daily_state,
)
from sqlalchemy import Engine, text

from tests.unit.risk.risk_helpers import BAR_TS, NOW, make_intent

TEST_DB_URL = os.environ.get("AAT_TEST_DATABASE_URL")

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not TEST_DB_URL, reason="AAT_TEST_DATABASE_URL is not set"),
]

KEY = b"risk-kernel-integration-key"


@pytest.fixture(scope="module")
def engine() -> Iterator[Engine]:
    assert TEST_DB_URL is not None
    from aat_core.db.session import make_engine
    from alembic import command
    from alembic.config import Config

    os.environ["AAT_MIGRATION_DATABASE_URL"] = TEST_DB_URL
    command.upgrade(Config("infra/migrations/alembic.ini"), "head")
    eng = make_engine(TEST_DB_URL)
    yield eng
    eng.dispose()


def _ctx(portfolio_id: object, **overrides: object) -> RiskContext:
    data: dict[str, object] = {
        "now": NOW,
        "environment": "dev",
        "portfolio_mode": Mode.PAPER,
        "investor_kind": "self",
        "legal_activation": False,
        "account_status": "enabled",
        "instrument": InstrumentInfo(
            symbol="BTC-USD",
            asset_class="crypto",
            contract_size=Decimal("1"),
            tick_size=Decimal("0.01"),
            lot_step=Decimal("1"),
            min_notional=Decimal("100"),
            spread_bps=Decimal("2"),
            avg_bar_volume=Decimal("5000000"),
            bid=Decimal("149.985"),
            ask=Decimal("150.015"),
            spread_ts=BAR_TS,
        ),
        "timeframe_seconds": 3600,
        "last_bar_ts": BAR_TS,
        "deployment_active": True,
        "deployment_mode": "paper",
        "strategy_family": "trend_following",
        "regime": "bull",
        "equity": Decimal("100000"),
        "start_equity": Decimal("100000"),
        "realized_pnl": Decimal("0"),
        "unrealized_pnl": Decimal("0"),
        "peak_equity": Decimal("100000"),
    }
    data.update(overrides)
    return RiskContext(**data)  # type: ignore[arg-type]


def test_global_default_policy_exists_after_migration(engine: Engine) -> None:
    policy = load_policy(engine, uuid4())
    assert policy.portfolio_id is None
    assert policy.version >= 1
    assert policy.risk_per_trade_pct == Decimal("0.25")
    assert policy.max_leverage == Decimal("0")


def _seed_portfolio(engine: Engine, portfolio_id: object) -> None:
    investor_id = uuid4()
    account_id = uuid4()
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO core.investors (investor_id, kind, display_name, country) "
                "VALUES (:id, 'self', 'Risk Test', 'DE')"
            ),
            {"id": str(investor_id)},
        )
        conn.execute(
            text(
                "INSERT INTO core.portfolios (portfolio_id, investor_id, name, mode, status) "
                "VALUES (:pid, :iid, 'Risk Test', 'paper', 'active')"
            ),
            {"pid": str(portfolio_id), "iid": str(investor_id)},
        )
        conn.execute(
            text(
                "INSERT INTO core.accounts (account_id, portfolio_id, venue, venue_account_ref, "
                "asset_classes, base_currency, credentials_ref, status) "
                "VALUES (:aid, :pid, 'paper', :ref, '{equity}', 'USD', 'vault://test', 'enabled')"
            ),
            {"aid": str(account_id), "pid": str(portfolio_id), "ref": str(account_id)},
        )


def _unique_intent(portfolio_id: object) -> object:
    return make_intent(portfolio_id=portfolio_id, strategy_id=uuid4(), instrument_id=uuid4())


def test_policy_versions_append_and_audit(engine: Engine) -> None:
    portfolio_id = uuid4()
    _seed_portfolio(engine, portfolio_id)
    first_id, first_version = create_policy(
        engine, params=DEFAULT_PARAMS, approved_by="trader", portfolio_id=portfolio_id
    )
    second_params = dict(DEFAULT_PARAMS)
    second_params["risk_per_trade_pct"] = "0.10"
    second_id, second_version = create_policy(
        engine, params=second_params, approved_by="risk_admin", portfolio_id=portfolio_id
    )
    assert second_version == first_version + 1
    assert first_id != second_id
    loaded = load_policy(engine, portfolio_id)
    assert loaded.policy_id == second_id
    assert loaded.version == second_version
    assert loaded.risk_per_trade_pct == Decimal("0.10")
    with engine.connect() as conn:
        n = conn.execute(
            text(
                "SELECT count(*) FROM audit.events WHERE action = 'risk.policy.changed' "
                "AND subject_type = 'risk_policy' AND subject_id IN (:a, :b)"
            ),
            {"a": str(first_id), "b": str(second_id)},
        ).scalar()
    assert int(n or 0) == 2


def test_decision_persist_is_idempotent_and_signed(engine: Engine) -> None:
    portfolio_id = uuid4()
    intent = _unique_intent(portfolio_id)
    policy = load_policy(engine, portfolio_id)
    decision = evaluate_decision(intent, policy, _ctx(portfolio_id), signing_key=KEY)
    assert decision.approved_quantity == Decimal("83")

    first = persist_decision(engine, decision)
    second = persist_decision(engine, decision)
    assert first == second == decision.risk_decision_id
    with engine.connect() as conn:
        rows = (
            conn.execute(
                text(
                    "SELECT risk_decision_id, verdict, approved_qty, decision_ref FROM risk.risk_decisions "
                    "WHERE decision_ref = :ref"
                ),
                {"ref": decision.decision_ref},
            )
            .mappings()
            .all()
        )
        audit_count = conn.execute(
            text(
                "SELECT count(*) FROM audit.events WHERE action = 'risk.decision.made' "
                "AND subject_type = 'risk_decision' AND subject_id = :sid"
            ),
            {"sid": str(decision.risk_decision_id)},
        ).scalar()
    assert len(rows) == 1
    assert rows[0]["verdict"] == "approve"
    assert int(audit_count or 0) == 1
    # signature survives persistence and still verifies
    assert verify_decision(decision, KEY, now=NOW, max_age_s=30) is None


def test_halted_decision_marks_daily_state(engine: Engine) -> None:
    portfolio_id = uuid4()
    day = date(2026, 12, 24)
    upsert_daily_state(
        engine,
        portfolio_id=portfolio_id,
        trading_day=day,
        start_equity=Decimal("100000"),
        peak_equity=Decimal("100000"),
    )
    intent = _unique_intent(portfolio_id)
    policy = load_policy(engine, portfolio_id)
    decision = evaluate_decision(
        intent, policy, _ctx(portfolio_id, realized_pnl=Decimal("-1000")), signing_key=KEY
    )
    assert decision.verdict.value == "reject"
    assert decision.reason_codes == ["R007"]
    persist_decision(engine, decision, halted=True, trading_day=day)
    with engine.connect() as conn:
        halted = conn.execute(
            text("SELECT halted FROM risk.daily_state WHERE portfolio_id = :pid AND trading_day = :day"),
            {"pid": str(portfolio_id), "day": day},
        ).scalar()
    assert halted is True


def test_kill_switch_trigger_release_needs_two_approvers(engine: Engine) -> None:
    portfolio_id = str(uuid4())
    now = datetime(2026, 12, 24, 16, 0, tzinfo=UTC)
    ks_id = trigger_kill_switch(
        engine,
        scope="portfolio",
        scope_ref=portfolio_id,
        reason="daily loss halt",
        triggered_by="system",
        occurred_at=now,
    )
    # idempotent while already triggered
    assert (
        trigger_kill_switch(
            engine,
            scope="portfolio",
            scope_ref=portfolio_id,
            reason="again",
            triggered_by="system",
            occurred_at=now,
        )
        == ks_id
    )
    active = [row for row in active_kill_switches(engine) if row["scope_ref"] == portfolio_id]
    assert len(active) == 1 and active[0]["id"] == ks_id
    # same approver twice is not four-eyes
    with pytest.raises(KillSwitchError):
        release_kill_switch(
            engine,
            kill_switch_id=ks_id,
            released_by="alice",
            second_approver="alice",
            reason="resolved",
            occurred_at=now + timedelta(minutes=1),
        )
    release_kill_switch(
        engine,
        kill_switch_id=ks_id,
        released_by="alice",
        second_approver="bob",
        reason="resolved",
        occurred_at=now + timedelta(minutes=1),
    )
    active_after = [row for row in active_kill_switches(engine) if row["scope_ref"] == portfolio_id]
    assert active_after == []
    with pytest.raises(KillSwitchError):
        release_kill_switch(
            engine,
            kill_switch_id=ks_id,
            released_by="alice",
            second_approver="bob",
            reason="again",
            occurred_at=now + timedelta(minutes=2),
        )
    with engine.connect() as conn:
        actions = {
            str(r[0])
            for r in conn.execute(
                text(
                    "SELECT action FROM audit.events WHERE subject_type = 'kill_switch' "
                    "AND subject_id = :sid ORDER BY seq"
                ),
                {"sid": f"portfolio:{portfolio_id}"},
            ).all()
        }
    assert {"risk.kill_switch.triggered", "risk.kill_switch.released"} <= actions


def test_invalid_kill_switch_scope() -> None:
    with pytest.raises(KillSwitchError):
        trigger_kill_switch(
            engine=None,  # type: ignore[arg-type]
            scope="universe",
            scope_ref=None,
            reason="x",
            triggered_by="system",
        )


def test_kill_switch_is_enforced_by_kernel_against_instrument_context(engine: Engine) -> None:
    from aat_risk.context import KillSwitch

    portfolio_id = uuid4()
    policy = load_policy(engine, portfolio_id)
    intent = _unique_intent(portfolio_id)
    ctx = _ctx(
        portfolio_id,
        kill_switches=(KillSwitch(scope="portfolio", scope_ref=str(portfolio_id), state="triggered"),),
    )
    decision = evaluate_decision(intent, policy, ctx, signing_key=KEY)
    assert decision.verdict.value == "reject"
    assert decision.reason_codes == ["R006"]
    assert decision.account_id == intent.account_id
    assert str(decision.portfolio_id) == str(portfolio_id)
