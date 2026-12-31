"""Tests for trusted, policy-bound MetaLearner dataset assembly."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

from aat_ml.meta_labels import MetaOutcomePolicy
from aat_ml.meta_model import MetaFeatureRow, OOFRowEvidence


AS_OF = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)
ENTRY_AT = AS_OF + timedelta(minutes=1)
EXIT_AT = AS_OF + timedelta(minutes=30)
POLICY = MetaOutcomePolicy("intraday-success", 1, 3600, Decimal("0.001"))
SOURCE_VERSION = "future-bars-sha256"


def _record(**overrides: object) -> dict[str, object]:
    refs = {
        "entry": {
            "source": "broker",
            "observation_id": "entry-1",
            "instrument_id": "instrument-1",
            "venue": "forexer",
            "unit": "instrument_price",
            "data_version": SOURCE_VERSION,
            "value": "100",
            "observed_at": ENTRY_AT,
            "received_at": ENTRY_AT,
        },
        "exit": {
            "source": "broker",
            "observation_id": "exit-1",
            "instrument_id": "instrument-1",
            "venue": "forexer",
            "unit": "instrument_price",
            "data_version": SOURCE_VERSION,
            "value": "101",
            "observed_at": EXIT_AT,
            "received_at": EXIT_AT,
        },
        "cost": {
            "source": "broker",
            "observation_id": "cost-1",
            "instrument_id": "instrument-1",
            "venue": "forexer",
            "unit": "fractional_return",
            "data_version": SOURCE_VERSION,
            "value": "0.002",
            "observed_at": AS_OF - timedelta(minutes=1),
            "received_at": AS_OF,
        },
    }
    record: dict[str, object] = {
        "policy_name": POLICY.name,
        "policy_version": POLICY.version,
        "policy_sha256": POLICY.sha256,
        "horizon_seconds": POLICY.horizon_seconds,
        "entry_at": ENTRY_AT,
        "exit_at": EXIT_AT,
        "entry_price": Decimal("100"),
        "exit_price": Decimal("101"),
        "side": "long",
        "gross_return": Decimal("0.01"),
        "cost_return": Decimal("0.002"),
        "net_return": Decimal("0.008"),
        "success_threshold": Decimal("0.001"),
        "cost_complete": True,
        "label": 1,
        "label_end_at": EXIT_AT,
        "outcome_refs": refs,
        "source_data_version": SOURCE_VERSION,
    }
    record.update(overrides)
    return record


def test_persisted_label_is_recomputed_and_source_refs_are_revalidated() -> None:
    import aat_ml.meta_training_dataset
    import pytest

    outcome = aat_ml.meta_training_dataset._validate_persisted_label(
        _record(),
        policy=POLICY,
        as_of=AS_OF,
        instrument_id="instrument-1",
        venue="forexer",
    )
    assert outcome.label == 1
    assert outcome.net_return == Decimal("0.008")


def test_persisted_label_rejects_policy_outcome_or_provenance_tampering() -> None:
    import pytest
    import aat_ml.meta_training_dataset

    cases = [
        ({"policy_sha256": "0" * 64}, "policy hash"),
        ({"label": 0}, "does not match the recomputed"),
        ({"net_return": Decimal("0.009")}, "net_return"),
        ({"source_data_version": "different-version"}, "provenance failed"),
        ({"cost_complete": False}, "complete fee-adjusted"),
        ({"label_end_at": ENTRY_AT}, "label_end_at"),
    ]
    for overrides, match in cases:
        with pytest.raises(aat_ml.meta_training_dataset.MetaTrainingDatasetError, match=match):
            aat_ml.meta_training_dataset._validate_persisted_label(
                _record(**overrides),
                policy=POLICY,
                as_of=AS_OF,
                instrument_id="instrument-1",
                venue="forexer",
            )


def test_dataset_loader_returns_only_trusted_ordered_examples(monkeypatch: Any) -> None:
    import aat_ml.meta_training_dataset
    import pytest

    record = {
        **_record(),
        "label_id": "label-1",
        "row_id": "row-1",
        "instrument_id": "instrument-1",
        "instrument": "EURUSD",
        "asset_class": "forex",
        "timeframe": "1h",
        "as_of": AS_OF,
        "venue": "forexer",
    }
    engine = MagicMock()
    connection = MagicMock()
    engine.connect.return_value.__enter__.return_value = connection
    connection.execute.return_value.mappings.return_value.all.return_value = [record]

    feature = MetaFeatureRow(
        base_predictions={"technical": 1.0, "direction": 0.5, "regime": 0.2},
        base_confidences={"technical": 0.8, "direction": 0.7, "regime": 0.6},
        timestamp=AS_OF,
        instrument="EURUSD",
        asset_class="forex",
        timeframe="1h",
    )
    evidence = OOFRowEvidence(
        fold_id="fold-1",
        source_run_id="run-1",
        model_refs={"direction": "direction:v1", "regime": "regime:v1"},
        model_artifact_sha256={"direction": "a" * 64, "regime": "b" * 64},
        agent_message_sha256={"technical": "c" * 64},
        trained_until={
            "direction": AS_OF - timedelta(days=2),
            "regime": AS_OF - timedelta(days=2),
        },
        prediction_as_of={"technical": AS_OF, "direction": AS_OF, "regime": AS_OF},
        prediction_generated_at={"technical": AS_OF, "direction": AS_OF, "regime": AS_OF},
    )
    monkeypatch.setattr(
        "aat_ml.meta_training_dataset.assemble_trusted_meta_training_example",
        lambda _engine, *, row_id: SimpleNamespace(
            row_id=row_id,
            as_of=AS_OF,
            feature_row=feature,
            oof_evidence=evidence,
        ),
    )

    import aat_ml.meta_training_dataset

    dataset = aat_ml.meta_training_dataset.load_trusted_meta_training_dataset(
        engine,
        policy=POLICY,
        instrument_id="instrument-1",
        timeframe="1h",
    )
    assert dataset.labels == [1]
    assert dataset.oof_flags == [True]
    assert dataset.rows[0].label_end_at == EXIT_AT
    assert dataset.row_ids == ["row-1"]
    assert dataset.label_ids == ["label-1"]
    assert dataset.instrument == "EURUSD"
    assert dataset.policy_sha256 == POLICY.sha256
