"""Integration tests for the Execution internal service on real PostgreSQL (docs/03 §4, docs/05)."""

from __future__ import annotations

import os
import tempfile
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import uuid4

import pytest
from aat_core.contracts.risk import OrderSpec, RiskDecision, TradeIntent, trade_intent_hash
from aat_core.contracts.signing import sign_decision
from aat_exec.adapter import (
    OrderRequest,
    VenueAck,
    VenueFill,
    VenueOrderView,
    VenuePositionView,
    VenueTimeout,
)
from aat_exec.engine import client_order_key
from aat_exec.paper import PaperBrokerAdapter
from aat_exec_service.service import create_app
from aat_exec_service.settings import Settings
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

TEST_DB_URL = os.environ.get("AAT_TEST_DATABASE_URL")
os.environ.setdefault("KILL_SWITCH_FILE", os.path.join(tempfile.gettempdir(), "aat_kill_switch_unused.json"))

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not TEST_DB_URL, reason="AAT_TEST_DATABASE_URL is not set"),
]

AAPL_ID = "0194a0b1-0000-7000-8000-000000000201"
NOW = datetime(2026, 12, 24, 15, 0, 5, tzinfo=UTC)
BAR_TS = datetime(2026, 12, 24, 15, 0, 0, tzinfo=UTC)
KEY = b"execution-service-integration-key"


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


class ScriptedAdapter:
    """Deterministic broker adapter driven by a list of submit behaviors."""

    venue = "paper"

    def __init__(self, behaviors: list[str] | None = None) -> None:
        self.behaviors = list(behaviors or [])
        self.requests: list[OrderRequest] = []
        self.venue_open: tuple[VenueOrderView, ...] = ()
        self.venue_positions: tuple[VenuePositionView, ...] = ()
        self.venue_positions_by_account: dict[str, tuple[VenuePositionView, ...]] = {}
        self.venue_history: dict[str, VenueOrderView] = {}
        self.execution_history: dict[str, tuple[VenueFill, ...]] = {}

    def submit(self, request: OrderRequest, *, now: datetime) -> VenueAck:
        del now
        self.requests.append(request)
        behavior = self.behaviors.pop(0) if self.behaviors else "fill"
        # Venue order IDs must remain unique across adapter restarts. An in-memory
        # counter resets when recovery creates a fresh adapter and can collide
        # with IDs already persisted for the same account.
        venue_id = f"script-{request.client_order_id}"
        if behavior == "timeout":
            raise VenueTimeout("no ack")
        if behavior == "reject":
            return VenueAck(venue_order_id=venue_id, state="REJECTED", reject_code="VENUE_REJECTED")
        if behavior == "ack":
            self.venue_history[request.client_order_id] = VenueOrderView(
                client_order_id=request.client_order_id,
                venue_order_id=venue_id,
                state="ACKNOWLEDGED",
                quantity=request.quantity,
                filled_quantity=Decimal("0"),
                symbol=request.symbol,
                order_type=request.order_type,
                reduce_only=request.reduce_only,
            )
            return VenueAck(venue_order_id=venue_id, state="ACKNOWLEDGED")
        price = request.reference_price if request.reference_price is not None else Decimal("100")
        fill = VenueFill(venue_fill_id=f"{venue_id}-fill", quantity=request.quantity, price=price)
        self.venue_history[request.client_order_id] = VenueOrderView(
            client_order_id=request.client_order_id,
            venue_order_id=venue_id,
            state="FILLED",
            quantity=request.quantity,
            filled_quantity=request.quantity,
            symbol=request.symbol,
            order_type=request.order_type,
            reduce_only=request.reduce_only,
            avg_filled_price=price,
        )
        self.execution_history[request.client_order_id] = (fill,)
        return VenueAck(venue_order_id=venue_id, state="FILLED", fill=fill)

    def cancel(self, client_order_id: str, *, now: datetime, venue_order_id: str | None = None) -> bool:
        del client_order_id, now, venue_order_id
        return False

    def open_orders(self, account_ref: str) -> tuple[VenueOrderView, ...]:
        del account_ref
        current = {item.client_order_id: item for item in self.venue_open}
        current.update(
            {
                key: item
                for key, item in self.venue_history.items()
                if item.state in {"ACKNOWLEDGED", "PARTIALLY_FILLED"}
            }
        )
        return tuple(current.values())

    def get_order(self, client_order_id: str, *, now: datetime | None = None) -> VenueOrderView | None:
        del now
        return self.venue_history.get(client_order_id)

    def executions(self, client_order_id: str) -> tuple[VenueFill, ...]:
        return self.execution_history.get(client_order_id, ())

    def positions(self, account_ref: str) -> tuple[VenuePositionView, ...]:
        if self.venue_positions_by_account:
            return self.venue_positions_by_account.get(account_ref, ())
        return self.venue_positions

    def connected(self) -> bool:
        return True


def _settings(token: str | None = None) -> Settings:
    data: dict[str, Any] = {
        "AAT_ENV": "dev",
        "DATABASE_URL": TEST_DB_URL,
        "RISK_SIGNING_KEY": KEY.decode(),
    }
    if token is not None:
        data["INTERNAL_SERVICE_TOKEN"] = token
    return Settings(**data)  # type: ignore[arg-type]


def test_non_dev_environment_refuses_implicit_paper_adapter() -> None:
    settings = Settings(
        AAT_ENV="paper",
        DATABASE_URL=TEST_DB_URL,
        RISK_SIGNING_KEY=KEY.decode(),
        INTERNAL_SERVICE_TOKEN="integration-service-token",
        RISK_KERNEL_URL="http://risk-kernel.internal",
        RISK_KERNEL_SERVICE_TOKEN="risk-kernel-service-token",
    )

    with pytest.raises(RuntimeError, match="explicit broker adapter is required"):
        create_app(settings)


def _client(engine: Engine, adapter: Any, *, now: datetime = NOW) -> TestClient:
    app = create_app(
        _settings(),
        engine=engine,
        adapter=adapter,
        signing_key=KEY,
        now_fn=lambda: now,
        risk_decision_provider=lambda intent, order, decided_at: _decision_for(
            intent,
            quantity=str(intent.requested_quantity),
            decided_at=decided_at,
            order=order,
        ),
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
                "close = EXCLUDED.close, received_at = EXCLUDED.received_at"
            ),
            {"iid": AAPL_ID, "ts": BAR_TS, "rid": ingest_run_id, "received": BAR_TS},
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
                "VALUES (:id, 'self', 'Exec Test', 'DE')"
            ),
            {"id": investor_id},
        )
        conn.execute(
            text(
                "INSERT INTO core.portfolios (portfolio_id, investor_id, name, mode, status) "
                "VALUES (:pid, :iid, 'Exec Test', 'paper', 'active')"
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
                "VALUES ('paper', TRUE, :at, '{}'::jsonb) "
                "ON CONFLICT (venue) DO UPDATE SET connected = TRUE, reported_at = EXCLUDED.reported_at"
            ),
            {"at": NOW},
        )
        conn.execute(
            text(
                "INSERT INTO strategy.strategies (strategy_id, name, family, asset_class, origin) "
                "VALUES (:sid, 'Exec Trend', 'trend_following', 'equity', 'human')"
            ),
            {"sid": strategy_id},
        )
        conn.execute(
            text(
                "INSERT INTO strategy.strategy_versions (strategy_id, version, code_hash, entrypoint, "
                "params_schema, manifest, status, created_by) "
                "VALUES (:sid, 1, 'hash-exec', 'strategy:generate', '{}'::jsonb, '{}'::jsonb, "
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
                "ON CONFLICT (portfolio_id, trading_day) DO UPDATE SET halted = FALSE"
            ),
            {"pid": portfolio_id, "day": NOW.date()},
        )
    return {
        "investor_id": investor_id,
        "portfolio_id": portfolio_id,
        "account_id": account_id,
        "strategy_id": strategy_id,
    }


def _intent(ids: dict[str, str], **overrides: Any) -> TradeIntent:
    data: dict[str, Any] = {
        "portfolio_id": ids["portfolio_id"],
        "account_id": ids["account_id"],
        "mode": "paper",
        "strategy_id": ids["strategy_id"],
        "strategy_version": 1,
        "instrument_id": AAPL_ID,
        "side": "buy",
        "intent_type": "entry",
        "signal_bar_ts": BAR_TS,
        "entry_ref_price": "150",
        "stop_price": "147",
        "as_of": NOW,
    }
    data.update(overrides)
    return TradeIntent.model_validate(data)


def _decision_for(
    intent: TradeIntent,
    *,
    verdict: str = "approve",
    quantity: str | None = "83.33",
    decided_at: datetime = NOW,
    order: OrderSpec | None = None,
) -> RiskDecision:
    if order is None:
        order = OrderSpec()
    decision = RiskDecision(
        risk_decision_id=uuid4(),
        decision_ref=intent.idempotency_key,
        intent_hash=trade_intent_hash(intent, order),
        portfolio_id=intent.portfolio_id,
        account_id=intent.account_id,
        mode=intent.mode,
        policy_id=uuid4(),
        verdict=verdict,  # type: ignore[arg-type]
        reason_codes=["R007_DAILY_LOSS_LIMIT"] if verdict == "reject" else [],
        approved_quantity=Decimal(quantity) if verdict != "reject" and quantity else None,
        checks=[],
        decided_at=decided_at,
        signature="placeholder",
    )
    return sign_decision(decision, KEY)


def _body(intent: TradeIntent, decision: RiskDecision, **order: Any) -> dict[str, Any]:
    order_spec: dict[str, Any] = {"order_type": "market", "time_in_force": "GTC", "reduce_only": False}
    order_spec.update(order)
    return {
        "schema_version": "1.0",
        "risk_decision": decision.model_dump(mode="json"),
        "intent": intent.model_dump(mode="json"),
        "order": order_spec,
    }


def _flatten_payload(
    engine: Engine,
    ids: dict[str, str],
    position_id: str,
    *,
    attempt: int = 0,
    emergency_exit: bool = False,
) -> tuple[dict[str, Any], str]:
    with engine.connect() as conn:
        row = (
            conn.execute(
                text(
                    "SELECT instrument_id, strategy_id, strategy_version, side, quantity "
                    "FROM trading.positions WHERE position_id = :pid"
                ),
                {"pid": position_id},
            )
            .mappings()
            .one()
        )
    quantity = Decimal(str(row["quantity"]))
    intent = TradeIntent.model_validate(
        {
            "portfolio_id": ids["portfolio_id"],
            "account_id": ids["account_id"],
            "mode": "paper",
            "strategy_id": str(row["strategy_id"]),
            "strategy_version": int(row["strategy_version"]),
            "instrument_id": str(row["instrument_id"]),
            "side": "sell" if str(row["side"]) == "long" else "buy",
            "intent_type": "flatten",
            "signal_bar_ts": BAR_TS,
            "entry_ref_price": "150",
            "requested_quantity": str(quantity),
            "position_id": position_id,
            "flatten_attempt": attempt,
            "emergency_exit": emergency_exit,
            "signal": {"reason": "TEST_FLATTEN"},
            "as_of": NOW,
        }
    )
    order = OrderSpec(reduce_only=True)
    decision = _decision_for(intent, quantity=str(quantity), order=order)
    return _body(intent, decision, reduce_only=True), decision.decision_ref


def _order_rows(engine: Engine, ids: dict[str, str]) -> list[dict[str, Any]]:
    with engine.connect() as conn:
        rows = (
            conn.execute(
                text(
                    "SELECT o.order_id, o.state, o.order_type, o.side, o.quantity, o.filled_quantity, "
                    "o.reduce_only, o.stop_price, o.venue_order_id, d.intent_type "
                    "FROM trading.orders o JOIN trading.decisions d ON d.decision_id = o.decision_id "
                    "JOIN core.accounts a ON a.account_id = o.account_id "
                    "WHERE a.portfolio_id = :pid ORDER BY o.order_id"
                ),
                {"pid": ids["portfolio_id"]},
            )
            .mappings()
            .all()
        )
    return [dict(r) for r in rows]


def _positions(engine: Engine, ids: dict[str, str]) -> list[dict[str, Any]]:
    with engine.connect() as conn:
        rows = (
            conn.execute(
                text(
                    "SELECT position_id, state, quantity, avg_entry_price, stop_price, "
                    "take_profit_price, realized_pnl, side FROM trading.positions "
                    "WHERE portfolio_id = :pid ORDER BY opened_at"
                ),
                {"pid": ids["portfolio_id"]},
            )
            .mappings()
            .all()
        )
    return [dict(r) for r in rows]


def test_order_happy_path_places_protective_stop(engine: Engine) -> None:
    _seed_market(engine)
    ids = _seed_portfolio(engine)
    adapter = PaperBrokerAdapter()
    client = _client(engine, adapter)
    intent = _intent(ids)
    decision = _decision_for(intent)
    response = client.post(
        "/internal/execution/orders",
        json=_body(intent, decision),
        headers={"Idempotency-Key": decision.decision_ref},
    )
    assert response.status_code == 202, response.text
    body = response.json()
    assert body["state"] == "FILLED"
    assert body["idempotent_replay"] is False

    orders = _order_rows(engine, ids)
    assert len(orders) == 2
    entry = next(o for o in orders if not o["reduce_only"])
    protective = next(o for o in orders if o["reduce_only"])
    assert entry["state"] == "FILLED"
    assert Decimal(str(entry["filled_quantity"])) == Decimal("83.33")
    assert protective["order_type"] == "stop"
    assert protective["side"] == "sell"
    assert protective["state"] == "ACKNOWLEDGED"
    assert Decimal(str(protective["stop_price"])) == Decimal("147")

    positions = _positions(engine, ids)
    assert len(positions) == 1
    assert positions[0]["state"] == "OPEN_PROTECTED"
    assert Decimal(str(positions[0]["quantity"])) == Decimal("83.33")
    assert Decimal(str(positions[0]["stop_price"])) == Decimal("147")

    venue_open = adapter.open_orders(ids["account_id"])
    assert len(venue_open) == 1
    assert venue_open[0].client_order_id == f"{decision.decision_ref}:sl"
    assert venue_open[0].reduce_only is True

    with engine.connect() as conn:
        events = conn.execute(
            text("SELECT event_type FROM trading.order_events WHERE order_id = :id ORDER BY seq"),
            {"id": str(entry["order_id"])},
        ).all()
        audit_actions = {
            str(r[0])
            for r in conn.execute(
                text("SELECT DISTINCT action FROM audit.events WHERE subject_type IN ('order','position')")
            ).all()
        }
        outbox = {str(r[0]) for r in conn.execute(text("SELECT DISTINCT subject FROM ops.outbox")).all()}
    assert [str(e[0]) for e in events] == ["CREATED", "SENT", "ACKED", "FILLED"]
    assert {
        "order.created",
        "order.sent",
        "order.acked",
        "order.fill.recorded",
        "position.opened",
        "order.protective.created",
        "position.protected",
    } <= audit_actions
    assert {"trading.order.state_changed", "trading.fill.recorded", "trading.position.changed"} <= outbox


def test_idempotent_replay_returns_same_order_without_second_venue_order(engine: Engine) -> None:
    _seed_market(engine)
    ids = _seed_portfolio(engine)
    adapter = PaperBrokerAdapter()
    client = _client(engine, adapter)
    intent = _intent(ids)
    decision = _decision_for(intent)
    body = _body(intent, decision)
    headers = {"Idempotency-Key": decision.decision_ref}
    first = client.post("/internal/execution/orders", json=body, headers=headers)
    assert first.status_code == 202
    second = client.post("/internal/execution/orders", json=body, headers=headers)
    assert second.status_code == 202
    assert second.json()["order_id"] == first.json()["order_id"]
    assert second.json()["idempotent_replay"] is True
    assert len(_order_rows(engine, ids)) == 2


def test_unknown_submit_never_resends_and_locks_account_until_reconciled(engine: Engine) -> None:
    _seed_market(engine)
    ids = _seed_portfolio(engine)
    adapter = ScriptedAdapter(behaviors=["timeout"])
    client = _client(engine, adapter)
    intent = _intent(ids)
    decision = _decision_for(intent)
    response = client.post(
        "/internal/execution/orders",
        json=_body(intent, decision),
        headers={"Idempotency-Key": decision.decision_ref},
    )
    assert response.status_code == 202, response.text
    assert response.json()["state"] == "UNKNOWN_SUBMIT"
    assert len(adapter.requests) == 1
    order_id = response.json()["order_id"]

    # A new entry on the same account is blocked while the order is unknown.
    next_bar = BAR_TS + timedelta(hours=1)
    intent2 = _intent(ids, signal_bar_ts=next_bar)
    decision2 = _decision_for(intent2)
    blocked = client.post(
        "/internal/execution/orders",
        json=_body(intent2, decision2),
        headers={"Idempotency-Key": decision2.decision_ref},
    )
    assert blocked.status_code == 409
    assert (
        "account-locked" in blocked.headers["content-type"]
        or "problem+json" in blocked.headers["content-type"]
    )
    assert len(adapter.requests) == 1  # never resent

    # Reconciliation finds the order at the venue -> ACKNOWLEDGED and unlocks.
    adapter.venue_open = (
        VenueOrderView(
            client_order_id=order_id,
            venue_order_id="venue-found-1",
            state="ACKNOWLEDGED",
            quantity=Decimal("83.33"),
            filled_quantity=Decimal("0"),
            symbol="AAPL",
        ),
    )
    reconcile = client.post("/internal/execution/reconcile")
    assert reconcile.status_code == 200, reconcile.text
    assert reconcile.json()["unknown_resolved"] >= 1
    rows = _order_rows(engine, ids)
    assert rows[0]["state"] == "ACKNOWLEDGED"
    assert rows[0]["venue_order_id"] == "venue-found-1"

    # Without venue evidence the order stays UNKNOWN_SUBMIT and is not resolved.
    adapter.venue_open = ()
    adapter.behaviors = ["timeout"]
    intent3 = _intent(ids, signal_bar_ts=next_bar + timedelta(hours=1))
    decision3 = _decision_for(intent3)
    unknown_again = client.post(
        "/internal/execution/orders",
        json=_body(intent3, decision3),
        headers={"Idempotency-Key": decision3.decision_ref},
    )
    assert unknown_again.status_code == 202, unknown_again.text
    assert unknown_again.json()["state"] == "UNKNOWN_SUBMIT"
    reconcile2 = client.post("/internal/execution/reconcile")
    assert reconcile2.status_code == 200
    assert reconcile2.json()["unknown_resolved"] == 0
    latest = _order_rows(engine, ids)
    states = [r["state"] for r in latest if str(r["order_id"]) == unknown_again.json()["order_id"]]
    assert states == ["UNKNOWN_SUBMIT"]


def test_protective_stop_failure_flattens_position(engine: Engine) -> None:
    _seed_market(engine)
    ids = _seed_portfolio(engine)
    adapter = ScriptedAdapter(behaviors=["fill", "reject", "fill"])
    client = _client(engine, adapter)
    intent = _intent(ids)
    decision = _decision_for(intent)
    response = client.post(
        "/internal/execution/orders",
        json=_body(intent, decision),
        headers={"Idempotency-Key": decision.decision_ref},
    )
    assert response.status_code == 202, response.text
    assert response.json()["state"] == "FILLED"
    assert len(adapter.requests) == 3
    # Entry, protective stop (rejected), immediate reduce_only flatten.
    assert adapter.requests[1].order_type == "stop"
    assert adapter.requests[1].reduce_only is True
    assert adapter.requests[2].reduce_only is True
    assert adapter.requests[2].order_type == "market"

    orders = _order_rows(engine, ids)
    assert len(orders) == 3
    protective = next(o for o in orders if o["order_type"] == "stop")
    flatten_order = next(o for o in orders if o["order_type"] == "market" and o["reduce_only"])
    assert protective["state"] == "REJECTED"
    assert flatten_order["state"] == "FILLED"

    positions = _positions(engine, ids)
    assert len(positions) == 1
    assert positions[0]["state"] == "CLOSED"
    assert Decimal(str(positions[0]["quantity"])) == 0

    with engine.connect() as conn:
        actions = {str(r[0]) for r in conn.execute(text("SELECT DISTINCT action FROM audit.events")).all()}
    assert "position.protection_failed" in actions


def test_flatten_endpoint_closes_position_and_is_idempotent(engine: Engine) -> None:
    _seed_market(engine)
    ids = _seed_portfolio(engine)
    adapter = PaperBrokerAdapter()
    client = _client(engine, adapter)
    intent = _intent(ids)
    decision = _decision_for(intent)
    placed = client.post(
        "/internal/execution/orders",
        json=_body(intent, decision),
        headers={"Idempotency-Key": decision.decision_ref},
    )
    assert placed.status_code == 202
    positions = _positions(engine, ids)
    position_id = str(positions[0]["position_id"])

    unsigned = client.post(f"/internal/execution/positions/{position_id}/flatten")
    assert unsigned.status_code == 422

    flatten_body, flatten_key = _flatten_payload(engine, ids, position_id)
    flat = client.post(
        f"/internal/execution/positions/{position_id}/flatten",
        json=flatten_body,
        headers={"Idempotency-Key": flatten_key},
    )
    assert flat.status_code == 202, flat.text
    assert flat.json()["state"] == "FILLED"
    positions = _positions(engine, ids)
    assert positions[0]["state"] == "CLOSED"
    assert Decimal(str(positions[0]["quantity"])) == 0
    assert Decimal(str(positions[0]["realized_pnl"])) == Decimal("0")

    # Protective stop is canceled once the position closes.
    orders = _order_rows(engine, ids)
    protective = next(o for o in orders if o["order_type"] == "stop")
    assert protective["state"] == "CANCELED"
    assert adapter.open_orders(ids["account_id"]) == ()

    # Flattening a closed position is rejected.
    again = client.post(
        f"/internal/execution/positions/{position_id}/flatten",
        json=flatten_body,
        headers={"Idempotency-Key": flatten_key},
    )
    assert again.status_code == 202
    assert again.json()["idempotent_replay"] is True

    missing_id = uuid4()
    missing_body, missing_key = flatten_body, flatten_key
    missing = client.post(
        f"/internal/execution/positions/{missing_id}/flatten",
        json=missing_body,
        headers={"Idempotency-Key": missing_key},
    )
    assert missing.status_code == 422


def test_flatten_can_retry_after_definitive_venue_rejection(engine: Engine) -> None:
    _seed_market(engine)
    ids = _seed_portfolio(engine)

    class RetryableAdapter(ScriptedAdapter):
        def cancel(self, client_order_id: str, *, now: datetime, venue_order_id: str | None = None) -> bool:
            del client_order_id, now, venue_order_id
            return True

    # Entry fill, protective stop acknowledgement, first flatten rejection,
    # second flatten fill. Only a definitive terminal rejection permits retry.
    adapter = RetryableAdapter(behaviors=["fill", "ack", "reject", "fill"])
    client = _client(engine, adapter)
    intent = _intent(ids)
    decision = _decision_for(intent)
    placed = client.post(
        "/internal/execution/orders",
        json=_body(intent, decision),
        headers={"Idempotency-Key": decision.decision_ref},
    )
    assert placed.status_code == 202
    position_id = str(_positions(engine, ids)[0]["position_id"])

    first_body, first_key = _flatten_payload(engine, ids, position_id, attempt=0)
    first = client.post(
        f"/internal/execution/positions/{position_id}/flatten",
        json=first_body,
        headers={"Idempotency-Key": first_key},
    )
    assert first.status_code == 202, first.text
    assert first.json()["state"] == "REJECTED"

    second_body, second_key = _flatten_payload(engine, ids, position_id, attempt=1)
    second = client.post(
        f"/internal/execution/positions/{position_id}/flatten",
        json=second_body,
        headers={"Idempotency-Key": second_key},
    )
    assert second.status_code == 202, second.text
    assert second.json()["state"] == "FILLED"
    assert first.json()["order_id"] != second.json()["order_id"]
    assert len(adapter.requests) == 4

    with engine.connect() as conn:
        attempts = (
            conn.execute(
                text(
                    "SELECT o.order_id, o.state, d.idempotency_key, d.signal "
                    "FROM trading.orders o JOIN trading.decisions d ON d.decision_id = o.decision_id "
                    "WHERE d.intent_type = 'flatten' AND d.signal ->> 'position_id' = :pid "
                    "ORDER BY (d.signal ->> 'flatten_attempt')::integer"
                ),
                {"pid": position_id},
            )
            .mappings()
            .all()
        )
    assert len(attempts) == 2
    assert attempts[0]["idempotency_key"] != attempts[1]["idempotency_key"]
    assert attempts[0]["signal"]["flatten_attempt"] == 0
    assert attempts[1]["signal"]["flatten_attempt"] == 1
    assert _positions(engine, ids)[0]["state"] == "CLOSED"


def test_flatten_does_not_duplicate_an_unresolved_or_acknowledged_order(engine: Engine) -> None:
    _seed_market(engine)
    ids = _seed_portfolio(engine)
    adapter = ScriptedAdapter(behaviors=["fill", "ack", "ack"])
    client = _client(engine, adapter)
    intent = _intent(ids)
    decision = _decision_for(intent)
    placed = client.post(
        "/internal/execution/orders",
        json=_body(intent, decision),
        headers={"Idempotency-Key": decision.decision_ref},
    )
    assert placed.status_code == 202
    position_id = str(_positions(engine, ids)[0]["position_id"])

    flatten_body, flatten_key = _flatten_payload(engine, ids, position_id)
    headers = {"Idempotency-Key": flatten_key}
    first = client.post(
        f"/internal/execution/positions/{position_id}/flatten", json=flatten_body, headers=headers
    )
    second = client.post(
        f"/internal/execution/positions/{position_id}/flatten", json=flatten_body, headers=headers
    )
    assert first.status_code == second.status_code == 202
    assert first.json()["order_id"] == second.json()["order_id"]
    assert first.json()["idempotent_replay"] is False
    assert second.json()["idempotent_replay"] is True
    assert len(adapter.requests) == 3


def test_flatten_does_not_resubmit_unknown_submit(engine: Engine) -> None:
    _seed_market(engine)
    ids = _seed_portfolio(engine)
    adapter = ScriptedAdapter(behaviors=["fill", "ack", "timeout"])
    client = _client(engine, adapter)
    intent = _intent(ids)
    decision = _decision_for(intent)
    placed = client.post(
        "/internal/execution/orders",
        json=_body(intent, decision),
        headers={"Idempotency-Key": decision.decision_ref},
    )
    assert placed.status_code == 202
    position_id = str(_positions(engine, ids)[0]["position_id"])

    flatten_body, flatten_key = _flatten_payload(engine, ids, position_id)
    headers = {"Idempotency-Key": flatten_key}
    first = client.post(
        f"/internal/execution/positions/{position_id}/flatten", json=flatten_body, headers=headers
    )
    second = client.post(
        f"/internal/execution/positions/{position_id}/flatten", json=flatten_body, headers=headers
    )
    assert first.status_code == second.status_code == 202
    assert first.json()["state"] == "UNKNOWN_SUBMIT"
    assert second.json()["state"] == "UNKNOWN_SUBMIT"
    assert first.json()["order_id"] == second.json()["order_id"]
    assert second.json()["idempotent_replay"] is True
    assert len(adapter.requests) == 3


def test_reconciliation_reports_position_mismatch_and_health(engine: Engine) -> None:
    _seed_market(engine)
    ids = _seed_portfolio(engine)
    paper = PaperBrokerAdapter()
    client = _client(engine, paper)
    intent = _intent(ids)
    decision = _decision_for(intent)
    placed = client.post(
        "/internal/execution/orders",
        json=_body(intent, decision),
        headers={"Idempotency-Key": decision.decision_ref},
    )
    assert placed.status_code == 202

    # A different adapter instance sees no positions at the venue -> mismatch issue.
    other = ScriptedAdapter()
    client2 = _client(engine, other)
    reconcile = client2.post("/internal/execution/reconcile")
    assert reconcile.status_code == 200
    assert reconcile.json()["issues"] >= 1
    with engine.connect() as conn:
        issues = conn.execute(
            text(
                "SELECT issue_type, severity FROM ops.reconciliation_issues "
                "WHERE account_id = :aid AND resolved_at IS NULL"
            ),
            {"aid": ids["account_id"]},
        ).all()
    assert any(str(r[0]) == "POSITION_MISSING_AT_VENUE" and str(r[1]) == "P1" for r in issues)

    health = client2.get("/internal/execution/health")
    assert health.status_code == 200
    snapshot = health.json()
    assert snapshot["venue"] == "paper"
    assert snapshot["open_positions"] >= 1
    assert snapshot["unresolved_issues"] >= 1


def test_recover_on_startup_flattens_unprotected_position(engine: Engine) -> None:
    _seed_market(engine)
    ids = _seed_portfolio(engine)
    paper = PaperBrokerAdapter()
    client = _client(engine, paper)
    intent = _intent(ids)
    decision = _decision_for(intent)
    placed = client.post(
        "/internal/execution/orders",
        json=_body(intent, decision),
        headers={"Idempotency-Key": decision.decision_ref},
    )
    assert placed.status_code == 202
    position_id = str(_positions(engine, ids)[0]["position_id"])

    # Fresh adapter = venue lost its resting stop; recovery must flatten.
    lost_venue = ScriptedAdapter(behaviors=["fill"])
    local_position = _positions(engine, ids)[0]
    with engine.connect() as conn:
        account_ref = conn.execute(
            text("SELECT venue_account_ref FROM core.accounts WHERE account_id = :aid"),
            {"aid": ids["account_id"]},
        ).scalar_one()
    lost_venue.venue_positions_by_account[account_ref] = (
        VenuePositionView(
            symbol="AAPL",
            side=str(local_position["side"]),
            quantity=Decimal(str(local_position["quantity"])),
            avg_entry_price=Decimal("150"),
        ),
    )
    client2 = _client(engine, lost_venue)
    recover = client2.post("/internal/execution/recover")
    assert recover.status_code == 200, recover.text
    assert recover.json()["extra"]["unprotected_positions"] >= 1
    assert recover.json()["extra"]["flatten_attempts"] >= 1
    assert recover.json()["extra"]["flatten_failures"] == []
    with engine.connect() as conn:
        decision_records = (
            conn.execute(
                text(
                    "SELECT d.intent_type, d.position_id, d.signal ->> 'position_id' AS signal_position_id, "
                    "o.state, o.reduce_only, o.quantity, o.filled_quantity "
                    "FROM trading.decisions d JOIN trading.orders o ON o.decision_id = d.decision_id "
                    "WHERE d.portfolio_id = :pid "
                    "ORDER BY d.created_at DESC, d.decision_id DESC"
                ),
                {"pid": ids["portfolio_id"]},
            )
            .mappings()
            .all()
        )
    flatten_record = next(row for row in decision_records if row["intent_type"] == "flatten")
    assert str(flatten_record["position_id"]) == position_id
    assert recover.json()["extra"]["flattened_positions"] >= 1
    assert flatten_record["signal_position_id"] == position_id
    assert flatten_record["state"] == "FILLED"
    assert flatten_record["reduce_only"] is True
    assert Decimal(str(flatten_record["filled_quantity"])) == Decimal(str(flatten_record["quantity"]))
    positions = _positions(engine, ids)
    assert positions[0]["state"] == "CLOSED"
    with engine.connect() as conn:
        issue = conn.execute(
            text(
                "SELECT issue_type FROM ops.reconciliation_issues WHERE account_id = :aid "
                "AND issue_type = 'POSITION_UNPROTECTED' AND subject_id = :s"
            ),
            {"aid": ids["account_id"], "s": position_id},
        ).first()
    assert issue is not None


def test_request_validation_errors(engine: Engine) -> None:
    _seed_market(engine)
    ids = _seed_portfolio(engine)
    adapter = ScriptedAdapter()
    client = _client(engine, adapter)
    intent = _intent(ids)
    decision = _decision_for(intent)

    missing_key = client.post("/internal/execution/orders", json=_body(intent, decision))
    assert missing_key.status_code == 422
    assert missing_key.headers["content-type"].startswith("application/problem+json")
    assert "idempotency-key-required" in missing_key.json()["type"]

    mismatched = client.post(
        "/internal/execution/orders",
        json=_body(intent, decision),
        headers={"Idempotency-Key": "wrong-key"},
    )
    assert mismatched.status_code == 422
    assert "idempotency-key-mismatch" in mismatched.json()["type"]

    tampered = decision.model_dump(mode="json")
    tampered["signature"] = "hmac-sha256:" + "0" * 64
    bad_sig = client.post(
        "/internal/execution/orders",
        json={
            "schema_version": "1.0",
            "risk_decision": tampered,
            "intent": intent.model_dump(mode="json"),
            "order": {"order_type": "market", "time_in_force": "GTC", "reduce_only": False},
        },
        headers={"Idempotency-Key": decision.decision_ref},
    )
    assert bad_sig.status_code == 422
    assert "decision-invalid" in bad_sig.json()["type"]
    assert bad_sig.json()["detail"] == "SIGNATURE_INVALID"

    stale_intent = _intent(ids, signal_bar_ts=BAR_TS + timedelta(hours=2))
    stale = _decision_for(stale_intent, decided_at=NOW - timedelta(seconds=40))
    expired = client.post(
        "/internal/execution/orders",
        json=_body(stale_intent, stale),
        headers={"Idempotency-Key": stale.decision_ref},
    )
    assert expired.status_code == 422
    assert expired.json()["detail"] == "DECISION_EXPIRED"

    rejected_intent = _intent(ids, signal_bar_ts=BAR_TS + timedelta(hours=3))
    rejected = _decision_for(rejected_intent, verdict="reject", quantity=None)
    rejected_resp = client.post(
        "/internal/execution/orders",
        json=_body(rejected_intent, rejected),
        headers={"Idempotency-Key": rejected.decision_ref},
    )
    assert rejected_resp.status_code == 422
    assert "risk-rejected" in rejected_resp.json()["type"]

    exit_intent = _intent(
        ids,
        intent_type="exit",
        side="sell",
        position_id=str(uuid4()),
        signal_bar_ts=BAR_TS + timedelta(hours=4),
    )
    exit_decision = _decision_for(exit_intent)
    exit_resp = client.post(
        "/internal/execution/orders",
        json=_body(exit_intent, exit_decision),
        headers={"Idempotency-Key": exit_decision.decision_ref},
    )
    assert exit_resp.status_code == 422
    assert "exit-requires-reduce-only" in exit_resp.json()["type"]
    assert adapter.requests == []


def test_risk_context_includes_open_position(engine: Engine) -> None:
    from aat_risk.context_loader import load_risk_context

    _seed_market(engine)
    ids = _seed_portfolio(engine)
    adapter = PaperBrokerAdapter()
    client = _client(engine, adapter)
    intent = _intent(ids)
    decision = _decision_for(intent)
    placed = client.post(
        "/internal/execution/orders",
        json=_body(intent, decision),
        headers={"Idempotency-Key": decision.decision_ref},
    )
    assert placed.status_code == 202

    probe_intent = _intent(ids, signal_bar_ts=BAR_TS + timedelta(hours=5))
    ctx = load_risk_context(engine, probe_intent, now=NOW, environment="dev")
    assert len(ctx.open_positions) == 1
    position = ctx.open_positions[0]
    assert position.symbol == "AAPL"
    assert position.side == "long"
    assert position.quantity == Decimal("83.33")
    assert position.notional == Decimal("83.33") * Decimal("150")
    assert position.open_risk == Decimal("83.33") * Decimal("3")


def test_unknown_filled_submit_reconciles_individual_execution_history(engine: Engine) -> None:
    _seed_market(engine)
    ids = _seed_portfolio(engine)
    adapter = ScriptedAdapter(behaviors=["timeout", "ack"])
    client = _client(engine, adapter)
    intent = _intent(ids)
    decision = _decision_for(intent)
    response = client.post(
        "/internal/execution/orders",
        json=_body(intent, decision),
        headers={"Idempotency-Key": decision.decision_ref},
    )
    assert response.status_code == 202, response.text
    assert response.json()["state"] == "UNKNOWN_SUBMIT"
    order_id = response.json()["order_id"]

    entry = next(item for item in _order_rows(engine, ids) if not item["reduce_only"])
    client_order_id = client_order_key(
        reduce_only=False,
        order_type=str(entry["order_type"]),
        decision_ref=decision.decision_ref,
        order_id=order_id,
    )
    adapter.venue_history[client_order_id] = VenueOrderView(
        client_order_id=client_order_id,
        venue_order_id="venue-filled-after-timeout",
        state="FILLED",
        quantity=Decimal("83.33"),
        filled_quantity=Decimal("83.33"),
        symbol="AAPL",
        avg_filled_price=Decimal("151"),
    )
    adapter.execution_history[client_order_id] = (
        VenueFill(
            venue_fill_id="venue-exec-1",
            quantity=Decimal("83.33"),
            price=Decimal("151"),
            fee=Decimal("0.12"),
            fee_currency="USD",
            filled_at=NOW,
        ),
    )
    adapter.venue_positions = (
        VenuePositionView(
            symbol="AAPL",
            side="long",
            quantity=Decimal("83.33"),
            avg_entry_price=Decimal("151"),
        ),
    )

    reconciled = client.post("/internal/execution/reconcile")
    assert reconciled.status_code == 200, reconciled.text
    assert reconciled.json()["unknown_resolved"] == 1

    orders = _order_rows(engine, ids)
    entry = next(item for item in orders if not item["reduce_only"])
    protective = next(item for item in orders if item["reduce_only"])
    assert entry["state"] == "FILLED"
    assert Decimal(str(entry["filled_quantity"])) == Decimal("83.33")
    assert protective["state"] == "ACKNOWLEDGED"

    with engine.connect() as conn:
        fills = (
            conn.execute(
                text(
                    "SELECT venue_fill_id, quantity, price, fee, fee_currency, filled_at "
                    "FROM trading.fills WHERE order_id = :id"
                ),
                {"id": order_id},
            )
            .mappings()
            .all()
        )
    assert len(fills) == 1
    assert fills[0]["venue_fill_id"] == "venue-exec-1"
    assert Decimal(str(fills[0]["price"])) == Decimal("151")
    assert Decimal(str(fills[0]["fee"])) == Decimal("0.12")
    assert fills[0]["fee_currency"] == "USD"
