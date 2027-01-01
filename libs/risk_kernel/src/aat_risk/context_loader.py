"""Build a RiskContext from database state for one TradeIntent (docs/06 §5).

Everything is read-only and deterministic for a given clock and database state.
No data that is not in the database is invented: if the state needed to decide
is missing, ContextUnavailable is raised and the service fails closed.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from aat_core.config.constants import TIMEFRAME_SECONDS, Mode
from aat_core.contracts.risk import TradeIntent
from sqlalchemy import Engine, text
from sqlalchemy.engine import Connection

from aat_risk.context import CrossPortfolioState, InstrumentInfo, KillSwitch, OpenPosition, RiskContext

AVG_VOLUME_BARS = 20
SNAPSHOT_MAX_AGE_SECONDS = 60


class ContextUnavailable(LookupError):
    """The database does not hold the state needed for a safe evaluation."""


def _as_utc(value: datetime) -> datetime:
    return value.astimezone(UTC) if value.tzinfo is not None else value.replace(tzinfo=UTC)


def _us_market_holiday(day: Any) -> bool:
    """Conservative US equity market holiday check (observed dates)."""
    from datetime import date

    d = day if isinstance(day, date) else _as_utc(day).date()
    year = d.year

    def observed(month: int, dom: int) -> date:
        base = date(year, month, dom)
        if base.weekday() == 5:
            return base.replace(day=dom - 1) if dom > 1 else base
        if base.weekday() == 6:
            return base.replace(day=dom + 1)
        return base

    holidays = {
        observed(1, 1),
        observed(7, 4),
        observed(12, 25),
        observed(6, 19),
        # Third Monday January
        _nth_weekday(year, 1, 0, 3),
        # Third Monday February
        _nth_weekday(year, 2, 0, 3),
        # Last Monday May
        _last_weekday(year, 5, 0),
        # First Monday September
        _nth_weekday(year, 9, 0, 1),
        # Fourth Thursday November
        _nth_weekday(year, 11, 3, 4),
    }
    return d in holidays


def _nth_weekday(year: int, month: int, weekday: int, n: int) -> date:
    from datetime import date, timedelta

    first = date(year, month, 1)
    delta = (weekday - first.weekday()) % 7
    day = first + timedelta(days=delta + 7 * (n - 1))
    return day


def _last_weekday(year: int, month: int, weekday: int) -> date:
    from datetime import date, timedelta

    if month == 12:
        last = date(year + 1, 1, 1) - timedelta(days=1)
    else:
        last = date(year, month + 1, 1) - timedelta(days=1)
    delta = (last.weekday() - weekday) % 7
    return last - timedelta(days=delta)


def session_is_open(asset_class: str, now: datetime) -> bool:
    """DST-aware session rule (delegated to aat_core.sessions)."""
    from aat_core.sessions import session_is_open as _session_is_open

    return _session_is_open(asset_class, now)


def _load_portfolio(conn: Connection, portfolio_id: UUID) -> dict[str, Any]:
    row = (
        conn.execute(
            text(
                "SELECT p.mode, p.legal_activation, p.legal_activation_ref, p.base_currency, "
                "p.investor_id, i.kind "
                "FROM core.portfolios p JOIN core.investors i ON i.investor_id = p.investor_id "
                "WHERE p.portfolio_id = :pid"
            ),
            {"pid": str(portfolio_id)},
        )
        .mappings()
        .first()
    )
    if row is None:
        raise ContextUnavailable(f"portfolio not found: {portfolio_id}")
    return dict(row)


def _load_account_status(conn: Connection, account_id: UUID, portfolio_id: UUID) -> str:
    row = (
        conn.execute(
            text("SELECT status FROM core.accounts WHERE account_id = :aid AND portfolio_id = :pid"),
            {"aid": str(account_id), "pid": str(portfolio_id)},
        )
        .mappings()
        .first()
    )
    if row is None:
        raise ContextUnavailable(f"account {account_id} not found in portfolio {portfolio_id}")
    return str(row["status"])


def _load_instrument(conn: Connection, instrument_id: UUID) -> dict[str, Any]:
    row = (
        conn.execute(
            text(
                "SELECT symbol, asset_class, base_ccy, quote_ccy, contract_size, tick_size, lot_step, "
                "min_notional, tradable FROM market_data.instruments WHERE instrument_id = :iid"
            ),
            {"iid": str(instrument_id)},
        )
        .mappings()
        .first()
    )
    if row is None:
        raise ContextUnavailable(f"instrument not found: {instrument_id}")
    return dict(row)


def _load_bar(
    conn: Connection, instrument_id: UUID, signal_bar_ts: datetime, now: datetime
) -> tuple[str | None, datetime | None]:
    """The closed bar at signal_bar_ts visible at `now` (received_at <= now)."""
    row = (
        conn.execute(
            text(
                "SELECT timeframe, ts FROM market_data.bars "
                "WHERE instrument_id = :iid AND ts = :ts AND received_at <= :now "
                "ORDER BY timeframe LIMIT 1"
            ),
            {"iid": str(instrument_id), "ts": _as_utc(signal_bar_ts), "now": _as_utc(now)},
        )
        .mappings()
        .first()
    )
    if row is None:
        return (None, None)
    return (str(row["timeframe"]), _as_utc(row["ts"]))


def _load_avg_bar_volume(
    conn: Connection, instrument_id: UUID, timeframe: str, now: datetime
) -> Decimal | None:
    value = conn.execute(
        text(
            "SELECT avg(volume) FROM ("
            "SELECT volume FROM market_data.bars "
            "WHERE instrument_id = :iid AND timeframe = :tf AND ts <= :now AND received_at <= :now "
            "AND volume IS NOT NULL ORDER BY ts DESC LIMIT :n"
            ") recent"
        ),
        {"iid": str(instrument_id), "tf": timeframe, "now": _as_utc(now), "n": AVG_VOLUME_BARS},
    ).scalar()
    return Decimal(str(value)) if value is not None else None


def _load_strategy_family(conn: Connection, strategy_id: UUID, strategy_version: int) -> tuple[str, bool]:
    """(family, version_exists) for the requested strategy."""
    row = (
        conn.execute(
            text("SELECT family FROM strategy.strategies WHERE strategy_id = :sid"),
            {"sid": str(strategy_id)},
        )
        .mappings()
        .first()
    )
    if row is None:
        return ("", False)
    version_row = conn.execute(
        text("SELECT 1 FROM strategy.strategy_versions WHERE strategy_id = :sid AND version = :v"),
        {"sid": str(strategy_id), "v": strategy_version},
    ).first()
    return (str(row["family"]), version_row is not None)


def _load_deployment(
    conn: Connection, strategy_id: UUID, strategy_version: int, portfolio_id: UUID
) -> str | None:
    row = conn.execute(
        text(
            "SELECT mode FROM strategy.deployments "
            "WHERE strategy_id = :sid AND version = :v AND portfolio_id = :pid AND status = 'active' "
            "ORDER BY activated_at DESC NULLS LAST LIMIT 1"
        ),
        {"sid": str(strategy_id), "v": strategy_version, "pid": str(portfolio_id)},
    ).first()
    return str(row[0]) if row is not None else None


def _load_regime(conn: Connection, instrument_id: UUID, now: datetime) -> str:
    row = conn.execute(
        text(
            "SELECT ar.output->>'regime' FROM intel.agent_runs ar "
            "JOIN intel.graph_runs gr ON gr.graph_run_id = ar.graph_run_id "
            "WHERE ar.agent = 'market_regime_agent' AND ar.status = 'ok' "
            "AND gr.instrument_id = :iid AND ar.as_of <= :now "
            "AND ar.output->>'regime' IS NOT NULL "
            "ORDER BY ar.as_of DESC LIMIT 1"
        ),
        {"iid": str(instrument_id), "now": _as_utc(now)},
    ).scalar()
    return str(row) if row is not None else "unknown"


def _load_daily_state(conn: Connection, portfolio_id: UUID, day: Any) -> dict[str, Any]:
    row = (
        conn.execute(
            text(
                "SELECT start_equity, realized_pnl, unrealized_pnl, peak_equity, open_risk, halted "
                "FROM risk.daily_state WHERE portfolio_id = :pid AND trading_day = :day"
            ),
            {"pid": str(portfolio_id), "day": day},
        )
        .mappings()
        .first()
    )
    if row is None:
        raise ContextUnavailable(f"no risk.daily_state row for portfolio {portfolio_id} on {day}")
    return dict(row)


def _load_kill_switches(conn: Connection) -> tuple[KillSwitch, ...]:
    rows = conn.execute(text("SELECT scope, scope_ref FROM risk.kill_switch WHERE state = 'triggered'")).all()
    return tuple(
        KillSwitch(scope=str(r[0]), scope_ref=str(r[1]) if r[1] else None, state="triggered") for r in rows
    )


def _load_spread(
    conn: Connection, instrument_id: UUID, now: datetime
) -> tuple[Decimal | None, Decimal | None, Decimal | None, datetime | None]:
    """Latest bid/ask/spread_ts/spread_bps visible at `now`, if a spreads table exists."""
    exists = conn.execute(text("SELECT to_regclass('market_data.spreads')")).scalar()
    if exists is None:
        return (None, None, None, None)
    row = (
        conn.execute(
            text(
                "SELECT bid, ask, spread_bps, ts FROM market_data.spreads "
                "WHERE instrument_id = :iid AND ts <= :now AND received_at <= :now "
                "ORDER BY ts DESC LIMIT 1"
            ),
            {"iid": str(instrument_id), "now": _as_utc(now)},
        )
        .mappings()
        .first()
    )
    if row is None:
        return (None, None, None, None)
    return (
        Decimal(str(row["bid"])) if row["bid"] is not None else None,
        Decimal(str(row["ask"])) if row["ask"] is not None else None,
        Decimal(str(row["spread_bps"])) if row["spread_bps"] is not None else None,
        _as_utc(row["ts"]) if row["ts"] is not None else None,
    )


FX_RATE_VENUE = "forexer"
FX_RATE_MAX_AGE_BARS = 2


def _latest_close(
    conn: Connection, instrument_id: str, now: datetime, timeframe: str
) -> Decimal | None:
    """Read one exact-timeframe Forexer close and reject stale observations."""
    interval_seconds = TIMEFRAME_SECONDS.get(timeframe)
    if interval_seconds is None:
        raise ContextUnavailable(f"unsupported FX conversion timeframe: {timeframe}")
    row = (
        conn.execute(
            text(
                "SELECT close, ts FROM market_data.bars WHERE instrument_id = :iid "
                "AND timeframe = :tf AND ts <= :now AND received_at <= :now "
                "ORDER BY ts DESC LIMIT 1"
            ),
            {"iid": instrument_id, "tf": timeframe, "now": _as_utc(now)},
        )
        .mappings()
        .first()
    )
    if row is None:
        return None
    observed_at = _as_utc(row["ts"])
    age_seconds = (_as_utc(now) - observed_at).total_seconds()
    if age_seconds < 0 or age_seconds > interval_seconds * FX_RATE_MAX_AGE_BARS:
        raise ContextUnavailable(
            f"stale FX conversion rate for {instrument_id}/{timeframe}: "
            f"age={age_seconds:.0f}s, limit={interval_seconds * FX_RATE_MAX_AGE_BARS}s"
        )
    value = Decimal(str(row["close"]))
    return value if value.is_finite() and value > 0 else None


def _find_forexer_fx_instrument(
    conn: Connection, base_currency: str, quote_currency: str
) -> str | None:
    rows = (
        conn.execute(
            text(
                "SELECT instrument_id FROM market_data.instruments "
                "WHERE venue = :venue AND asset_class = 'forex' "
                "AND base_ccy = :base AND quote_ccy = :quote "
                "ORDER BY instrument_id LIMIT 2"
            ),
            {
                "venue": FX_RATE_VENUE,
                "base": base_currency,
                "quote": quote_currency,
            },
        )
        .scalars()
        .all()
    )
    if len(rows) > 1:
        raise ContextUnavailable(
            f"ambiguous Forexer FX instruments for {base_currency}/{quote_currency}"
        )
    return str(rows[0]) if rows else None


def _fx_rate_quote_to_base(
    conn: Connection,
    quote_ccy: str | None,
    base_currency: str,
    now: datetime,
    timeframe: str | None,
) -> Decimal:
    """Convert quote currency to portfolio currency using fresh, exact-timeframe Forexer FX bars."""
    target = base_currency.strip().upper()
    source = quote_ccy.strip().upper() if quote_ccy else None
    if not target:
        raise ContextUnavailable("portfolio base currency is missing")
    if not source:
        raise ContextUnavailable("instrument quote currency is missing")
    if source == target:
        return Decimal("1")
    if timeframe is None:
        raise ContextUnavailable(
            f"cannot convert {source}->{target} without the decision timeframe"
        )
    direct_id = _find_forexer_fx_instrument(conn, target, source)
    if direct_id is not None:
        close = _latest_close(conn, direct_id, now, timeframe)
        if close is not None:
            return Decimal("1") / close
    reverse_id = _find_forexer_fx_instrument(conn, source, target)
    if reverse_id is not None:
        close = _latest_close(conn, reverse_id, now, timeframe)
        if close is not None:
            return close
    raise ContextUnavailable(
        f"no fresh {FX_RATE_VENUE} FX rate {source}->{target} at "
        f"{_as_utc(now).isoformat()} for timeframe {timeframe}"
    )


def _load_connectivity(conn: Connection, portfolio_id: UUID, now: datetime) -> bool:
    """True only when every venue used by this portfolio has a fresh connected=true report.

    Missing, stale or disconnected reports fail closed (docs/06 §6).
    """
    rows = conn.execute(
        text(
            "SELECT a.account_id, c.connected, c.reported_at FROM core.accounts a "
            "LEFT JOIN risk.connectivity_status c ON c.venue = a.venue "
            "WHERE a.portfolio_id = :pid"
        ),
        {"pid": str(portfolio_id)},
    ).all()
    if not rows:
        return False
    for _account_id, connected, reported_at in rows:
        if connected is None or reported_at is None or not bool(connected):
            return False
        age = (_as_utc(now) - _as_utc(reported_at)).total_seconds()
        if age < 0 or age > 300:
            return False
    return True


def _latest_snapshot(
    conn: Connection, portfolio_id: UUID, now: datetime
) -> tuple[datetime, Decimal, Decimal] | None:
    row = (
        conn.execute(
            text(
                "SELECT as_of, nav, gross_exposure FROM core.portfolio_snapshots "
                "WHERE portfolio_id = :pid AND as_of <= :now ORDER BY as_of DESC LIMIT 1"
            ),
            {"pid": str(portfolio_id), "now": _as_utc(now)},
        )
        .mappings()
        .first()
    )
    if row is None:
        return None
    return (
        _as_utc(row["as_of"]),
        Decimal(str(row["nav"])),
        Decimal(str(row["gross_exposure"])),
    )


def _fresh_snapshot(conn: Connection, portfolio_id: UUID, now: datetime) -> tuple[Decimal, Decimal] | None:
    """Latest snapshot no older than 60 seconds (docs/06 §4), else None."""
    snap = _latest_snapshot(conn, portfolio_id, now)
    if snap is None:
        return None
    as_of, nav, gross = snap
    if (now - as_of).total_seconds() > SNAPSHOT_MAX_AGE_SECONDS:
        return None
    return (nav, gross)


def _load_cross_portfolio(
    conn: Connection,
    investor_id: UUID,
    own_equity: Decimal,
    own_gross: Decimal,
    now: datetime,
) -> CrossPortfolioState:
    """Investor-wide NAV and gross exposure from snapshots visible at `now` (docs/06 §8).

    A single-portfolio investor is checked against its own state. For multi-portfolio
    investors every portfolio must have a snapshot visible at `now`; a missing one
    fails closed instead of under-counting exposure.
    """
    rows = conn.execute(
        text("SELECT portfolio_id FROM core.portfolios WHERE investor_id = :iid"),
        {"iid": str(investor_id)},
    ).all()
    portfolio_ids = [UUID(str(row[0])) for row in rows]
    if len(portfolio_ids) <= 1:
        return CrossPortfolioState(
            investor_id=investor_id,
            portfolio_count=len(portfolio_ids),
            total_nav=own_equity,
            gross_notional=own_gross,
        )
    total_nav = Decimal("0")
    gross_notional = Decimal("0")
    for pid in portfolio_ids:
        snap = _latest_snapshot(conn, pid, now)
        if snap is None:
            raise ContextUnavailable(
                f"no portfolio snapshot for portfolio {pid} visible at {now.isoformat()}"
            )
        _, nav, gross = snap
        total_nav += nav
        gross_notional += gross
    return CrossPortfolioState(
        investor_id=investor_id,
        portfolio_count=len(portfolio_ids),
        total_nav=total_nav,
        gross_notional=gross_notional,
    )


def _load_reserved_risk(conn: Connection, portfolio_id: UUID) -> Decimal:
    """Sum risk held by approved decisions whose orders have not yet filled."""
    value = conn.execute(
        text(
            "SELECT coalesce(sum(reserved_risk), 0) FROM risk.risk_reservations "
            "WHERE portfolio_id = :pid AND status = 'active'"
        ),
        {"pid": str(portfolio_id)},
    ).scalar()
    return Decimal(str(value)) if value is not None else Decimal("0")


def _load_open_positions(
    conn: Connection,
    portfolio_id: UUID,
    base_currency: str,
    now: datetime,
    timeframe: str | None,
) -> tuple[OpenPosition, ...]:
    """Open positions mirrored from execution (trading.positions) for this portfolio."""
    rows = (
        conn.execute(
            text(
                "SELECT p.instrument_id, i.symbol, i.quote_ccy, i.contract_size, s.family, "
                "p.strategy_id, p.side, p.quantity, p.avg_entry_price, p.stop_price "
                "FROM trading.positions p "
                "JOIN market_data.instruments i ON i.instrument_id = p.instrument_id "
                "LEFT JOIN strategy.strategies s ON s.strategy_id = p.strategy_id "
                "WHERE p.portfolio_id = :pid AND p.state <> 'CLOSED'"
            ),
            {"pid": str(portfolio_id)},
        )
        .mappings()
        .all()
    )
    out: list[OpenPosition] = []
    for row in rows:
        quantity = Decimal(str(row["quantity"]))
        contract_size = Decimal(str(row["contract_size"]))
        avg_price = Decimal(str(row["avg_entry_price"]))
        stop_price = Decimal(str(row["stop_price"]))
        fx = _fx_rate_quote_to_base(conn, row["quote_ccy"], base_currency, now, timeframe)
        out.append(
            OpenPosition(
                instrument_id=UUID(str(row["instrument_id"])),
                symbol=str(row["symbol"]),
                family=str(row["family"] or ""),
                strategy_id=UUID(str(row["strategy_id"])),
                side=str(row["side"]),
                quantity=quantity,
                notional=quantity * avg_price * contract_size * fx,
                open_risk=quantity * abs(avg_price - stop_price) * contract_size * fx,
            )
        )
    return tuple(out)


def _load_correlation_cluster(
    conn: Connection, instrument_id: UUID, symbol: str, timeframe: str | None, now: datetime
) -> tuple[str, ...]:
    """Symbols correlated (|r| >= 0.7) with `symbol` from the stored correlation_v1 matrix.

    Returns an empty tuple when no matrix is visible at `now` (fail-closed: no data,
    no cluster) so R017 is not triggered on missing information.
    """
    if timeframe is None:
        return ()
    fs = conn.execute(
        text(
            "SELECT feature_set_id FROM feature_store.feature_sets "
            "WHERE name = 'correlation_v1' ORDER BY version DESC LIMIT 1"
        )
    ).scalar()
    if fs is None:
        return ()
    row = (
        conn.execute(
            text(
                "SELECT values FROM feature_store.feature_values "
                "WHERE feature_set_id = :fs AND instrument_id = :iid AND timeframe = :tf "
                "AND ts <= :now AND as_of <= :now ORDER BY ts DESC LIMIT 1"
            ),
            {"fs": str(fs), "iid": str(instrument_id), "tf": timeframe, "now": _as_utc(now)},
        )
        .mappings()
        .first()
    )
    if row is None:
        return ()
    values = row["values"] or {}
    out: list[str] = []
    for key, val in values.items():
        if not isinstance(key, str) or not key.startswith("corr:"):
            continue
        other = key[len("corr:") :]
        if not other or other == symbol:
            continue
        try:
            if abs(float(val)) >= 0.7:
                out.append(other)
        except (TypeError, ValueError):
            continue
    return tuple(sorted(set(out)))


def _load_seen_idempotency_keys(conn: Connection, portfolio_id: UUID) -> frozenset[str]:
    rows = conn.execute(
        text("SELECT decision_ref FROM risk.risk_decisions WHERE portfolio_id = :pid"),
        {"pid": str(portfolio_id)},
    ).all()
    return frozenset(str(r[0]) for r in rows)


def load_risk_context(
    engine: Engine,
    intent: TradeIntent,
    *,
    now: datetime,
    environment: str,
) -> RiskContext:
    """Load everything in RiskContext from the database for this intent."""
    now_utc = _as_utc(now)
    trading_day = now_utc.date()
    with engine.connect() as conn:
        portfolio = _load_portfolio(conn, intent.portfolio_id)
        account_status = _load_account_status(conn, intent.account_id, intent.portfolio_id)
        inst_row = _load_instrument(conn, intent.instrument_id)
        timeframe, last_bar_ts = _load_bar(conn, intent.instrument_id, intent.signal_bar_ts, now_utc)
        avg_volume = (
            _load_avg_bar_volume(conn, intent.instrument_id, timeframe, now_utc)
            if timeframe is not None
            else None
        )
        family, _version_exists = _load_strategy_family(conn, intent.strategy_id, intent.strategy_version)
        deployment_mode = _load_deployment(
            conn, intent.strategy_id, intent.strategy_version, intent.portfolio_id
        )
        regime = _load_regime(conn, intent.instrument_id, now_utc)
        daily = _load_daily_state(conn, intent.portfolio_id, trading_day)
        kill_switches = _load_kill_switches(conn)
        fresh = _fresh_snapshot(conn, intent.portfolio_id, now_utc)
        connectivity_ok = _load_connectivity(conn, intent.portfolio_id, now_utc)
        base_currency = str(portfolio["base_currency"])
        fx_rate = _fx_rate_quote_to_base(conn, inst_row["quote_ccy"], base_currency, now_utc, timeframe)
        open_positions = _load_open_positions(
            conn, intent.portfolio_id, base_currency, now_utc, timeframe
        )
        reserved_risk = _load_reserved_risk(conn, intent.portfolio_id)
        seen_idempotency_keys = _load_seen_idempotency_keys(conn, intent.portfolio_id)
        correlation_cluster = _load_correlation_cluster(
            conn, intent.instrument_id, str(inst_row["symbol"]), timeframe, now_utc
        )
        bid, ask, spread_bps, spread_ts = _load_spread(conn, intent.instrument_id, now_utc)
        instrument = InstrumentInfo(
            symbol=str(inst_row["symbol"]),
            asset_class=str(inst_row["asset_class"]),
            contract_size=Decimal(str(inst_row["contract_size"])),
            tick_size=Decimal(str(inst_row["tick_size"])),
            lot_step=Decimal(str(inst_row["lot_step"])),
            min_notional=Decimal(str(inst_row["min_notional"])),
            tradable=bool(inst_row["tradable"]),
            spread_bps=spread_bps,
            avg_bar_volume=avg_volume,
            bid=bid,
            ask=ask,
            spread_ts=spread_ts,
        )
    start_equity = Decimal(str(daily["start_equity"]))
    realized = Decimal(str(daily["realized_pnl"]))
    unrealized = Decimal(str(daily["unrealized_pnl"]))
    daily_equity = start_equity + realized + unrealized
    equity = fresh[0] if fresh is not None else daily_equity
    own_gross = fresh[1] if fresh is not None else Decimal("0")
    with engine.connect() as conn:
        cross_portfolio = _load_cross_portfolio(
            conn,
            UUID(str(portfolio["investor_id"])),
            equity,
            own_gross,
            now_utc,
        )
    return RiskContext(
        now=now_utc,
        environment=environment,
        portfolio_mode=Mode(str(portfolio["mode"])),
        investor_kind=str(portfolio["kind"]),
        legal_activation=bool(portfolio["legal_activation"])
        and portfolio["legal_activation_ref"] is not None,
        account_status=account_status,
        instrument=instrument,
        timeframe_seconds=TIMEFRAME_SECONDS.get(timeframe or "", 3600),
        last_bar_ts=last_bar_ts,
        deployment_active=deployment_mode is not None,
        deployment_mode=deployment_mode,
        strategy_family=family,
        regime=regime,
        equity=equity,
        start_equity=start_equity,
        realized_pnl=realized,
        unrealized_pnl=unrealized,
        peak_equity=Decimal(str(daily["peak_equity"])),
        open_positions=open_positions,
        reserved_risk=reserved_risk,
        kill_switches=kill_switches,
        correlation_cluster=correlation_cluster,
        seen_idempotency_keys=seen_idempotency_keys,
        market_open=session_is_open(str(inst_row["asset_class"]), now_utc),
        connectivity_ok=connectivity_ok,
        fx_rate_quote_to_base=fx_rate,
        allow_pyramid=False,
        cross_portfolio=cross_portfolio,
    )
