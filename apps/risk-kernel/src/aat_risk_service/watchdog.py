"""Independent watchdog for the Risk Kernel (docs/06 §7).

Runs as its own process (not inside the risk-kernel service): it probes the
Risk Kernel health endpoint. If the kernel is unreachable for more than
`timeout_s` (default 10 s), it writes the kill switch file (`KILL_SWITCH_FILE`)
so execution fails closed into `no_new_orders`. The file is removed when the
kernel answers again. No state is held in memory only; the file is the signal.
"""

from __future__ import annotations

import contextlib
import json
import os
import tempfile
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

DEFAULT_TIMEOUT_SECONDS = 10.0
DEFAULT_INTERVAL_SECONDS = 1.0


@dataclass(frozen=True)
class WatchdogStatus:
    state: str  # "up" | "no_new_orders"
    last_success_at: datetime | None
    reason: str | None


def watchdog_state(
    last_success_at: datetime | None, now: datetime, *, timeout_s: float = DEFAULT_TIMEOUT_SECONDS
) -> str:
    """`up` while the last successful probe is within the timeout, else `no_new_orders`."""
    if last_success_at is None:
        return "no_new_orders"
    if (now - last_success_at).total_seconds() > timeout_s:
        return "no_new_orders"
    return "up"


def write_kill_switch_file(
    path: Path, *, reason: str, written_at: datetime, owner: str = "watchdog"
) -> None:
    """Atomically write the no-new-orders signal file.

    ``owner`` records who created the file so manual/operator files are not
    cleared by the automated watchdog.
    """
    payload = {
        "state": "no_new_orders",
        "reason": reason,
        "owner": owner,
        "written_at": written_at.astimezone(UTC).isoformat(),
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
    except BaseException:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise


def clear_kill_switch_file(path: Path, *, force: bool = False) -> bool:
    """Clear the file only if it was created by the automated watchdog.

    Returns True when the file was removed. Manual/operator files are left
    untouched unless ``force=True``.
    """
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return False
    except (OSError, ValueError):
        # Unreadable/invalid file: leave it in place (fail-closed).
        return False
    owner = payload.get("owner") if isinstance(payload, dict) else None
    if not force and owner not in {"watchdog", "automated", "system"}:
        return False
    with contextlib.suppress(FileNotFoundError):
        path.unlink()
    return True


def run_watchdog(
    probe: Callable[[], bool],
    path: Path,
    *,
    timeout_s: float = DEFAULT_TIMEOUT_SECONDS,
    interval_s: float = DEFAULT_INTERVAL_SECONDS,
    clock: Callable[[], datetime] | None = None,
    sleep: Callable[[float], None] = time.sleep,
    max_iterations: int | None = None,
) -> str:
    """Probe loop. Returns the final state. `max_iterations=None` runs forever."""
    now_fn: Callable[[], datetime] = clock or (lambda: datetime.now(UTC))
    last_success_at: datetime | None = None
    last_success_monotonic: float | None = None
    file_written = False
    iteration = 0
    state = "up"
    while max_iterations is None or iteration < max_iterations:
        iteration += 1
        now = now_fn()
        monotonic_now = time.monotonic()
        try:
            ok = bool(probe())
        except Exception:
            ok = False
        if ok:
            last_success_at = now
            last_success_monotonic = monotonic_now
        state = watchdog_state(last_success_at, now, timeout_s=timeout_s)
        # also fail when wall time advances while probes keep failing (deterministic clocks)
        if (
            last_success_at is not None
            and last_success_monotonic is not None
            and (monotonic_now - last_success_monotonic) > timeout_s
        ):
            state = "no_new_orders"
        if state == "no_new_orders":
            if not file_written:
                write_kill_switch_file(path, reason="risk-kernel-unreachable", written_at=now)
                file_written = True
        else:
            if file_written:
                clear_kill_switch_file(path)
            elif path.exists():
                # Only clear if the file belongs to the watchdog.
                clear_kill_switch_file(path)
            file_written = False
        if max_iterations is not None and iteration >= max_iterations:
            break
        sleep(interval_s)
    return state


def _http_probe(url: str, *, timeout: float) -> bool:
    target = url.rstrip("/") + "/healthz"
    try:
        with urllib.request.urlopen(target, timeout=timeout) as response:
            return 200 <= int(response.status) < 300
    except (urllib.error.URLError, TimeoutError, OSError):
        return False


def main() -> int:
    url = os.environ.get("RISK_KERNEL_URL")
    path = os.environ.get("KILL_SWITCH_FILE")
    if not url or not path:
        raise SystemExit("RISK_KERNEL_URL and KILL_SWITCH_FILE are required")
    timeout_s = float(os.environ.get("RISK_WATCHDOG_TIMEOUT_S", str(DEFAULT_TIMEOUT_SECONDS)))
    interval_s = float(os.environ.get("RISK_WATCHDOG_INTERVAL_S", str(DEFAULT_INTERVAL_SECONDS)))
    try:
        run_watchdog(
            lambda: _http_probe(url, timeout=min(timeout_s, 5.0)),
            Path(path),
            timeout_s=timeout_s,
            interval_s=interval_s,
        )
    except KeyboardInterrupt:
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
