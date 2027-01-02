"""Integration tests for the Risk Kernel internal HTTP service (docs/03 §3, docs/06)."""

from __future__ import annotations

import os
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import uuid4

import pytest
from aat_risk.context_loader import ContextUnavailable, _fx_rate_quote_to_base
from aat_risk_service.service import create_app
from aat_risk_service.settings import Settings
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

TEST_DB_URL = os.environ.get("AAT_TEST_DATABASE_URL")

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not TEST_DB_URL, reason="AAT_TEST_DATABASE_URL is not set"),
]

AAPL_ID = "0194a0b1-0000-7000-8000-000000000001"
NOW = datetime(2026, 12, 24, 15, 0, 5, tzinfo=UTC)  # Thursday 15:00 UTC -> US session open
BAR_TS = datetime(2026, 12, 24, 15, 0, 0, tzinfo=UTC)
KEY = b"risk-service-integration-key"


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


def _settings(token: str | None = None) -> Settings:
    data: dict[str, Any] = {
        "AAT_ENV": "dev",
        "DATABASE_URL": TEST_DB_URL,
        "RISK_SIGNING_KEY": KEY.decode(),
    }
    if token is not None:
        data["INTERNAL_SERVICE_TOKEN"] = token
    return Settings(**data)  # type: ignore[arg-type]


def _client(engine: Engine, *, now_millis: datetime = NOW, token: str | None = None) -> TestClient:
    app = create_app(
        _settings(token),
        engine=engine,
        signing_key=KEY,
        now_fn=lambda: now_millis,
    )
    return TestClient(app)


def _seed_market(engine: Engine) -> None:
    ingest_run_id = str(uuid4())
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO market_data.ingest_runs (ingest_run_id, dataset, source, started_at, "
                "finished_at, rows_written, data_version, status) "
                "VALUES (:id, 'bars', 'pytest', :ts, :ts, 1, 'v-test', 'success')"
            ),
            {"id": ingest_run_id, "ts": BAR_TS},
        )
        conn.execute(
            text(
                "INSERT INTO market_data.bars (instrument_id, timeframe, ts, open, high, low, close, "
                "volume, source, ingest_run_id, received_at) "
                "VALUES (:iid, '1h', :ts, 148, 152, 147, 150, 5000000, 'pytest', :rid, :received) "
                "ON CONFLICT (instrument_id, timeframe, ts) DO UPDATE SET "
                "volume = EXCLUDED.volume, received_at = EXCLUDED.received_at"
            ),
            {"iid": AAPL_ID, "ts": BAR_TS, "rid": ingest_run_id, "received": BAR_TS},
        )
        conn.execute(
            text(
                "INSERT INTO market_data.spreads (spread_id, instrument_id, ts, bid, ask, spread_bps, received_at) "
                "VALUES (gen_random_uuid(), :iid, :ts, 149.985, 150.015, 2, :received) "
                "ON CONFLICT DO NOTHING"
            ),
            {"iid": AAPL_ID, "ts": BAR_TS, "received": BAR_TS},
        )


def _seed_regime(engine: Engine, *, regime: str = "bull") -> None:
    graph_run_id = str(uuid4())
    agent_run_id = str(uuid4())
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO intel.graph_runs (graph_run_id, instrument_id, timeframe, as_of, status) "
                "VALUES (:gid, :iid, '1h', :ts, 'ok')"
            ),
            {"gid": graph_run_id, "iid": AAPL_ID, "ts": BAR_TS},
        )
        conn.execute(
            text(
                "INSERT INTO intel.agent_runs (run_id, agent, graph_run_id, as_of, input_refs, output, "
                "schema_version, status) VALUES (:rid, 'market_regime_agent', :gid, :ts, "
                "'{}'::jsonb, CAST(:out AS jsonb), '1.0', 'ok')"
            ),
            {"rid": agent_run_id, "gid": graph_run_id, "ts": BAR_TS, "out": f'{{"regime": "{regime}"}}'},
        )


def _seed_portfolio(engine: Engine) -> dict[str, str]:
    investor_id = str(uuid4())
    portfolio_id = str(uuid4())
    account_id = str(uuid4())
    strategy_id = str(uuid4())
    deployment_id = str(uuid4())
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO core.investors (investor_id, kind, display_name, country) "
                "VALUES (:id, 'self', 'Service Test', 'DE')"
            ),
            {"id": investor_id},
        )
        conn.execute(
            text(
                "INSERT INTO core.portfolios (portfolio_id, investor_id, name, mode, status) "
                "VALUES (:pid, :iid, 'Service Test', 'paper', 'active')"
            ),
            {"pid": portfolio_id, "iid": investor_id},
        )
        conn.execute(
            text(
                "INSERT INTO core.accounts (account_id, portfolio_id, venue, venue_account_ref, "
                "asset_classes, base_currency, credentials_ref, status) "
                "VALUES (:aid, :pid, 'paper', :ref, '{equity}', 'USD', 'vault://test', 'enabled')"
            ),
            {"aid": account_id, "pid": portfolio_id, "ref": account_id},
        )
        conn.execute(
            text(
                "INSERT INTO risk.connectivity_status (venue, connected, reported_at, detail) "
                "VALUES ('paper', TRUE, :ts, '{}'::jsonb) "
                "ON CONFLICT (venue) DO UPDATE SET connected = TRUE, reported_at = EXCLUDED.reported_at"
            ),
            {"ts": NOW},
        )
        conn.execute(
            text(
                "INSERT INTO strategy.strategies (strategy_id, name, family, asset_class, origin) "
                "VALUES (:sid, 'Service Trend', 'trend_following', 'equity', 'human')"
            ),
            {"sid": strategy_id},
        )
        conn.execute(
            text(
                "INSERT INTO strategy.strategy_versions (strategy_id, version, code_hash, entrypoint, "
                "params_schema, manifest, status, created_by) "
                "VALUES (:sid, 1, 'hash-service', 'strategy:generate', '{}'::jsonb, '{}'::jsonb, "
                "'paper', 'pytest')"
            ),
            {"sid": strategy_id},
        )
        conn.execute(
            text(
                "INSERT INTO strategy.deployments (deployment_id, strategy_id, version, portfolio_id, "
                "mode, params, status, activated_by, activated_at) "
                "VALUES (:did, :sid, 1, :pid, 'paper', '{}'::jsonb, 'active', 'pytest', :at)"
            ),
            {"did": deployment_id, "sid": strategy_id, "pid": portfolio_id, "at": BAR_TS},
        )
        conn.execute(
            text(
                "INSERT INTO risk.daily_state (portfolio_id, trading_day, start_equity, realized_pnl, "
                "unrealized_pnl, peak_equity, open_risk, halted) "
                "VALUES (:pid, :day, 100000, 0, 0, 100000, 0, FALSE) "
                "ON CONFLICT (portfolio_id, trading_day) DO UPDATE SET "
                "start_equity = 100000, peak_equity = 100000, halted = FALSE"
            ),
            {"pid": portfolio_id, "day": NOW.date()},
        )
    return {
        "portfolio_id": portfolio_id,
        "account_id": account_id,
        "strategy_id": strategy_id,
    }


def _intent(ids: dict[str, str], **overrides: Any) -> dict[str, Any]:
    intent: dict[str, Any] = {
        "portfolio_id": ids["portfolio_id"],
        "account_id": ids["account_id"],
        "mode": "paper",
        "strategy_id": ids["strategy_id"],
        "strategy_version": 1,
        "instrument_id": AAPL_ID,
        "side": "buy",
        "intent_type": "entry",
        "signal_bar_ts": BAR_TS.isoformat(),
        "entry_ref_price": "150",
        "stop_price": "147",
        "as_of": NOW.isoformat(),
    }
    intent.update(overrides)
    return {"schema_version": "1.0", "intent": intent}


def test_evaluate_approves_persists_and_signing_verifies(engine: Engine) -> None:
    _seed_market(engine)
    _seed_regime(engine)
    ids = _seed_portfolio(engine)
    client = _client(engine)
    body = _intent(ids)

    response = client.post("/internal/risk/evaluate", json=body)
    assert response.status_code == 200, response.text
    decision = response.json()
    assert decision["verdict"] == "approve"
    assert decision["reason_codes"] == []
    assert Decimal(decision["approved_quantity"]) == Decimal("83.33333")
    assert decision["signature"].startswith("hmac-sha256:")
    assert decision["portfolio_id"] == ids["portfolio_id"]
    assert decision["decided_at"] == NOW.isoformat().replace("+00:00", "Z")

    verified = client.post("/internal/risk/verify-signature", json=decision)
    assert verified.status_code == 200
    assert verified.json()["valid"] is True
    assert verified.json()["error"] is None
    assert verified.json()["max_age_s"] == 30

    with engine.connect() as conn:
        row = conn.execute(
            text(
                "SELECT verdict, approved_qty, signature FROM risk.risk_decisions WHERE decision_ref = :ref"
            ),
            {"ref": decision["decision_ref"]},
        ).first()
        audit_count = conn.execute(
            text(
                "SELECT count(*) FROM audit.events WHERE action = 'risk.decision.made' AND subject_id = :sid"
            ),
            {"sid": decision["risk_decision_id"]},
        ).scalar()
    assert row is not None
    assert row[0] == "approve"
    assert Decimal(str(row[1])) == Decimal("83.33333")
    assert row[2] == decision["signature"]
    assert int(audit_count or 0) == 1


def test_flatten_decision_requires_reduce_only_market_order(engine: Engine) -> None:
    _seed_market(engine)
    _seed_regime(engine)
    ids = _seed_portfolio(engine)
    client = _client(engine)
    flatten_intent = _intent(
        ids,
        intent_type="flatten",
        side="sell",
        stop_price=None,
        requested_quantity="1",
        position_id=str(uuid4()),
    )
    not_reduce_only = {
        **flatten_intent,
        "order": {"order_type": "market", "reduce_only": False},
    }
    rejected = client.post("/internal/risk/evaluate", json=not_reduce_only)
    assert rejected.status_code == 422
    assert rejected.json()["type"].endswith("/exit-requires-reduce-only")

    non_market = {
        **flatten_intent,
        "order": {"order_type": "limit", "limit_price": "149", "reduce_only": True},
    }
    rejected_market = client.post("/internal/risk/evaluate", json=non_market)
    assert rejected_market.status_code == 422
    assert rejected_market.json()["type"].endswith("/flatten-market-only")


def test_evaluate_replays_idempotently_for_same_intent(engine: Engine) -> None:
    _seed_market(engine)
    _seed_regime(engine)
    ids = _seed_portfolio(engine)
    client = _client(engine)
    body = _intent(ids)

    first = client.post("/internal/risk/evaluate", json=body).json()
    second = client.post("/internal/risk/evaluate", json=body).json()
    assert first["risk_decision_id"] == second["risk_decision_id"]
    assert first["signature"] == second["signature"]
    with engine.connect() as conn:
        count = conn.execute(
            text("SELECT count(*) FROM risk.risk_decisions WHERE decision_ref = :ref"),
            {"ref": first["decision_ref"]},
        ).scalar()
    assert int(count or 0) == 1


def test_evaluate_rejects_stale_signal_with_r012(engine: Engine) -> None:
    _seed_market(engine)
    _seed_regime(engine)
    ids = _seed_portfolio(engine)
    client = _client(engine)
    body = _intent(ids, as_of=(BAR_TS - timedelta(seconds=120)).isoformat())

    response = client.post("/internal/risk/evaluate", json=body)
    assert response.status_code == 200
    decision = response.json()
    assert decision["verdict"] == "reject"
    assert decision["reason_codes"] == ["R012"]


def test_verify_signature_detects_tampering_and_expiry(engine: Engine) -> None:
    _seed_market(engine)
    _seed_regime(engine)
    ids = _seed_portfolio(engine)
    client = _client(engine)
    decision = client.post("/internal/risk/evaluate", json=_intent(ids)).json()

    tampered = dict(decision)
    tampered["approved_quantity"] = "80"
    invalid = client.post("/internal/risk/verify-signature", json=tampered).json()
    assert invalid["valid"] is False
    assert invalid["error"] == "SIGNATURE_INVALID"

    expired_client = _client(engine, now_millis=NOW + timedelta(seconds=120))
    expired = expired_client.post("/internal/risk/verify-signature", json=decision).json()
    assert expired["valid"] is False
    assert expired["error"] == "DECISION_EXPIRED"

    unsigned = dict(decision)
    del unsigned["signature"]
    assert client.post("/internal/risk/verify-signature", json=unsigned).status_code == 422


def test_portfolio_check_endpoint(engine: Engine) -> None:
    _seed_market(engine)
    _seed_regime(engine)
    ids = _seed_portfolio(engine)
    client = _client(engine)

    approved = client.post(
        "/internal/risk/portfolio-check",
        json={
            "portfolio_id": ids["portfolio_id"],
            "target_weights": {"AAPL": "0.1", "MSFT": "0.1"},
            "correlation_clusters": [["AAPL", "MSFT"]],
        },
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["verdict"] == "approve"

    rejected = client.post(
        "/internal/risk/portfolio-check",
        json={
            "portfolio_id": ids["portfolio_id"],
            "target_weights": {"AAPL": "0.25"},
            "correlation_clusters": [["AAPL", "MSFT"]],
        },
    )
    assert rejected.status_code == 200
    assert rejected.json()["verdict"] == "reject"
    assert rejected.json()["reason_codes"] == ["R016"]


def test_emergency_halt_commits_state_event_and_blocks_new_entries(engine: Engine) -> None:
    _seed_market(engine)
    _seed_regime(engine)
    ids = _seed_portfolio(engine)
    client = _client(engine)

    response = client.post(
        "/internal/risk/emergency-halt",
        json={
            "scope": "portfolio",
            "scope_ref": ids["portfolio_id"],
            "reason": "operator halt",
            "actor": "trader-1",
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["state"] == "triggered"
    assert body["halted_portfolios"] == [ids["portfolio_id"]]
    assert body["event_subject"] == "risk.kill_switch.triggered"

    with engine.connect() as conn:
        ks_state = conn.execute(
            text("SELECT state FROM risk.kill_switch WHERE id = :id"),
            {"id": body["kill_switch_id"]},
        ).scalar()
        halted = conn.execute(
            text("SELECT halted FROM risk.daily_state WHERE portfolio_id = :pid AND trading_day = :day"),
            {"pid": ids["portfolio_id"], "day": NOW.date()},
        ).scalar()
        outbox = conn.execute(
            text(
                "SELECT count(*) FROM ops.outbox WHERE subject = 'risk.kill_switch.triggered' "
                "AND payload->>'kill_switch_id' = :kid"
            ),
            {"kid": str(body["kill_switch_id"])},
        ).scalar()
    assert ks_state == "triggered"
    assert halted is True
    assert int(outbox or 0) >= 1

    decision = client.post("/internal/risk/evaluate", json=_intent(ids)).json()
    assert decision["verdict"] == "reject"
    assert decision["reason_codes"] == ["R006"]

    bad = client.post(
        "/internal/risk/emergency-halt",
        json={"scope": "portfolio", "reason": "no ref", "actor": "trader-1"},
    )
    assert bad.status_code == 422
    assert bad.headers["content-type"].startswith("application/problem+json")


def test_evaluate_unknown_portfolio_fails_closed(engine: Engine) -> None:
    client = _client(engine)
    body = {
        "schema_version": "1.0",
        "intent": {
            "portfolio_id": str(uuid4()),
            "account_id": str(uuid4()),
            "mode": "paper",
            "strategy_id": str(uuid4()),
            "strategy_version": 1,
            "instrument_id": AAPL_ID,
            "side": "buy",
            "intent_type": "entry",
            "signal_bar_ts": BAR_TS.isoformat(),
            "entry_ref_price": "150",
            "stop_price": "147",
            "as_of": NOW.isoformat(),
        },
    }
    response = client.post("/internal/risk/evaluate", json=body)
    assert response.status_code == 422
    assert response.headers["content-type"].startswith("application/problem+json")
    assert response.json()["type"].endswith("/risk-context-unavailable")


def test_service_token_is_enforced_when_configured(engine: Engine) -> None:
    ids = _seed_portfolio(engine)
    client = _client(engine, token="internal-secret")
    payload = {"portfolio_id": ids["portfolio_id"], "target_weights": {}}

    assert client.post("/internal/risk/portfolio-check", json=payload).status_code == 401
    wrong = client.post("/internal/risk/portfolio-check", json=payload, headers={"X-Service-Token": "nope"})
    assert wrong.status_code == 401
    ok = client.post(
        "/internal/risk/portfolio-check", json=payload, headers={"X-Service-Token": "internal-secret"}
    )
    assert ok.status_code == 200
    assert ok.json()["verdict"] == "approve"


def _add_second_portfolio(engine: Engine, ids: dict[str, str], *, snapshot: tuple[str, str] | None) -> str:
    """Second portfolio for the same investor; optionally a snapshot (nav, gross)."""
    second_id = str(uuid4())
    with engine.begin() as conn:
        investor_id = conn.execute(
            text("SELECT investor_id FROM core.portfolios WHERE portfolio_id = :pid"),
            {"pid": ids["portfolio_id"]},
        ).scalar()
        conn.execute(
            text(
                "INSERT INTO core.portfolios (portfolio_id, investor_id, name, mode, status) "
                "VALUES (:pid, :iid, 'Second Portfolio', 'paper', 'active')"
            ),
            {"pid": second_id, "iid": investor_id},
        )
        if snapshot is not None:
            nav, gross = snapshot
            conn.execute(
                text(
                    "INSERT INTO core.portfolio_snapshots (snapshot_id, portfolio_id, as_of, nav, "
                    "gross_exposure, source) VALUES (:sid, :pid, :at, :nav, :gross, 'pytest')"
                ),
                {"sid": str(uuid4()), "pid": second_id, "at": NOW, "nav": nav, "gross": gross},
            )
    return second_id


def _snapshot_first(engine: Engine, portfolio_id: str, *, nav: str, gross: str) -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO core.portfolio_snapshots (snapshot_id, portfolio_id, as_of, nav, "
                "gross_exposure, source) VALUES (:sid, :pid, :at, :nav, :gross, 'pytest')"
            ),
            {"sid": str(uuid4()), "pid": portfolio_id, "at": NOW, "nav": nav, "gross": gross},
        )


def test_decision_ids_are_per_portfolio(engine: Engine) -> None:
    _seed_market(engine)
    _seed_regime(engine)
    first = _seed_portfolio(engine)
    second = _seed_portfolio(engine)
    client = _client(engine)
    # same strategy/instrument/bar in two portfolios: decision refs collide, so
    # the second portfolio gets a 409 conflict instead of another portfolio's decision
    same_strategy = dict(first)
    same_strategy["portfolio_id"] = second["portfolio_id"]
    same_strategy["account_id"] = second["account_id"]
    first_decision = client.post("/internal/risk/evaluate", json=_intent(first))
    assert first_decision.status_code == 200
    conflict = client.post("/internal/risk/evaluate", json=_intent(same_strategy))
    assert conflict.status_code == 409
    assert conflict.json()["type"].endswith("/decision-ref-conflict")


def test_cross_portfolio_cap_passes_at_boundary(engine: Engine) -> None:
    _seed_market(engine)
    _seed_regime(engine)
    ids = _seed_portfolio(engine)
    # both portfolios: 100_000 NAV each => total NAV 200_000, cap 50% = 100_000.
    # new order notional = 150 * 83.33 = 12_499.5; 87_500.5 + 12_499.5 == cap.
    _snapshot_first(engine, ids["portfolio_id"], nav="100000", gross="87500.0005")
    _add_second_portfolio(engine, ids, snapshot=("100000", "0"))
    client = _client(engine)

    response = client.post("/internal/risk/evaluate", json=_intent(ids))
    assert response.status_code == 200, response.text
    decision = response.json()
    assert decision["verdict"] == "approve"
    assert Decimal(decision["approved_quantity"]) == Decimal("83.33333")
    r021 = [c for c in decision["checks"] if c["code"] == "R021"]
    assert r021 and r021[0]["result"] == "pass"
    assert Decimal(str(r021[0]["inputs"]["projected_exposure_pct"])) == Decimal("50")


def test_cross_portfolio_cap_rejects_investor_wide_exposure(engine: Engine) -> None:
    _seed_market(engine)
    _seed_regime(engine)
    ids = _seed_portfolio(engine)
    # gross 90_000 + 12_499.5 = 102_499.5 > 100_000 cap across the investor's portfolios
    _snapshot_first(engine, ids["portfolio_id"], nav="100000", gross="90000")
    _add_second_portfolio(engine, ids, snapshot=("100000", "0"))
    client = _client(engine)

    response = client.post("/internal/risk/evaluate", json=_intent(ids))
    assert response.status_code == 200, response.text
    decision = response.json()
    assert decision["verdict"] == "reject"
    assert decision["reason_codes"] == ["R021"]
    assert decision["approved_quantity"] is None
    assert decision["checks"][-1]["detail"] == "R021_CROSS_PORTFOLIO_EXPOSURE"


def test_multi_portfolio_missing_snapshot_fails_closed(engine: Engine) -> None:
    _seed_market(engine)
    _seed_regime(engine)
    ids = _seed_portfolio(engine)
    _snapshot_first(engine, ids["portfolio_id"], nav="100000", gross="0")
    _add_second_portfolio(engine, ids, snapshot=None)
    client = _client(engine)

    response = client.post("/internal/risk/evaluate", json=_intent(ids))
    assert response.status_code == 422
    assert response.json()["type"].endswith("/risk-context-unavailable")


def test_connectivity_disconnect_blocks_entries_until_reconnect(engine: Engine) -> None:
    _seed_market(engine)
    _seed_regime(engine)
    first = _seed_portfolio(engine)
    client = _client(engine)

    disconnected = client.post(
        "/internal/risk/connectivity",
        json={"venue": "paper", "connected": False, "detail": {"reason": "feed lost"}},
    )
    assert disconnected.status_code == 200, disconnected.text
    assert disconnected.json()["connected"] is False
    assert disconnected.json()["connectivity_ok"] is False

    rejected = client.post("/internal/risk/evaluate", json=_intent(first)).json()
    assert rejected["verdict"] == "reject"
    assert rejected["reason_codes"] == ["R002"]

    future = client.post(
        "/internal/risk/connectivity",
        json={"venue": "paper", "connected": True, "reported_at": (NOW + timedelta(seconds=30)).isoformat()},
    )
    assert future.status_code == 422
    assert future.headers["content-type"].startswith("application/problem+json")

    reconnected = client.post("/internal/risk/connectivity", json={"venue": "paper", "connected": True})
    assert reconnected.status_code == 200
    assert reconnected.json()["connectivity_ok"] is True

    # fresh portfolio/strategy so the decision ref is new
    second = _seed_portfolio(engine)
    approved = client.post("/internal/risk/evaluate", json=_intent(second))
    assert approved.status_code == 200, approved.text
    assert approved.json()["verdict"] == "approve"

    with engine.connect() as conn:
        audit_count = conn.execute(
            text(
                "SELECT count(*) FROM audit.events WHERE action = 'risk.connectivity.changed' "
                "AND subject_id = 'paper'"
            )
        ).scalar()
    assert int(audit_count or 0) >= 2


def test_daily_loss_breach_triggers_kill_switch_atomically(engine: Engine) -> None:
    _seed_market(engine)
    _seed_regime(engine)
    ids = _seed_portfolio(engine)
    with engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE risk.daily_state SET realized_pnl = -1000 "
                "WHERE portfolio_id = :pid AND trading_day = :day"
            ),
            {"pid": ids["portfolio_id"], "day": NOW.date()},
        )
    client = _client(engine)

    decision = client.post("/internal/risk/evaluate", json=_intent(ids)).json()
    assert decision["verdict"] == "reject"
    assert decision["reason_codes"] == ["R007"]

    with engine.connect() as conn:
        row = conn.execute(
            text(
                "SELECT id, state, reason, triggered_by FROM risk.kill_switch "
                "WHERE scope = 'portfolio' AND scope_ref = :pid AND state = 'triggered'"
            ),
            {"pid": ids["portfolio_id"]},
        ).first()
        outbox = conn.execute(
            text(
                "SELECT count(*) FROM ops.outbox WHERE subject = 'risk.kill_switch.triggered' "
                "AND payload->>'scope_ref' = :pid"
            ),
            {"pid": ids["portfolio_id"]},
        ).scalar()
    assert row is not None
    assert row[2] == "R007_DAILY_LOSS_LIMIT"
    assert row[3] == "system"
    assert int(outbox or 0) >= 1

    # same portfolio with a different decision ref now hits the kill switch (R006)
    blocked = client.post("/internal/risk/evaluate", json=_intent(ids, side="sell", stop_price="153")).json()
    assert blocked["verdict"] == "reject"
    assert blocked["reason_codes"] == ["R006"]


def _seed_fx_rate_bars(
    engine: Engine,
    *,
    rows: list[tuple[str, str, str, str, str, str, datetime]],
) -> None:
    """Seed venue-distinct FX observations for conversion regression tests."""
    ingest_run_id = str(uuid4())
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO market_data.ingest_runs "
                "(ingest_run_id, dataset, source, started_at, finished_at, rows_written, data_version, status) "
                "VALUES (:id, 'bars', 'pytest', :at, :at, :count, 'fx-test-v1', 'success')"
            ),
            {"id": ingest_run_id, "at": NOW, "count": len(rows)},
        )
        for instrument_id, symbol, venue, base_ccy, quote_ccy, close, ts in rows:
            conn.execute(
                text(
                    "INSERT INTO market_data.instruments "
                    "(instrument_id, symbol, asset_class, venue, base_ccy, quote_ccy, "
                    "contract_size, tick_size, lot_step, min_notional, tradable) "
                    "VALUES (:id, :symbol, 'forex', :venue, :base, :quote, "
                    "100000, 0.00001, 0.01, 1000, FALSE) "
                    "ON CONFLICT (instrument_id) DO NOTHING"
                ),
                {
                    "id": instrument_id,
                    "symbol": symbol,
                    "venue": venue,
                    "base": base_ccy,
                    "quote": quote_ccy,
                },
            )
            conn.execute(
                text(
                    "INSERT INTO market_data.bars "
                    "(instrument_id, timeframe, ts, open, high, low, close, volume, source, "
                    "ingest_run_id, received_at) "
                    "VALUES (:id, '1h', :ts, :close, :close, :close, :close, 1, 'pytest', :run, :received) "
                    "ON CONFLICT (instrument_id, timeframe, ts) DO UPDATE SET "
                    "close = EXCLUDED.close, received_at = EXCLUDED.received_at"
                ),
                {
                    "id": instrument_id,
                    "ts": ts,
                    "close": close,
                    "run": ingest_run_id,
                    "received": NOW,
                },
            )


def test_fx_conversion_uses_forexer_instead_of_same_pair_yahoo(engine: Engine) -> None:
    _seed_fx_rate_bars(
        engine,
        rows=[
            (
                "0194a0b1-0000-7000-8000-000000000301",
                "EUR-USD",
                "forexer",
                "EUR",
                "USD",
                "1.10",
                BAR_TS,
            ),
            (
                "0194a0b1-0000-7000-8000-000000000101",
                "EUR-USD",
                "yahoo",
                "EUR",
                "USD",
                "1.20",
                BAR_TS,
            ),
        ],
    )
    with engine.connect() as conn:
        rate = _fx_rate_quote_to_base(conn, "USD", "EUR", NOW)
    assert rate == Decimal("1") / Decimal("1.10")


def test_fx_conversion_rejects_stale_forexer_rate(engine: Engine) -> None:
    _seed_fx_rate_bars(
        engine,
        rows=[
            (
                "0194a0b1-0000-7000-8000-000000000302",
                "GBP-USD",
                "forexer",
                "GBP",
                "USD",
                "1.25",
                NOW - timedelta(hours=3),
            ),
            (
                "0194a0b1-0000-7000-8000-000000000102",
                "GBP-USD",
                "yahoo",
                "GBP",
                "USD",
                "1.30",
                BAR_TS,
            ),
        ],
    )
    with engine.connect() as conn, pytest.raises(ContextUnavailable, match="stale FX conversion rate"):
        _fx_rate_quote_to_base(conn, "USD", "GBP", NOW)


def test_fx_conversion_does_not_fall_back_to_yahoo_only_pair(engine: Engine) -> None:
    _seed_fx_rate_bars(
        engine,
        rows=[
            (
                "0194a0b1-0000-7000-8000-000000000399",
                "NOK-SEK",
                "yahoo",
                "NOK",
                "SEK",
                "0.95",
                BAR_TS,
            )
        ],
    )
    with engine.connect() as conn, pytest.raises(ContextUnavailable, match="no fresh forexer FX rate"):
        _fx_rate_quote_to_base(conn, "SEK", "NOK", NOW)
