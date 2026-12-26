"""Integration tests for public API §2.5 and §2.6 (docs/03, phase 4)."""

from __future__ import annotations

import os
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

import pytest
from aat_api.auth import issue_token
from aat_api.main import create_app
from aat_api.repository import SqlCommandCenterRepository
from aat_api.settings import Settings
from aat_portfolio.domain import RoleBinding
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

TEST_DB_URL = os.environ.get("AAT_TEST_DATABASE_URL")

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not TEST_DB_URL, reason="AAT_TEST_DATABASE_URL is not set"),
]

SECRET = "public-api-integration-secret"
NOW = datetime(2026, 12, 24, 15, 0, 0, tzinfo=UTC)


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


def _settings(secret: str | None = SECRET) -> Settings:
    data: dict[str, Any] = {"AAT_ENV": "dev", "DATABASE_URL": TEST_DB_URL}
    if secret is not None:
        data["API_AUTH_SECRET"] = secret
    return Settings(**data)  # type: ignore[arg-type]


def _client(engine: Engine, *, secret: str | None = SECRET) -> TestClient:
    app = create_app(
        _settings(secret),
        SqlCommandCenterRepository(engine),
        engine=engine,
        now_fn=lambda: NOW,
    )
    return TestClient(app)


def _token(pid: UUID | None, role: str = "trader", sub: str = "alice") -> dict[str, str]:
    token = issue_token(
        SECRET,
        sub=sub,
        bindings=(RoleBinding(role=role, scope_portfolio=pid),),
        expires_at=NOW + timedelta(minutes=15),
    )
    return {"Authorization": f"Bearer {token}"}


def _seed(engine: Engine) -> dict[str, str]:
    investor_id, a, b = str(uuid4()), str(uuid4()), str(uuid4())
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO core.investors (investor_id, kind, display_name, country) "
                "VALUES (:id, 'third_party', 'API Investor', 'DE')"
            ),
            {"id": investor_id},
        )
        for pid, name in ((a, "Portfolio A"), (b, "Portfolio B")):
            conn.execute(
                text(
                    "INSERT INTO core.portfolios (portfolio_id, investor_id, name, mode, status) "
                    "VALUES (:pid, :iid, :name, 'paper', 'active')"
                ),
                {"pid": pid, "iid": investor_id, "name": name},
            )
        conn.execute(
            text(
                "INSERT INTO risk.daily_state (portfolio_id, trading_day, start_equity, realized_pnl, "
                "unrealized_pnl, peak_equity, open_risk, halted) "
                "VALUES (:pid, :day, 100000, -200, 0, 105000, 1000, FALSE) "
                "ON CONFLICT (portfolio_id, trading_day) DO UPDATE SET "
                "start_equity = 100000, realized_pnl = -200, unrealized_pnl = 0, peak_equity = 105000, "
                "open_risk = 1000, halted = FALSE"
            ),
            {"pid": a, "day": NOW.date()},
        )
        for as_of, nav in ((NOW - timedelta(days=1), "99000"), (NOW, "99800")):
            conn.execute(
                text(
                    "INSERT INTO core.portfolio_snapshots (snapshot_id, portfolio_id, as_of, nav, "
                    "gross_exposure, source) VALUES (:sid, :pid, :at, :nav, 1000, 'pytest') "
                    "ON CONFLICT (portfolio_id, as_of) DO NOTHING"
                ),
                {"sid": str(uuid4()), "pid": a, "at": as_of, "nav": nav},
            )
    return {"investor_id": investor_id, "a": a, "b": b}


def test_portfolios_and_investors_are_role_scoped(engine: Engine) -> None:
    ids = _seed(engine)
    a = UUID(ids["a"])
    client = _client(engine)

    assert client.get("/api/v1/portfolios").status_code == 401
    bad = client.get("/api/v1/portfolios", headers={"Authorization": "Bearer nonsense"})
    assert bad.status_code == 401
    assert bad.headers["content-type"].startswith("application/problem+json")

    visible = client.get("/api/v1/portfolios", headers=_token(a))
    assert visible.status_code == 200
    visible_ids = {p["portfolio_id"] for p in visible.json()["items"]}
    assert ids["a"] in visible_ids
    assert ids["b"] not in visible_ids

    forbidden = client.get(f"/api/v1/portfolios/{ids['b']}", headers=_token(a))
    assert forbidden.status_code == 403

    compliance = client.get("/api/v1/portfolios", headers=_token(None, "compliance"))
    assert compliance.status_code == 200
    all_ids = {p["portfolio_id"] for p in compliance.json()["items"]}
    assert {ids["a"], ids["b"]} <= all_ids

    detail = client.get(f"/api/v1/portfolios/{ids['a']}", headers=_token(a))
    assert detail.status_code == 200
    body = detail.json()
    assert Decimal(body["nav"]) == Decimal("99800")
    assert Decimal(body["pnl_daily"]) == Decimal("800")
    assert body["pnl_weekly"] is None  # no anchor snapshot => null, never fabricated

    positions = client.get(f"/api/v1/portfolios/{ids['a']}/positions", headers=_token(a))
    assert positions.status_code == 200
    assert positions.json()["items"] == []

    assert client.get("/api/v1/investors", headers=_token(a)).status_code == 403
    investors = client.get("/api/v1/investors", headers=_token(None, "compliance"))
    assert investors.status_code == 200
    assert any(i["investor_id"] == ids["investor_id"] for i in investors.json()["items"])


def test_legal_activation_requires_compliance_and_is_audited(engine: Engine) -> None:
    ids = _seed(engine)
    a = UUID(ids["a"])
    client = _client(engine)
    payload = {"portfolio_id": ids["a"], "legal_ref": "BaFin-2026-001", "reason": "signed mandate"}

    trader = client.post(
        f"/api/v1/investors/{ids['investor_id']}/legal-activation", json=payload, headers=_token(a)
    )
    assert trader.status_code == 403

    wrong_investor = client.post(
        f"/api/v1/investors/{uuid4()}/legal-activation", json=payload, headers=_token(None, "compliance")
    )
    assert wrong_investor.status_code == 404

    ok = client.post(
        f"/api/v1/investors/{ids['investor_id']}/legal-activation",
        json=payload,
        headers=_token(None, "compliance"),
    )
    assert ok.status_code == 200, ok.text
    assert ok.json()["legal_activation"] is True
    assert ok.json()["legal_activation_ref"] == "BaFin-2026-001"

    with engine.connect() as conn:
        row = conn.execute(
            text(
                "SELECT legal_activation, legal_activation_ref FROM core.portfolios WHERE portfolio_id = :pid"
            ),
            {"pid": ids["a"]},
        ).first()
        audit = conn.execute(
            text(
                "SELECT count(*) FROM audit.events WHERE action = 'legal.activation.changed' "
                "AND subject_id = :pid"
            ),
            {"pid": ids["a"]},
        ).scalar()
    assert row == (True, "BaFin-2026-001")
    assert int(audit or 0) == 1


def test_risk_status_and_policies(engine: Engine) -> None:
    ids = _seed(engine)
    a = UUID(ids["a"])
    client = _client(engine)

    status = client.get(f"/api/v1/risk/status?portfolio_id={ids['a']}", headers=_token(a))
    assert status.status_code == 200, status.text
    body = status.json()
    assert Decimal(body["usage"]["equity"]) == Decimal("99800")
    assert Decimal(body["usage"]["daily_pnl"]) == Decimal("-200")
    assert Decimal(body["usage"]["daily_loss_limit"]) == Decimal("1000")
    assert Decimal(body["usage"]["daily_loss_utilization_pct"]) == Decimal("20")
    assert Decimal(body["usage"]["open_risk"]) == Decimal("1000")
    assert body["halted"] is False
    assert body["kill_switches"] == []
    assert body["policy"]["version"] >= 1

    assert client.get(f"/api/v1/risk/status?portfolio_id={ids['b']}", headers=_token(a)).status_code == 403

    policies = client.get(f"/api/v1/risk/policies?portfolio_id={ids['a']}", headers=_token(a))
    assert policies.status_code == 200
    assert policies.json()["items"]
    versions_before = len(policies.json()["items"])

    params = {"risk_per_trade_pct": "0.10", "max_risk_per_trade_pct": "0.50", "max_leverage": "0"}
    assert (
        client.post(
            "/api/v1/risk/policies",
            json={"portfolio_id": ids["a"], "params": params, "second_approver": "bob", "reason": "tune"},
            headers=_token(a),
        ).status_code
        == 403
    )
    same_approver = client.post(
        "/api/v1/risk/policies",
        json={"portfolio_id": ids["a"], "params": params, "second_approver": "alice", "reason": "tune"},
        headers=_token(None, "risk_admin", sub="alice"),
    )
    assert same_approver.status_code == 422

    created = client.post(
        "/api/v1/risk/policies",
        json={"portfolio_id": ids["a"], "params": params, "second_approver": "bob", "reason": "tune"},
        headers=_token(None, "risk_admin", sub="alice"),
    )
    assert created.status_code == 200, created.text
    assert created.json()["version"] == 1

    after = client.get(f"/api/v1/risk/status?portfolio_id={ids['a']}", headers=_token(a)).json()
    assert after["policy"]["version"] == 1
    assert after["policy"]["params"]["risk_per_trade_pct"] == "0.10"
    policies_after = client.get(f"/api/v1/risk/policies?portfolio_id={ids['a']}", headers=_token(a)).json()
    assert len(policies_after["items"]) == versions_before + 1

    invalid = client.post(
        "/api/v1/risk/policies",
        json={
            "portfolio_id": ids["a"],
            "params": {"risk_per_trade_pct": "not-a-number"},
            "second_approver": "bob",
            "reason": "bad",
        },
        headers=_token(None, "risk_admin", sub="alice"),
    )
    assert invalid.status_code == 422


def test_kill_switch_trigger_and_release_with_four_eyes(engine: Engine) -> None:
    ids = _seed(engine)
    a = UUID(ids["a"])
    client = _client(engine)

    other_scope = client.post(
        "/api/v1/risk/kill-switch",
        json={"scope": "portfolio", "scope_ref": ids["b"], "reason": "not mine"},
        headers=_token(a, "trader", sub="alice"),
    )
    assert other_scope.status_code == 403

    halted = client.post(
        "/api/v1/risk/kill-switch",
        json={"scope": "portfolio", "scope_ref": ids["a"], "reason": "operator halt"},
        headers=_token(a, "trader", sub="alice"),
    )
    assert halted.status_code == 200, halted.text
    ks_id = halted.json()["kill_switch_id"]
    assert halted.json()["state"] == "triggered"

    status = client.get(f"/api/v1/risk/status?portfolio_id={ids['a']}", headers=_token(a)).json()
    assert status["halted"] is True
    assert any(ks["id"] == ks_id for ks in status["kill_switches"])

    # release: trader is forbidden, risk_admin + same second approver rejected
    assert (
        client.post(
            f"/api/v1/risk/kill-switch/{ks_id}/release",
            json={"second_approver": "bob", "reason": "resolved"},
            headers=_token(a, "trader", sub="alice"),
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"/api/v1/risk/kill-switch/{ks_id}/release",
            json={"second_approver": "alice", "reason": "resolved"},
            headers=_token(None, "risk_admin", sub="alice"),
        ).status_code
        == 422
    )
    released = client.post(
        f"/api/v1/risk/kill-switch/{ks_id}/release",
        json={"second_approver": "bob", "reason": "resolved"},
        headers=_token(None, "risk_admin", sub="alice"),
    )
    assert released.status_code == 200, released.text
    assert released.json()["state"] == "released"

    status_after = client.get(f"/api/v1/risk/status?portfolio_id={ids['a']}", headers=_token(a)).json()
    assert status_after["kill_switches"] == []


def test_protected_routes_fail_closed_without_auth_secret(engine: Engine) -> None:
    _seed(engine)
    client = _client(engine, secret=None)
    response = client.get("/api/v1/portfolios", headers=_token(None, "compliance"))
    assert response.status_code == 503
    assert response.json()["type"].endswith("/auth-not-configured")
