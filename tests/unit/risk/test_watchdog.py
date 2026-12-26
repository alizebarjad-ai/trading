"""Unit tests for the independent Risk Kernel watchdog (docs/06 §7)."""

from __future__ import annotations

import json
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path

from aat_risk_service.watchdog import (
    clear_kill_switch_file,
    run_watchdog,
    watchdog_state,
    write_kill_switch_file,
)

NOW = datetime(2026, 12, 24, 15, 0, 0, tzinfo=UTC)


def test_watchdog_state_timeout_boundary() -> None:
    assert watchdog_state(None, NOW) == "no_new_orders"
    assert watchdog_state(NOW, NOW) == "up"
    assert watchdog_state(NOW, NOW + timedelta(seconds=10)) == "up"
    assert watchdog_state(NOW, NOW + timedelta(seconds=10.001)) == "no_new_orders"


def test_kill_switch_file_is_written_and_cleared() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "sub" / "kill_switch.json"
        write_kill_switch_file(path, reason="risk-kernel-unreachable", written_at=NOW)
        data = json.loads(path.read_text(encoding="utf-8"))
        assert data["state"] == "no_new_orders"
        assert data["reason"] == "risk-kernel-unreachable"
        assert data["written_at"] == NOW.isoformat()
        clear_kill_switch_file(path)
        assert not path.exists()
        clear_kill_switch_file(path)  # clearing twice is safe


def test_watchdog_writes_file_after_timeout_and_removes_on_recovery() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "kill_switch.json"
        clock_values = iter([NOW, NOW + timedelta(seconds=2), NOW + timedelta(seconds=12)])
        state = run_watchdog(
            lambda: False,
            path,
            timeout_s=10,
            interval_s=0,
            clock=lambda: next(clock_values),
            sleep=lambda _: None,
            max_iterations=3,
        )
        assert state == "no_new_orders"
        assert path.exists()

        recovered = run_watchdog(
            lambda: True,
            path,
            timeout_s=10,
            interval_s=0,
            clock=lambda: NOW + timedelta(seconds=13),
            sleep=lambda _: None,
            max_iterations=1,
        )
        assert recovered == "up"
        assert not path.exists()


def test_watchdog_keeps_up_while_probe_succeeds_and_treats_errors_as_failure() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "kill_switch.json"

        def failing_probe() -> bool:
            raise ConnectionError("kernel down")

        state = run_watchdog(
            failing_probe,
            path,
            timeout_s=10,
            interval_s=0,
            clock=lambda: NOW,
            sleep=lambda _: None,
            max_iterations=1,
        )
        # first failed probe with no prior success means not up yet
        assert state == "no_new_orders"
        assert path.exists()
