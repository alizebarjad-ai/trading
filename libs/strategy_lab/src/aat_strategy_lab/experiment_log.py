"""Append-only experiment log for the full learning cycle (docs phase 1).

Tracks: hypothesis, evidence, base model versions, rejected opportunities with
reasons, hypothetical results, actual results, MFE/MAE, costs, and prediction
deviation. Queryable by strategy, regime, and time window.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class ExperimentRecord:
    experiment_id: str
    strategy_id: str
    hypothesis: str = ""
    evidence: dict[str, Any] = field(default_factory=dict)
    model_versions: dict[str, str] = field(default_factory=dict)
    regime: str = ""
    params: dict[str, Any] = field(default_factory=dict)
    metrics: dict[str, Any] = field(default_factory=dict)
    # Opportunity lifecycle
    accepted: bool = True
    rejection_reason: str = ""
    # Results
    hypothetical_result: dict[str, Any] = field(default_factory=dict)
    actual_result: dict[str, Any] = field(default_factory=dict)
    mfe: float | None = None  # Maximum Favorable Excursion
    mae: float | None = None  # Maximum Adverse Excursion
    cost: float | None = None  # Actual cost (fees, slippage)
    prediction_deviation: float | None = None  # Deviation of prediction from actual
    # Metadata
    recorded_at: str = ""
    time_window_start: str = ""
    time_window_end: str = ""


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
                experiment_id=str(data.get("experiment_id", "")),
                strategy_id=str(data.get("strategy_id", "")),
                hypothesis=str(data.get("hypothesis", "")),
                evidence=dict(data.get("evidence", {})),
                model_versions=dict(data.get("model_versions", {})),
                regime=str(data.get("regime", "")),
                params=dict(data.get("params", {})),
                metrics=dict(data.get("metrics", {})),
                accepted=bool(data.get("accepted", True)),
                rejection_reason=str(data.get("rejection_reason", "")),
                hypothetical_result=dict(data.get("hypothetical_result", {})),
                actual_result=dict(data.get("actual_result", {})),
                mfe=_optional_float(data.get("mfe")),
                mae=_optional_float(data.get("mae")),
                cost=_optional_float(data.get("cost")),
                prediction_deviation=_optional_float(data.get("prediction_deviation")),
                recorded_at=str(data.get("recorded_at", datetime.now(UTC).isoformat())),
                time_window_start=str(data.get("time_window_start", "")),
                time_window_end=str(data.get("time_window_end", "")),
            )
        )
    return out


def _optional_float(val: Any) -> float | None:
    if val is None:
        return None
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


def new_record(
    strategy_id: str,
    params: dict[str, Any],
    metrics: dict[str, Any],
    *,
    hypothesis: str = "",
    evidence: dict[str, Any] | None = None,
    model_versions: dict[str, str] | None = None,
    regime: str = "",
    accepted: bool = True,
    rejection_reason: str = "",
    hypothetical_result: dict[str, Any] | None = None,
    actual_result: dict[str, Any] | None = None,
    mfe: float | None = None,
    mae: float | None = None,
    cost: float | None = None,
    prediction_deviation: float | None = None,
    time_window_start: str = "",
    time_window_end: str = "",
) -> ExperimentRecord:
    return ExperimentRecord(
        experiment_id=f"{strategy_id}:{datetime.now(UTC).timestamp()}",
        strategy_id=str(strategy_id),
        hypothesis=hypothesis,
        evidence=dict(evidence or {}),
        model_versions=dict(model_versions or {}),
        regime=regime,
        params=dict(params),
        metrics=dict(metrics),
        accepted=accepted,
        rejection_reason=rejection_reason,
        hypothetical_result=dict(hypothetical_result or {}),
        actual_result=dict(actual_result or {}),
        mfe=mfe,
        mae=mae,
        cost=cost,
        prediction_deviation=prediction_deviation,
        recorded_at=datetime.now(UTC).isoformat(),
        time_window_start=time_window_start,
        time_window_end=time_window_end,
    )


def query_experiments(
    path: Path,
    *,
    strategy_id: str | None = None,
    regime: str | None = None,
    time_start: str | None = None,
    time_end: str | None = None,
    accepted_only: bool = False,
    rejected_only: bool = False,
) -> list[ExperimentRecord]:
    """Query experiments by strategy, regime, and/or time window."""
    records = load_experiments(path)
    result: list[ExperimentRecord] = []
    for r in records:
        if strategy_id is not None and r.strategy_id != strategy_id:
            continue
        if regime is not None and r.regime != regime:
            continue
        if accepted_only and not r.accepted:
            continue
        if rejected_only and r.accepted:
            continue
        if time_start is not None and r.recorded_at < time_start:
            continue
        if time_end is not None and r.recorded_at > time_end:
            continue
        result.append(r)
    return result


def rejected_opportunities(path: Path) -> list[ExperimentRecord]:
    """Return all rejected opportunities with their reasons."""
    return query_experiments(path, rejected_only=True)


def opportunity_summary(path: Path) -> dict[str, Any]:
    """Aggregate summary of all experiments."""
    records = load_experiments(path)
    total = len(records)
    accepted = sum(1 for r in records if r.accepted)
    rejected = total - accepted
    mfe_values = [r.mfe for r in records if r.mfe is not None]
    mae_values = [r.mae for r in records if r.mae is not None]
    costs = [r.cost for r in records if r.cost is not None]
    deviations = [r.prediction_deviation for r in records if r.prediction_deviation is not None]
    return {
        "total": total,
        "accepted": accepted,
        "rejected": rejected,
        "avg_mfe": round(sum(mfe_values) / len(mfe_values), 6) if mfe_values else None,
        "avg_mae": round(sum(mae_values) / len(mae_values), 6) if mae_values else None,
        "total_cost": round(sum(costs), 6) if costs else None,
        "avg_prediction_deviation": round(sum(deviations) / len(deviations), 6) if deviations else None,
    }
