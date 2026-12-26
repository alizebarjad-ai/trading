"""API contract tests with an in-memory fake repository (no DB needed)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from aat_api.main import create_app
from aat_api.repository import AuditChainVerification, RepositoryUnavailable, ServiceHeartbeat
from aat_api.settings import Settings
from fastapi.testclient import TestClient

T0 = datetime(2026, 12, 24, 15, 0, 0, tzinfo=UTC)


def make_settings() -> Settings:
    return Settings(AAT_ENV="dev", DATABASE_URL="postgresql+psycopg://unused")  # type: ignore[call-arg]


class FakeRepo:
    def __init__(
        self,
        *,
        reachable: bool = True,
        fail_overview: bool = False,
        verification: AuditChainVerification | None = None,
    ) -> None:
        self.reachable = reachable
        self.fail_overview = fail_overview
        self.verification = verification

    def ping(self) -> bool:
        return self.reachable

    def schema_revision(self) -> str | None:
        return "0001_phase0"

    def service_heartbeats(self) -> list[ServiceHeartbeat]:
        return [ServiceHeartbeat("api", "up", "dev-1", "0.1.0", T0, {})]

    def audit_head(self) -> tuple[int, str]:
        return (0, "0" * 64)

    def audit_verification(self) -> AuditChainVerification | None:
        return self.verification

    def market_summary(self) -> dict[str, dict[str, Any]]:
        if self.fail_overview:
            raise RepositoryUnavailable("OperationalError")
        return {
            "forex": {"instruments": 3, "latest_bar_at": None},
            "crypto": {"instruments": 2, "latest_bar_at": "2026-12-24T14:00:00+00:00"},
        }

    def portfolio_counts(self) -> dict[str, int]:
        return {"total": 1, "active": 1, "by_status": {"active": 1}}

    def investor_count(self) -> int:
        return 1


def client_for(repo: Any) -> TestClient:
    return TestClient(create_app(make_settings(), repo))


def test_healthz() -> None:
    assert client_for(FakeRepo()).get("/healthz").json() == {"status": "ok"}


def test_status_reports_real_state_and_null_for_unshipped_parts() -> None:
    body = client_for(FakeRepo()).get("/api/v1/status").json()
    assert body["environment"] == "dev"
    assert body["database"] == {"reachable": True, "schema_revision": "0001_phase0"}
    assert body["services"][0]["service"] == "api"
    assert body["services"][0]["last_heartbeat_at"].startswith("2026-12-24T15:00:00")
    assert body["kill_switch"] is None
    assert body["audit"]["chain_verified"] is None
    assert body["audit"]["head_seq"] == 0


def test_status_chain_verified_true_when_latest_verification_covers_head() -> None:
    repo = FakeRepo(verification=AuditChainVerification(1, T0, 0, "0" * 64, 0, True))
    body = client_for(repo).get("/api/v1/status").json()
    assert body["audit"]["chain_verified"] is True


def test_status_chain_not_verified_when_failed_or_head_moved() -> None:
    failed = FakeRepo(verification=AuditChainVerification(1, T0, 0, "0" * 64, 1, False))
    assert client_for(failed).get("/api/v1/status").json()["audit"]["chain_verified"] is False
    stale = FakeRepo(verification=AuditChainVerification(1, T0, 0, "f" * 64, 0, True))
    assert client_for(stale).get("/api/v1/status").json()["audit"]["chain_verified"] is False


def test_status_when_database_is_down_has_no_invented_data() -> None:
    body = client_for(FakeRepo(reachable=False)).get("/api/v1/status").json()
    assert body["database"] == {"reachable": False, "schema_revision": None}
    assert body["services"] == []
    assert body["audit"]["head_seq"] is None
    assert body["audit"]["chain_verified"] is None


def test_overview_marks_unavailable_sections() -> None:
    body = client_for(FakeRepo()).get("/api/v1/overview").json()
    assert body["markets"]["forex"] == {"instruments": 3, "latest_bar_at": None}
    assert body["markets"]["crypto"]["latest_bar_at"] == "2026-12-24T14:00:00+00:00"
    assert body["portfolios"] == {"total": 1, "active": 1, "by_status": {"active": 1}}
    assert body["investors"] == 1
    assert body["active_strategies"] is None
    assert body["open_positions"] is None
    assert body["risk_status"] is None
    assert set(body["unavailable"]) == {"active_strategies", "open_positions", "risk_status"}


def test_repository_failure_returns_problem_json_503() -> None:
    resp = client_for(FakeRepo(fail_overview=True)).get("/api/v1/overview")
    assert resp.status_code == 503
    assert resp.headers["content-type"].startswith("application/problem+json")
    body = resp.json()
    assert body["title"] == "Database unavailable"
    assert body["status"] == 503
