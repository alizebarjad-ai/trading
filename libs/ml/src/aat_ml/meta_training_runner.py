"""Explicit, opt-in orchestration for trusted MetaLearner candidate training.

Importing this module has no side effects. The runner reads only already-persisted,
fully labeled, point-in-time snapshots and OOF evidence. It never fetches market
data, executes walk-forward research, activates a model, or submits orders.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy import Engine

from aat_ml.meta_labels import MetaOutcomePolicy
from aat_ml.meta_model import MetaLearner, MetaLearnerConfig
from aat_ml.meta_training_dataset import load_trusted_meta_training_dataset
from aat_ml.registry import ModelRecord, save_meta_learner_candidate


class MetaTrainingRunError(ValueError):
    """Raised when persisted evidence cannot produce a scoped inactive candidate."""


@dataclass(frozen=True)
class MetaCandidateTrainingReport:
    model: ModelRecord
    evaluation_id: str
    instrument_id: str
    instrument: str
    timeframe: str
    policy_name: str
    policy_version: int
    row_count: int
    metrics: dict[str, Any]
    activated: bool = False


def train_meta_learner_candidate(
    engine: Engine,
    *,
    policy: MetaOutcomePolicy,
    instrument_id: str,
    timeframe: str,
    config: MetaLearnerConfig | None = None,
) -> MetaCandidateTrainingReport:
    """Train and persist one inactive candidate from trusted stored evidence.

    This is an explicit operator-invoked function, not an automatic job. All
    labels must be complete, fee-adjusted and provenance-verified; all base
    predictions must resolve to exact persisted OOF model artifacts. The
    candidate is always saved inactive and no promotion path is exposed.
    """
    if not instrument_id.strip() or not timeframe.strip():
        raise MetaTrainingRunError("exact instrument_id and timeframe are required")
    dataset = load_trusted_meta_training_dataset(
        engine,
        policy=policy,
        instrument_id=instrument_id,
        timeframe=timeframe,
    )
    if dataset.instrument_id != instrument_id or dataset.timeframe != timeframe:
        raise MetaTrainingRunError("trusted dataset scope does not match the requested candidate scope")
    if not dataset.rows or not all(dataset.oof_flags):
        raise MetaTrainingRunError("candidate training requires non-empty, fully OOF evidence")
    if len(dataset.rows) != len(dataset.labels) or len(dataset.rows) != len(dataset.oof_evidence):
        raise MetaTrainingRunError("trusted training rows, labels and OOF evidence are not aligned")

    learner = MetaLearner(config or MetaLearnerConfig())
    try:
        metrics = learner.train(
            dataset.rows,
            dataset.labels,
            dataset.oof_flags,
            oof_evidence=dataset.oof_evidence,
        )
        record, evaluation_id = save_meta_learner_candidate(
            engine,
            learner=learner,
            instrument_id=dataset.instrument_id,
            timeframe=dataset.timeframe,
        )
    except Exception as exc:
        raise MetaTrainingRunError(f"MetaLearner candidate training or persistence failed: {exc}") from exc
    if record.active:
        raise MetaTrainingRunError("MetaLearner candidate unexpectedly became active")

    return MetaCandidateTrainingReport(
        model=record,
        evaluation_id=evaluation_id,
        instrument_id=dataset.instrument_id,
        instrument=dataset.instrument,
        timeframe=dataset.timeframe,
        policy_name=dataset.policy_name,
        policy_version=dataset.policy_version,
        row_count=len(dataset.rows),
        metrics=metrics,
    )
