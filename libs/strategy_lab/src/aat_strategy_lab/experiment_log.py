"""Append-only experiment log for deflated Sharpe (docs phase 1)."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class ExperimentRecord:
    experiment_id: str
    strategy_id: str
    params: dict[str, Any]
    metrics: dict[str, Any]
    recorded_at: str


def append_experiment(path: Path, record: ExperimentRecord) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(asdict(record), default=str) + "\n")


def load_experiments(path: Path) -> list[ExperimentRecord]:
    if not path.exists():
        return []
    out: list[ExperimentRecord] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        data = json.loads(line)
        out.append(
            ExperimentRecord(
                experiment_id=str(data["experiment_id"]),
                strategy_id=str(data["strategy_id"]),
                params=dict(data.get("params", {})),
                metrics=dict(data.get("metrics", {})),
                recorded_at=str(data.get("recorded_at", datetime.now(UTC).isoformat())),
            )
        )
    return out


def new_record(strategy_id: str, params: dict[str, Any], metrics: dict[str, Any]) -> ExperimentRecord:
    return ExperimentRecord(
        experiment_id=f"{strategy_id}:{len(params)}",
        strategy_id=strategy_id,
        params=dict(params),
        metrics=dict(metrics),
        recorded_at=datetime.now(UTC).isoformat(),
    )
