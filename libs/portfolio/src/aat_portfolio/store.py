"""Database persistence for portfolio snapshots and role-scoped portfolio reads."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from aat_core.audit.chain import GENESIS_HASH, AuditRecord, compute_hash
from aat_core.config.constants import TIMEFRAME_SECONDS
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
from aat_portfolio.exposure import FXConversion, FXPosition, build_currency_exposure_map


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


def _latest_verified_contract_spec(
    conn: Connection,
    *,
    instrument_id: str,
    as_of: datetime,
) -> dict[str, Any]:
    row = (
        conn.execute(
            text(
                "SELECT spec_id, source, contract_size, effective_from, observed_at, received_at "
                "FROM market_data.instrument_specs WHERE instrument_id = :iid AND verified IS TRUE "
                "AND effective_from <= :as_of AND (effective_to IS NULL OR effective_to > :as_of) "
                "AND observed_at <= :as_of AND received_at <= :as_of "
                "ORDER BY effective_from DESC, observed_at DESC, received_at DESC LIMIT 1"
            ),
            {"iid": instrument_id, "as_of": as_of},
        )
        .mappings()
        .first()
    )
    if row is None:
        raise LookupError(f"no verified point-in-time contract specification for {instrument_id}")
    return dict(row)


def _latest_exposure_bar(
    conn: Connection,
    *,
    instrument_id: str,
    timeframe: str,
    as_of: datetime,
) -> dict[str, Any] | None:
    row = (
        conn.execute(
            text(
                "SELECT close, ts, received_at, source, ingest_run_id FROM market_data.bars "
                "WHERE instrument_id = :iid AND timeframe = :tf AND ts <= :as_of "
                "AND received_at <= :as_of ORDER BY ts DESC LIMIT 1"
            ),
            {"iid": instrument_id, "tf": timeframe, "as_of": as_of},
        )
        .mappings()
        .first()
    )
    if row is None:
        return None
    return dict(row)


def _conversion_observation(
    conn: Connection,
    *,
    currency: str,
    portfolio_currency: str,
    timeframe: str,
    as_of: datetime,
    venue: str,
) -> FXConversion | None:
    """Resolve one exact Forexer pair; no cross-venue or multi-leg triangulation."""
    direct = (
        conn.execute(
            text(
                "SELECT instrument_id FROM market_data.instruments "
                "WHERE venue = :venue AND asset_class = 'forex' "
                "AND base_ccy = :base AND quote_ccy = :quote "
                "ORDER BY instrument_id LIMIT 2"
            ),
            {"base": currency, "quote": portfolio_currency, "venue": venue},
        )
        .scalars()
        .all()
    )
    candidates = direct
    if not candidates:
        candidates = (
            conn.execute(
                text(
                    "SELECT instrument_id FROM market_data.instruments "
                    "WHERE venue = 'forexer' AND asset_class = 'forex' "
                    "AND base_ccy = :base AND quote_ccy = :quote "
                    "ORDER BY instrument_id LIMIT 2"
                ),
                {"base": portfolio_currency, "quote": currency, "venue": venue},
            )
            .scalars()
            .all()
        )
    if len(candidates) > 1:
        raise LookupError(f"ambiguous Forexer FX conversion for {currency}/{portfolio_currency}")
    if not candidates:
        return None
    instrument_id = str(candidates[0])
    row = _latest_exposure_bar(conn, instrument_id=instrument_id, timeframe=timeframe, as_of=as_of)
    if row is None:
        return None
    observed = _as_utc(row["ts"])
    received = _as_utc(row["received_at"])
    if observed > received or received > as_of:
        return None
    close = Decimal(str(row["close"]))
    if not close.is_finite() or close <= 0:
        raise ValueError(f"invalid Forexer FX conversion close for {instrument_id}")
    rate = close if direct else Decimal("1") / close
    return FXConversion(
        currency=currency,
        rate_to_portfolio=rate,
        source=str(row["source"]),
        observation_id=f"{instrument_id}:{timeframe}:{observed.isoformat()}:{row['ingest_run_id']}",
        venue=venue,
        instrument_id=instrument_id,
        observed_at=observed,
        received_at=received,
    )


def portfolio_currency_exposure(
    engine: Engine,
    *,
    portfolio_id: UUID,
    bindings: tuple[RoleBinding, ...],
    as_of: datetime,
    timeframe: str = "1h",
    max_age_bars: int = 2,
    conversion_venue: str = "forexer",
) -> dict[str, Any]:
    """Read open FX positions and Forexer conversion bars, then build a PIT exposure map.

    This is a read-only query over existing trading.positions and market_data.bars.
    Non-FX positions are excluded; only explicit Forexer currency conversions are
    accepted. A stale position mark fails closed, while a stale/missing conversion
    remains visible as unconverted exposure.
    """
    if as_of.tzinfo is None or as_of.utcoffset() is None:
        raise ValueError("as_of must be timezone-aware")
    if timeframe not in TIMEFRAME_SECONDS:
        raise ValueError(f"unsupported exposure timeframe: {timeframe!r}")
    if max_age_bars < 1:
        raise ValueError("max_age_bars must be positive")
    if not conversion_venue.strip():
        raise ValueError("conversion_venue is required")
    cutoff = _as_utc(as_of)
    max_age = timedelta(seconds=TIMEFRAME_SECONDS[timeframe] * max_age_bars)

    with engine.connect() as conn:
        portfolio = _load_portfolio_row(conn, portfolio_id)
        if portfolio is None:
            raise LookupError(f"portfolio not found: {portfolio_id}")
        ensure_can_view_portfolio(bindings, portfolio_id)
        rows = (
            conn.execute(
                text(
                    "SELECT p.position_id, p.portfolio_id, p.instrument_id, p.side, p.quantity, "
                    "i.symbol, i.venue, i.asset_class, i.base_ccy, i.quote_ccy "
                    "FROM trading.positions p "
                    "JOIN market_data.instruments i ON i.instrument_id = p.instrument_id "
                    "WHERE p.portfolio_id = :pid AND p.state <> 'CLOSED' AND i.asset_class = 'forex' "
                    "ORDER BY p.position_id"
                ),
                {"pid": str(portfolio_id)},
            )
            .mappings()
            .all()
        )
        positions: list[FXPosition] = []
        currencies: set[str] = set()
        for row in rows:
            instrument_id = str(row["instrument_id"])
            spec = _latest_verified_contract_spec(conn, instrument_id=instrument_id, as_of=cutoff)
            mark = _latest_exposure_bar(conn, instrument_id=instrument_id, timeframe=timeframe, as_of=cutoff)
            if mark is None:
                raise LookupError(f"no point-in-time {timeframe} mark for open position {row['position_id']}")
            observed = _as_utc(mark["ts"])
            received = _as_utc(mark["received_at"])
            if observed > received or received > cutoff or cutoff - observed > max_age:
                raise LookupError(f"stale or invalid mark for open position {row['position_id']}")
            side = str(row["side"]).casefold()
            if side not in {"long", "short"}:
                raise ValueError(f"unsupported persisted FX position side: {side!r}")
            base = str(row["base_ccy"] or "").upper()
            quote = str(row["quote_ccy"] or "").upper()
            positions.append(
                FXPosition(
                    portfolio_id=str(portfolio_id),
                    position_id=str(row["position_id"]),
                    instrument_id=instrument_id,
                    venue=str(row["venue"]),
                    symbol=str(row["symbol"]),
                    side="buy" if side == "long" else "sell",
                    quantity=Decimal(str(row["quantity"])),
                    contract_size=Decimal(str(spec["contract_size"])),
                    contract_spec_source=str(spec["source"]),
                    contract_spec_observation_id=str(spec["spec_id"]),
                    contract_spec_effective_from=_as_utc(spec["effective_from"]),
                    contract_spec_observed_at=_as_utc(spec["observed_at"]),
                    contract_spec_received_at=_as_utc(spec["received_at"]),
                    base_currency=base,
                    quote_currency=quote,
                    mark_price=Decimal(str(mark["close"])),
                    mark_source=str(mark["source"]),
                    mark_observation_id=(
                        f"{instrument_id}:{timeframe}:{observed.isoformat()}:{mark['ingest_run_id']}"
                    ),
                    mark_observed_at=observed,
                    mark_received_at=received,
                )
            )
            currencies.update((base, quote))

        conversions = [
            conversion
            for currency in sorted(currencies - {portfolio.base_currency.upper()})
            if (
                conversion := _conversion_observation(
                    conn,
                    currency=currency,
                    portfolio_currency=portfolio.base_currency.upper(),
                    timeframe=timeframe,
                    as_of=cutoff,
                )
            )
            is not None
        ]

    return build_currency_exposure_map(
        positions,
        conversions,
        portfolio_id=str(portfolio_id),
        portfolio_currency=portfolio.base_currency,
        as_of=cutoff,
        max_observation_age=max_age,
    )
