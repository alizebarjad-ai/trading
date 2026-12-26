"""Database persistence for portfolio snapshots and role-scoped portfolio reads."""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from aat_core.audit.chain import GENESIS_HASH, AuditRecord, compute_hash
from aat_core.contracts.common import utc_now
from aat_core.contracts.signing import canonical_json
from sqlalchemy import Engine, text
from sqlalchemy.engine import Connection

from aat_portfolio.domain import (
    AccessDenied,
    PortfolioDetail,
    PortfolioInfo,
    RoleBinding,
    Snapshot,
    build_portfolio_detail,
    ensure_can_view_portfolio,
    nav_from_daily_state,
    visible_portfolios,
)


def _as_utc(value: datetime) -> datetime:
    return value.astimezone(UTC) if value.tzinfo is not None else value.replace(tzinfo=UTC)


def _append_audit(
    conn: Connection,
    *,
    actor: str,
    action: str,
    subject_type: str,
    subject_id: str,
    payload: dict[str, Any],
    occurred_at: datetime,
) -> None:
    prev_hash = conn.execute(text("SELECT hash FROM audit.events ORDER BY seq DESC LIMIT 1")).scalar()
    prev = str(prev_hash) if prev_hash else GENESIS_HASH
    record = AuditRecord(
        actor=actor,
        action=action,
        subject_type=subject_type,
        subject_id=subject_id,
        payload=payload,
        occurred_at=occurred_at,
    )
    entry_hash = compute_hash(prev, record)
    conn.execute(
        text(
            "INSERT INTO audit.events (occurred_at, actor, action, subject_type, subject_id, payload, prev_hash, hash) "
            "VALUES (:occurred_at, :actor, :action, :subject_type, :subject_id, CAST(:payload AS jsonb), :prev_hash, :hash)"
        ),
        {
            "occurred_at": record.occurred_at,
            "actor": actor,
            "action": action,
            "subject_type": subject_type,
            "subject_id": subject_id,
            "payload": canonical_json(payload),
            "prev_hash": prev,
            "hash": entry_hash,
        },
    )


def _row_to_portfolio(row: Any) -> PortfolioInfo:
    return PortfolioInfo(
        portfolio_id=UUID(str(row["portfolio_id"])),
        investor_id=UUID(str(row["investor_id"])),
        name=str(row["name"]),
        base_currency=str(row["base_currency"]),
        mode=str(row["mode"]),
        status=str(row["status"]),
    )


def _row_to_snapshot(row: Any) -> Snapshot:
    return Snapshot(
        snapshot_id=UUID(str(row["snapshot_id"])),
        portfolio_id=UUID(str(row["portfolio_id"])),
        as_of=_as_utc(row["as_of"]),
        nav=Decimal(str(row["nav"])),
        gross_exposure=Decimal(str(row["gross_exposure"])),
        source=str(row["source"]),
    )


def _load_portfolio_row(conn: Connection, portfolio_id: UUID) -> PortfolioInfo | None:
    row = (
        conn.execute(
            text(
                "SELECT portfolio_id, investor_id, name, base_currency, mode, status "
                "FROM core.portfolios WHERE portfolio_id = :pid"
            ),
            {"pid": str(portfolio_id)},
        )
        .mappings()
        .first()
    )
    return _row_to_portfolio(row) if row is not None else None


def create_snapshot(
    engine: Engine,
    *,
    portfolio_id: UUID,
    as_of: datetime,
    nav: Decimal,
    source: str,
    gross_exposure: Decimal = Decimal("0"),
    actor: str = "service:portfolio",
) -> UUID:
    """Record a NAV snapshot once per (portfolio_id, as_of); audit in the same transaction."""
    if not source.strip():
        raise ValueError("source is required")
    when = _as_utc(as_of)
    with engine.begin() as conn:
        portfolio = _load_portfolio_row(conn, portfolio_id)
        if portfolio is None:
            raise LookupError(f"portfolio not found: {portfolio_id}")
        existing = conn.execute(
            text(
                "SELECT snapshot_id FROM core.portfolio_snapshots WHERE portfolio_id = :pid AND as_of = :at"
            ),
            {"pid": str(portfolio_id), "at": when},
        ).scalar()
        if existing is not None:
            return UUID(str(existing))
        snapshot_id = uuid4()
        conn.execute(
            text(
                "INSERT INTO core.portfolio_snapshots "
                "(snapshot_id, portfolio_id, as_of, nav, gross_exposure, source) "
                "VALUES (:sid, :pid, :at, :nav, :gross, :source)"
            ),
            {
                "sid": str(snapshot_id),
                "pid": str(portfolio_id),
                "at": when,
                "nav": str(nav),
                "gross": str(gross_exposure),
                "source": source,
            },
        )
        _append_audit(
            conn,
            actor=actor,
            action="portfolio.snapshot.recorded",
            subject_type="portfolio_snapshot",
            subject_id=str(snapshot_id),
            payload={
                "portfolio_id": str(portfolio_id),
                "as_of": when.isoformat(),
                "nav": str(nav),
                "gross_exposure": str(gross_exposure),
                "source": source,
            },
            occurred_at=utc_now(),
        )
    return snapshot_id


def snapshot_from_daily_state(
    engine: Engine,
    *,
    portfolio_id: UUID,
    trading_day: date,
    as_of: datetime,
    gross_exposure: Decimal = Decimal("0"),
    source: str = "risk.daily_state",
    actor: str = "service:portfolio",
) -> UUID:
    """Build a snapshot from the stored daily state; fails if the row is missing."""
    with engine.connect() as conn:
        row = (
            conn.execute(
                text(
                    "SELECT start_equity, realized_pnl, unrealized_pnl FROM risk.daily_state "
                    "WHERE portfolio_id = :pid AND trading_day = :day"
                ),
                {"pid": str(portfolio_id), "day": trading_day},
            )
            .mappings()
            .first()
        )
    if row is None:
        raise LookupError(f"no risk.daily_state row for portfolio {portfolio_id} on {trading_day}")
    nav = nav_from_daily_state(
        Decimal(str(row["start_equity"])),
        Decimal(str(row["realized_pnl"])),
        Decimal(str(row["unrealized_pnl"])),
    )
    return create_snapshot(
        engine,
        portfolio_id=portfolio_id,
        as_of=as_of,
        nav=nav,
        gross_exposure=gross_exposure,
        source=source,
        actor=actor,
    )


def snapshots_until(
    conn: Connection, portfolio_id: UUID, until: datetime, *, limit: int = 400
) -> tuple[Snapshot, ...]:
    rows = (
        conn.execute(
            text(
                "SELECT snapshot_id, portfolio_id, as_of, nav, gross_exposure, source "
                "FROM core.portfolio_snapshots WHERE portfolio_id = :pid AND as_of <= :until "
                "ORDER BY as_of DESC LIMIT :limit"
            ),
            {"pid": str(portfolio_id), "until": _as_utc(until), "limit": limit},
        )
        .mappings()
        .all()
    )
    return tuple(_row_to_snapshot(row) for row in rows)


def list_portfolios(engine: Engine, bindings: tuple[RoleBinding, ...]) -> tuple[PortfolioInfo, ...]:
    """All portfolios visible to the role bindings; never leaks other scopes (docs/03 §6)."""
    with engine.connect() as conn:
        rows = (
            conn.execute(
                text(
                    "SELECT portfolio_id, investor_id, name, base_currency, mode, status "
                    "FROM core.portfolios ORDER BY created_at, portfolio_id"
                )
            )
            .mappings()
            .all()
        )
    portfolios = tuple(_row_to_portfolio(row) for row in rows)
    return visible_portfolios(bindings, portfolios)


def portfolio_detail(
    engine: Engine,
    *,
    portfolio_id: UUID,
    bindings: tuple[RoleBinding, ...],
    now: datetime,
) -> PortfolioDetail:
    """NAV, gross exposure and daily/weekly/monthly PnL for one visible portfolio."""
    when = _as_utc(now)
    with engine.connect() as conn:
        portfolio = _load_portfolio_row(conn, portfolio_id)
        if portfolio is None:
            raise LookupError(f"portfolio not found: {portfolio_id}")
        ensure_can_view_portfolio(bindings, portfolio_id)
        snapshots = snapshots_until(conn, portfolio_id, when)
    return build_portfolio_detail(portfolio, snapshots, when)


def activate_legal(
    engine: Engine,
    *,
    investor_id: UUID,
    portfolio_id: UUID,
    legal_ref: str,
    reason: str,
    actor: str,
    occurred_at: datetime | None = None,
) -> dict[str, Any]:
    """Set legal activation for a live portfolio of an investor (docs/03 §2.5, docs/06 §10).

    Only the compliance endpoint calls this. The change and its audit row
    (`legal.activation.changed`) are written in one transaction.
    """
    if not legal_ref.strip():
        raise ValueError("legal_ref is required")
    if not reason.strip():
        raise ValueError("reason is required")
    if not actor.strip():
        raise ValueError("actor is required")
    when = _as_utc(occurred_at) if occurred_at is not None else utc_now()
    with engine.begin() as conn:
        row = (
            conn.execute(
                text(
                    "SELECT investor_id, legal_activation, legal_activation_ref FROM core.portfolios "
                    "WHERE portfolio_id = :pid"
                ),
                {"pid": str(portfolio_id)},
            )
            .mappings()
            .first()
        )
        if row is None or UUID(str(row["investor_id"])) != investor_id:
            raise LookupError(f"portfolio {portfolio_id} not found for investor {investor_id}")
        previous_ref = row["legal_activation_ref"]
        already = bool(row["legal_activation"]) and previous_ref == legal_ref
        if not already:
            conn.execute(
                text(
                    "UPDATE core.portfolios SET legal_activation = TRUE, legal_activation_ref = :ref "
                    "WHERE portfolio_id = :pid"
                ),
                {"ref": legal_ref, "pid": str(portfolio_id)},
            )
            _append_audit(
                conn,
                actor=f"user:{actor}",
                action="legal.activation.changed",
                subject_type="portfolio",
                subject_id=str(portfolio_id),
                payload={
                    "investor_id": str(investor_id),
                    "legal_activation": True,
                    "previous_legal_activation_ref": previous_ref,
                    "legal_ref": legal_ref,
                    "reason": reason,
                },
                occurred_at=when,
            )
    return {
        "investor_id": investor_id,
        "portfolio_id": portfolio_id,
        "legal_activation": True,
        "legal_activation_ref": legal_ref,
    }


def get_portfolio(engine: Engine, *, portfolio_id: UUID, bindings: tuple[RoleBinding, ...]) -> PortfolioInfo:
    with engine.connect() as conn:
        portfolio = _load_portfolio_row(conn, portfolio_id)
    if portfolio is None:
        raise LookupError(f"portfolio not found: {portfolio_id}")
    if not visible_portfolios(bindings, (portfolio,)):
        raise AccessDenied(f"no role binding grants access to portfolio {portfolio_id}")
    return portfolio
