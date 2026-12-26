"""Integration tests for public API §2.7 trading endpoints (docs/03, phase 5)."""

from __future__ import annotations

import os
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

import pytest
from aat_api.auth import issue_token
from aat_api.execution_client import ExecutionClient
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

SECRET = "public-api-phase5-secret"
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


class FakeExecutionClient:
    def __init__(self) -> None:
        self.cancelled: list[str] = []
        self.flattened: list[str] = []

    def cancel_order(self, order_id: UUID, *, actor: str) -> dict[str, Any]:
        self.cancelled.append(str(order_id))
        return {"order_id": str(order_id), "state": "CANCELED"}

    def flatten_position(self, position_id: UUID, *, actor: str) -> dict[str, Any]:
        self.flattened.append(str(position_id))
        return {"order_id": str(uuid4()), "state": "FILLED"}


def _client(
    engine: Engine, *, secret: str | None = SECRET, exec_client: ExecutionClient | None = None
) -> TestClient:
    app = create_app(
        _settings(secret),
        SqlCommandCenterRepository(engine),
        engine=engine,
        now_fn=lambda: NOW,
        execution_client=exec_client,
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
    investor_id = str(uuid4())
    portfolio_id = str(uuid4())
    account_id = str(uuid4())
    instrument_id = "0194a0b1-0000-7000-8000-000000000201"
    strategy_id = str(uuid4())
    decision_id = str(uuid4())
    order_id = str(uuid4())
    position_id = str(uuid4())
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO core.investors (investor_id, kind, display_name, country) "
                "VALUES (:id, 'self', 'Phase5 Test', 'DE')"
            ),
            {"id": investor_id},
        )
        conn.execute(
            text(
                "INSERT INTO core.portfolios (portfolio_id, investor_id, name, mode, status) "
                "VALUES (:pid, :iid, 'Phase5 Portfolio', 'paper', 'active')"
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
                "INSERT INTO strategy.strategies (strategy_id, name, family, asset_class, origin) "
                "VALUES (:sid, 'P5 Trend', 'trend_following', 'equity', 'human')"
            ),
            {"sid": strategy_id},
        )
        conn.execute(
            text(
                "INSERT INTO strategy.strategy_versions (strategy_id, version, code_hash, entrypoint, "
                "params_schema, manifest, status, created_by) "
                "VALUES (:sid, 1, 'hash-p5', 'strategy:generate', '{}'::jsonb, '{}'::jsonb, 'paper', 'pytest')"
            ),
            {"sid": strategy_id},
        )
        conn.execute(
            text(
                "INSERT INTO trading.decisions (decision_id, strategy_id, strategy_version, portfolio_id, "
                "instrument_id, side, intent_type, signal_bar_ts, idempotency_key, signal, "
                "risk_decision_id, quantity, entry_ref_price, stop_price, as_of) "
                "VALUES (:did, :sid, 1, :pid, :iid, 'buy', 'entry', :ts, :idem, '{}'::jsonb, "
                ":rdid, 10, 150, 147, :ts)"
            ),
            {
                "did": decision_id,
                "sid": strategy_id,
                "pid": portfolio_id,
                "iid": instrument_id,
                "ts": NOW,
                "idem": f"idem-{decision_id}",
                "rdid": str(uuid4()),
            },
        )
        conn.execute(
            text(
                "INSERT INTO trading.orders (order_id, decision_id, account_id, symbol, side, order_type, "
                "quantity, filled_quantity, time_in_force, reduce_only, state, state_version) "
                "VALUES (:oid, :did, :aid, 'AAPL', 'buy', 'market', 10, 10, 'GTC', FALSE, 'FILLED', 1)"
            ),
            {"oid": order_id, "did": decision_id, "aid": account_id},
        )
        conn.execute(
            text(
                "INSERT INTO trading.order_events (order_id, seq, event_type, payload, occurred_at) "
                "VALUES (:oid, 1, 'FILLED', '{}'::jsonb, :ts)"
            ),
            {"oid": order_id, "ts": NOW},
        )
        conn.execute(
            text(
                "INSERT INTO trading.positions (position_id, portfolio_id, account_id, instrument_id, "
                "strategy_id, strategy_version, side, quantity, avg_entry_price, stop_price, state, "
                "opened_at, realized_pnl) "
                "VALUES (:posid, :pid, :aid, :iid, :sid, 1, 'long', 10, 150, 147, 'CLOSED', :ts, 25)"
            ),
            {
                "posid": position_id,
                "pid": portfolio_id,
                "aid": account_id,
                "iid": instrument_id,
                "sid": strategy_id,
                "ts": NOW,
            },
        )
    return {
        "portfolio_id": portfolio_id,
        "order_id": order_id,
        "position_id": position_id,
    }


def test_orders_list_returns_events(engine: Engine) -> None:
    ids = _seed(engine)
    pid = UUID(ids["portfolio_id"])
    client = _client(engine)
    resp = client.get(f"/api/v1/orders?portfolio_id={ids['portfolio_id']}", headers=_token(pid))
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert len(body["items"]) == 1
    assert body["items"][0]["order_id"] == ids["order_id"]
    assert body["items"][0]["events"][0]["event_type"] == "FILLED"


def test_orders_filter_by_state(engine: Engine) -> None:
    ids = _seed(engine)
    pid = UUID(ids["portfolio_id"])
    client = _client(engine)
    resp = client.get("/api/v1/orders?state=FILLED", headers=_token(pid, "compliance"))
    assert resp.status_code == 200
    assert all(o["state"] == "FILLED" for o in resp.json()["items"])


def test_positions_list_scoped(engine: Engine) -> None:
    ids = _seed(engine)
    pid = UUID(ids["portfolio_id"])
    client = _client(engine)
    # open positions none (seeded closed) => empty for this portfolio filter via positions endpoint (no state filter)
    resp = client.get("/api/v1/positions", headers=_token(pid))
    assert resp.status_code == 200
    assert isinstance(resp.json()["items"], list)


def test_trades_list_returns_closed(engine: Engine) -> None:
    ids = _seed(engine)
    pid = UUID(ids["portfolio_id"])
    client = _client(engine)
    resp = client.get("/api/v1/trades", headers=_token(pid))
    assert resp.status_code == 200, resp.text
    items = resp.json()["items"]
    assert any(t["position_id"] == ids["position_id"] for t in items)
    trade = next(t for t in items if t["position_id"] == ids["position_id"])
    assert Decimal(trade["realized_pnl"]) == Decimal("25")


def test_cancel_and_flatten_proxy_to_execution(engine: Engine) -> None:
    ids = _seed(engine)
    pid = UUID(ids["portfolio_id"])
    fake = FakeExecutionClient()
    client = _client(engine, exec_client=fake)
    headers = _token(pid)
    cancel = client.post(f"/api/v1/orders/{ids['order_id']}/cancel", headers=headers)
    assert cancel.status_code == 202, cancel.text
    assert fake.cancelled == [ids["order_id"]]

    flat = client.post(f"/api/v1/positions/{ids['position_id']}/flatten", headers=headers)
    assert flat.status_code == 202, flat.text
    assert fake.flattened == [ids["position_id"]]

    # unconfigured execution client -> 503
    client2 = _client(engine)
    r = client2.post(f"/api/v1/orders/{ids['order_id']}/cancel", headers=headers)
    assert r.status_code == 503


def test_cancel_requires_trader_role(engine: Engine) -> None:
    ids = _seed(engine)
    pid = UUID(ids["portfolio_id"])
    fake = FakeExecutionClient()
    client = _client(engine, exec_client=fake)
    viewer_token = _token(pid, role="viewer")
    r = client.post(f"/api/v1/orders/{ids['order_id']}/cancel", headers=viewer_token)
    assert r.status_code == 403
