"""Read-only repository for the Command Center.

Only tables that exist in the current schema phase are queried. Anything not yet
shipped is reported as unavailable (None), never as a fabricated value.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Protocol

from sqlalchemy import Engine, text
from sqlalchemy.exc import SQLAlchemyError

GENESIS_HASH = "0" * 64


class RepositoryUnavailable(RuntimeError):
    pass


@dataclass(frozen=True)
class ServiceHeartbeat:
    service: str
    state: str
    instance: str
    version: str
    last_heartbeat_at: datetime
    detail: dict[str, Any]


@dataclass(frozen=True)
class AuditChainVerification:
    verification_id: int
    verified_at: datetime
    to_seq: int
    to_hash: str
    events_verified: int
    ok: bool


class CommandCenterRepository(Protocol):
    def ping(self) -> bool: ...

    def schema_revision(self) -> str | None: ...

    def service_heartbeats(self) -> list[ServiceHeartbeat]: ...

    def audit_head(self) -> tuple[int, str]: ...

    def audit_verification(self) -> AuditChainVerification | None: ...

    def market_summary(self) -> dict[str, dict[str, Any]]: ...

    def portfolio_counts(self) -> dict[str, Any]: ...

    def investor_count(self) -> int: ...


class SqlCommandCenterRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    @property
    def engine(self) -> Engine:
        return self._engine

    def ping(self) -> bool:
        try:
            with self._engine.connect() as conn:
                conn.execute(text("SELECT 1"))
            return True
        except SQLAlchemyError:
            return False

    def _scalar(self, sql: str) -> Any:
        try:
            with self._engine.connect() as conn:
                return conn.execute(text(sql)).scalar()
        except SQLAlchemyError as exc:
            raise RepositoryUnavailable(str(exc.__class__.__name__)) from exc

    def schema_revision(self) -> str | None:
        try:
            with self._engine.connect() as conn:
                value = conn.execute(text("SELECT version_num FROM alembic_version LIMIT 1")).scalar()
            return str(value) if value is not None else None
        except SQLAlchemyError:
            return None

    def service_heartbeats(self) -> list[ServiceHeartbeat]:
        try:
            with self._engine.connect() as conn:
                rows = conn.execute(
                    text(
                        "SELECT service, state, instance, version, last_heartbeat_at, detail "
                        "FROM ops.service_heartbeats ORDER BY service"
                    )
                ).mappings()
                return [
                    ServiceHeartbeat(
                        service=str(r["service"]),
                        state=str(r["state"]),
                        instance=str(r["instance"]),
                        version=str(r["version"]),
                        last_heartbeat_at=r["last_heartbeat_at"].astimezone(UTC),
                        detail=dict(r["detail"] or {}),
                    )
                    for r in rows
                ]
        except SQLAlchemyError as exc:
            raise RepositoryUnavailable(str(exc.__class__.__name__)) from exc

    def audit_head(self) -> tuple[int, str]:
        try:
            with self._engine.connect() as conn:
                row = conn.execute(
                    text("SELECT seq, hash FROM audit.events ORDER BY seq DESC LIMIT 1")
                ).first()
            if row is None:
                return (0, GENESIS_HASH)
            return (int(row[0]), str(row[1]))
        except SQLAlchemyError as exc:
            raise RepositoryUnavailable(str(exc.__class__.__name__)) from exc

    def audit_verification(self) -> AuditChainVerification | None:
        try:
            with self._engine.connect() as conn:
                row = (
                    conn.execute(
                        text(
                            "SELECT verification_id, verified_at, to_seq, to_hash, events_verified, ok "
                            "FROM audit.chain_verifications ORDER BY verification_id DESC LIMIT 1"
                        )
                    )
                    .mappings()
                    .first()
                )
            if row is None:
                return None
            return AuditChainVerification(
                verification_id=int(row["verification_id"]),
                verified_at=row["verified_at"].astimezone(UTC),
                to_seq=int(row["to_seq"]),
                to_hash=str(row["to_hash"]),
                events_verified=int(row["events_verified"]),
                ok=bool(row["ok"]),
            )
        except SQLAlchemyError as exc:
            raise RepositoryUnavailable(str(exc.__class__.__name__)) from exc

    def market_summary(self) -> dict[str, dict[str, Any]]:
        """Per asset class: instrument count and latest bar timestamp (None if no bars)."""
        try:
            with self._engine.connect() as conn:
                rows = conn.execute(
                    text(
                        "SELECT i.asset_class, count(DISTINCT i.instrument_id) AS instruments, "
                        "max(b.ts) AS latest_bar_at "
                        "FROM market_data.instruments i "
                        "LEFT JOIN market_data.bars b ON b.instrument_id = i.instrument_id "
                        "GROUP BY i.asset_class ORDER BY i.asset_class"
                    )
                ).mappings()
                out: dict[str, dict[str, Any]] = {}
                for r in rows:
                    latest = r["latest_bar_at"]
                    out[str(r["asset_class"])] = {
                        "instruments": int(r["instruments"]),
                        "latest_bar_at": latest.astimezone(UTC).isoformat() if latest else None,
                    }
                return out
        except SQLAlchemyError as exc:
            raise RepositoryUnavailable(str(exc.__class__.__name__)) from exc

    def portfolio_counts(self) -> dict[str, Any]:
        try:
            with self._engine.connect() as conn:
                rows = conn.execute(
                    text("SELECT status, count(*) AS n FROM core.portfolios GROUP BY status")
                ).mappings()
                counts = {str(r["status"]): int(r["n"]) for r in rows}
            return {
                "total": sum(counts.values()),
                "active": counts.get("active", 0),
                "by_status": counts,
            }
        except SQLAlchemyError as exc:
            raise RepositoryUnavailable(str(exc.__class__.__name__)) from exc

    def investor_count(self) -> int:
        return int(self._scalar("SELECT count(*) FROM core.investors") or 0)


def make_engine(database_url: str) -> Engine:
    from aat_core.db.session import make_engine as core_make_engine

    return core_make_engine(database_url)


def utc_now() -> datetime:
    return datetime.now(UTC)
