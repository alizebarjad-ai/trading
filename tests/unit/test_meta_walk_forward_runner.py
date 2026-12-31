from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from aat_ml.meta_model import MetaFeatureRow, OOFRowEvidence
from aat_ml.meta_training_dataset import TrustedMetaTrainingDataset
from aat_ml.meta_walk_forward import MetaWalkForwardFold, MetaWalkForwardPlan
from aat_ml import meta_walk_forward_runner as runner


START = datetime(2026, 1, 1, tzinfo=UTC)


def _dataset() -> TrustedMetaTrainingDataset:
    rows: list[MetaFeatureRow] = []
    evidence: list[OOFRowEvidence] = []
    for index in range(9):
        timestamp = START + timedelta(hours=index)
        rows.append(
            MetaFeatureRow(
                base_predictions={"technical": 0.6, "regime": 0.4},
                base_confidences={"technical": 0.8, "regime": 0.7},
                timestamp=timestamp,
                label_end_at=timestamp + timedelta(minutes=10),
                instrument="EURUSD",
                asset_class="forex",
                timeframe="1h",
            )
        )
        evidence.append(
            OOFRowEvidence(
                fold_id="source-fold",
                source_run_id="source-run",
                model_refs={"technical": "technical:v1", "regime": "regime:v1"},
                model_artifact_sha256={"technical": "a" * 64, "regime": "b" * 64},
                agent_message_sha256={},
                trained_until={
                    "technical": timestamp - timedelta(hours=2),
                    "regime": timestamp - timedelta(hours=2),
                },
                prediction_as_of={"technical": timestamp, "regime": timestamp},
                prediction_generated_at={"technical": timestamp, "regime": timestamp},
            )
        )
    return TrustedMetaTrainingDataset(
        policy_name="test-policy",
        policy_version=1,
        policy_sha256="c" * 64,
        instrument_id="instrument-1",
        instrument="EURUSD",
        asset_class="forex",
        timeframe="1h",
        rows=rows,
        labels=[index % 2 for index in range(9)],
        oof_flags=[True] * 9,
        oof_evidence=evidence,
        row_ids=[f"row-{index}" for index in range(9)],
        label_ids=[f"label-{index}" for index in range(9)],
    )


def _plan() -> MetaWalkForwardPlan:
    fold = MetaWalkForwardFold(
        fold_id="meta-wf-" + "a" * 20,
        train_indices=(0, 1, 2),
        calibration_indices=(4, 5),
        test_indices=(7, 8),
        training_data_start=START,
        training_data_end=START + timedelta(hours=2),
        training_label_end=START + timedelta(hours=2, minutes=10),
        calibration_start=START + timedelta(hours=4),
        calibration_end=START + timedelta(hours=5),
        calibration_label_end=START + timedelta(hours=5, minutes=10),
        test_start=START + timedelta(hours=7),
        test_end=START + timedelta(hours=8),
    )
    return MetaWalkForwardPlan(
        folds=(fold,),
        warmup_indices=(),
        row_count=9,
        embargo_rows=1,
        calibration_fraction=0.25,
    )


def test_walk_forward_runner_passes_exact_purged_partition_sizes(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, object] = {}

    class FakeLearner:
        def __init__(self, _config: object) -> None:
            self.model_ref = "meta:test-fold"
            self._rows: list[MetaFeatureRow] = []

        def train(
            self,
            rows: list[MetaFeatureRow],
            labels: list[int],
            flags: list[bool],
            *,
            oof_evidence: list[OOFRowEvidence],
            split_sizes: tuple[int, int, int],
        ) -> dict[str, object]:
            captured["rows"] = rows
            captured["labels"] = labels
            captured["flags"] = flags
            captured["evidence"] = oof_evidence
            captured["split_sizes"] = split_sizes
            return {"brier": 0.2, "brier_skill_score": 0.1}

        def to_bytes(self) -> bytes:
            return b"fold-artifact"

    monkeypatch.setattr(runner, "MetaLearner", FakeLearner)

    result = runner.evaluate_meta_walk_forward(_dataset(), _plan())

    assert result.fold_count == 1
    assert captured["split_sizes"] == (3, 2, 2)
    assert len(captured["rows"]) == 7
    assert [row.timestamp for row in captured["rows"]] == [
        START,
        START + timedelta(hours=1),
        START + timedelta(hours=2),
        START + timedelta(hours=4),
        START + timedelta(hours=5),
        START + timedelta(hours=7),
        START + timedelta(hours=8),
    ]
    assert captured["labels"] == [0, 1, 0, 0, 1, 1, 0]
    assert all(captured["flags"])
    assert result.folds[0].artifact_sha256


def test_walk_forward_runner_rejects_plan_with_incorrect_label_boundary() -> None:
    plan = _plan()
    fold = plan.folds[0]
    invalid_fold = MetaWalkForwardFold(
        **{
            **fold.__dict__,
            "calibration_label_end": fold.calibration_label_end + timedelta(hours=1),
        }
    )
    invalid_plan = MetaWalkForwardPlan(
        folds=(invalid_fold,),
        warmup_indices=plan.warmup_indices,
        row_count=plan.row_count,
        embargo_rows=plan.embargo_rows,
        calibration_fraction=plan.calibration_fraction,
    )

    with pytest.raises(runner.MetaWalkForwardEvaluationError, match="label horizons do not match"):
        runner.evaluate_meta_walk_forward(_dataset(), invalid_plan)
