"""Chronological and leakage-safe tests for the meta learner."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from aat_core.config.constants import AgentName, AgentStatus
from aat_core.contracts.agent import AgentMessage, InputRefs
from aat_ml.meta_features import MetaMarketContext, assemble_meta_feature_row
from aat_ml.meta_inference import predict_meta_advisory
from aat_ml.meta_model import MetaFeatureRow, MetaLearner, MetaLearnerConfig, OOFRowEvidence
from aat_ml.meta_training_data import MetaTrainingDataError, validate_meta_source_refs
from aat_ml.registry import ModelRecord


def _rows(n: int = 250) -> tuple[list[MetaFeatureRow], list[int]]:
    start = datetime(2026, 1, 1, tzinfo=UTC)
    rows: list[MetaFeatureRow] = []
    labels: list[int] = []
    for i in range(n):
        ts = start + timedelta(hours=i * 2)
        label = i % 2
        signal = 0.8 if label else 0.2
        rows.append(
            MetaFeatureRow(
                base_predictions={"technical": signal, "regime": 0.6, "direction": signal},
                base_confidences={"technical": 0.8, "regime": 0.7, "direction": 0.75},
                timestamp=ts,
                label_end_at=ts + timedelta(hours=1),
                volatility=0.01,
                liquidity=0.5,
                spread=0.0001,
                transaction_cost=0.0002,
                regime="bull",
            )
        )
        labels.append(label)
    return rows, labels


def _oof_evidence(rows: list[MetaFeatureRow]) -> list[OOFRowEvidence]:
    evidence: list[OOFRowEvidence] = []
    for index, row in enumerate(rows):
        assert row.timestamp is not None
        trained_until = row.timestamp - timedelta(days=30)
        evidence.append(
            OOFRowEvidence(
                fold_id=f"fold-{index // 25}",
                source_run_id=f"oof-run-{index}",
                model_refs={name: f"model:{name}:v1" for name in row.base_predictions if name != "technical"},
                model_artifact_sha256={
                    name: "a" * 64 for name in row.base_predictions if name != "technical"
                },
                agent_message_sha256={"technical": "b" * 64},
                trained_until={name: trained_until for name in row.base_predictions if name != "technical"},
                prediction_as_of={name: row.timestamp for name in row.base_predictions},
                prediction_generated_at={name: row.timestamp for name in row.base_predictions},
            )
        )
    return evidence


def test_meta_learner_uses_chronological_calibration_and_untouched_test() -> None:
    rows, labels = _rows()
    learner = MetaLearner(MetaLearnerConfig(min_samples=200, min_calibration_samples=30, min_test_samples=30))
    metrics = learner.train(rows, labels, [True] * len(rows), oof_evidence=_oof_evidence(rows))
    assert learner.is_trained
    assert metrics["n_train"] + metrics["n_calibration"] + metrics["n_test"] == len(rows)
    assert metrics["n_calibration"] >= 30
    assert metrics["n_test"] >= 30
    assert metrics["oof_rows"] == len(rows)
    assert metrics["training_data_start"] == rows[0].timestamp.isoformat()
    assert metrics["training_data_end"] < metrics["training_label_end"]
    assert "brier_skill_score" in metrics
    assert "log_loss" in metrics
    assert "expected_calibration_error" in metrics
    output = learner.predict(rows[-1])
    assert 0.0 <= output.probability_success <= 1.0
    assert output.as_of == rows[-1].timestamp.isoformat()


def test_meta_learner_honors_explicit_walk_forward_partition_sizes() -> None:
    rows, labels = _rows()
    learner = MetaLearner(
        MetaLearnerConfig(
            min_samples=200,
            min_calibration_samples=30,
            min_test_samples=30,
        )
    )
    metrics = learner.train(
        rows,
        labels,
        [True] * len(rows),
        oof_evidence=_oof_evidence(rows),
        split_sizes=(130, 60, 60),
    )

    assert metrics["n_train"] == 130
    assert metrics["n_calibration"] == 60
    assert metrics["n_test"] == 60
    assert metrics["split_boundaries"]["train_end"] == rows[129].timestamp.isoformat()
    assert metrics["split_boundaries"]["test_start"] == rows[190].timestamp.isoformat()


def test_meta_learner_rejects_missing_oof_flags() -> None:
    rows, labels = _rows()
    learner = MetaLearner()
    with pytest.raises(ValueError, match="oof_flags are required"):
        learner.train(rows, labels)


def test_meta_learner_rejects_in_sample_base_predictions() -> None:
    rows, labels = _rows()
    learner = MetaLearner()
    flags = [True] * len(rows)
    flags[10] = False
    with pytest.raises(ValueError, match="out-of-fold"):
        learner.train(rows, labels, flags)


def test_meta_learner_rejects_unordered_or_naive_timestamps() -> None:
    rows, labels = _rows()
    rows[20] = MetaFeatureRow(
        base_predictions={"technical": 0.5, "direction": 0.5},
        timestamp=rows[19].timestamp,
        label_end_at=rows[19].timestamp + timedelta(hours=1),
    )
    with pytest.raises(ValueError, match="strictly ordered"):
        MetaLearner().train(rows, labels, [True] * len(rows), oof_evidence=_oof_evidence(rows))


def test_meta_learner_rejects_overlapping_forward_labels_at_split_boundary() -> None:
    rows, labels = _rows()
    boundary = int(len(rows) * 0.6)
    row = rows[boundary - 1]
    rows[boundary - 1] = MetaFeatureRow(
        base_predictions=row.base_predictions,
        base_confidences=row.base_confidences,
        timestamp=row.timestamp,
        label_end_at=rows[boundary].timestamp + timedelta(minutes=1),
        volatility=row.volatility,
    )
    with pytest.raises(ValueError, match="overlap the calibration"):
        MetaLearner().train(rows, labels, [True] * len(rows), oof_evidence=_oof_evidence(rows))


def test_meta_learner_rejects_labels_ending_exactly_at_split_boundaries() -> None:
    rows, labels = _rows()
    calibration_boundary = int(len(rows) * 0.6)
    row = rows[calibration_boundary - 1]
    rows[calibration_boundary - 1] = replace(
        row,
        label_end_at=rows[calibration_boundary].timestamp,
    )
    with pytest.raises(ValueError, match="overlap the calibration"):
        MetaLearner().train(rows, labels, [True] * len(rows), oof_evidence=_oof_evidence(rows))

    rows, labels = _rows()
    test_boundary = int(len(rows) * 0.8)
    row = rows[test_boundary - 1]
    rows[test_boundary - 1] = replace(
        row,
        label_end_at=rows[test_boundary].timestamp,
    )
    with pytest.raises(ValueError, match="overlap the test"):
        MetaLearner().train(rows, labels, [True] * len(rows), oof_evidence=_oof_evidence(rows))


def test_meta_learner_checks_all_training_label_horizons_at_split_boundary() -> None:
    rows, labels = _rows()
    boundary = int(len(rows) * 0.6)
    row = rows[boundary - 2]
    rows[boundary - 2] = MetaFeatureRow(
        base_predictions=row.base_predictions,
        base_confidences=row.base_confidences,
        timestamp=row.timestamp,
        label_end_at=rows[boundary].timestamp + timedelta(minutes=1),
        volatility=row.volatility,
    )
    with pytest.raises(ValueError, match="overlap the calibration"):
        MetaLearner().train(rows, labels, [True] * len(rows), oof_evidence=_oof_evidence(rows))


def test_meta_learner_rejects_non_finite_features_and_non_binary_labels() -> None:
    rows, labels = _rows()
    bad = list(rows)
    row = bad[0]
    bad[0] = MetaFeatureRow(
        base_predictions={"technical": float("nan"), "regime": 0.6, "direction": 0.5},
        base_confidences={"technical": 0.8, "regime": 0.7, "direction": 0.75},
        timestamp=row.timestamp,
        label_end_at=row.label_end_at,
        liquidity=0.5,
        spread=0.0001,
        transaction_cost=0.0002,
        regime="bull",
    )
    with pytest.raises(ValueError, match="finite"):
        MetaLearner().train(bad, labels, [True] * len(bad), oof_evidence=_oof_evidence(bad))
    with pytest.raises(ValueError, match="binary"):
        MetaLearner().train(rows, [2, *labels[1:]], [True] * len(rows), oof_evidence=_oof_evidence(rows))


def test_meta_learner_artifact_round_trip_preserves_predictions() -> None:
    rows, labels = _rows()
    learner = MetaLearner(MetaLearnerConfig(min_samples=200, min_calibration_samples=30, min_test_samples=30))
    learner.train(rows, labels, [True] * len(rows), oof_evidence=_oof_evidence(rows))
    expected = learner.predict(rows[-1])

    restored = MetaLearner.from_bytes(learner.to_bytes())
    actual = restored.predict(rows[-1])

    assert restored.is_trained
    assert restored.model_ref == learner.model_ref
    assert actual.probability_success == pytest.approx(expected.probability_success, abs=1e-9)
    assert actual.expected_value == pytest.approx(expected.expected_value, abs=1e-9)
    assert actual.opportunity_score == pytest.approx(expected.opportunity_score, abs=1e-9)


def test_meta_learner_artifact_rejects_invalid_or_unsupported_payloads() -> None:
    with pytest.raises(RuntimeError, match="untrained"):
        MetaLearner().to_bytes()
    with pytest.raises(ValueError, match="invalid meta learner artifact JSON"):
        MetaLearner.from_bytes(b"not-json")
    with pytest.raises(ValueError, match="unsupported meta learner artifact version"):
        MetaLearner.from_bytes(b'{"format":"aat-meta-learner","version":2}')


def test_meta_learner_encodes_missing_liquidity_and_cost_with_availability_flags() -> None:
    rows, _ = _rows(1)
    row = rows[0]
    feature_names = MetaLearnerConfig().feature_names
    missing_liquidity = MetaFeatureRow(
        base_predictions=row.base_predictions,
        base_confidences=row.base_confidences,
        liquidity=None,
        spread=row.spread,
        transaction_cost=row.transaction_cost,
        regime=row.regime,
    )
    liquidity_vector = missing_liquidity.to_vector(feature_names)
    assert liquidity_vector[feature_names.index("liquidity")] == 0.0
    assert liquidity_vector[feature_names.index("liquidity_available")] == 0.0

    missing_cost = MetaFeatureRow(
        base_predictions=row.base_predictions,
        base_confidences=row.base_confidences,
        liquidity=row.liquidity,
        spread=None,
        transaction_cost=row.transaction_cost,
        regime=row.regime,
    )
    cost_vector = missing_cost.to_vector(feature_names)
    assert cost_vector[feature_names.index("spread")] == 0.0
    assert cost_vector[feature_names.index("spread_available")] == 0.0


def _agent_message(
    agent: AgentName, payload: dict[str, object], *, as_of: datetime | None = None
) -> AgentMessage:
    timestamp = as_of or datetime(2026, 12, 31, 10, 0, tzinfo=UTC)
    return AgentMessage(
        message_id=uuid4(),
        graph_run_id=uuid4(),
        agent=agent,
        agent_version="test",
        as_of=timestamp,
        status=AgentStatus.OK,
        input_refs=InputRefs(as_of=timestamp),
        confidence=0.8,
        horizon="intraday",
        payload=payload,
        evidence=[],
        created_at=timestamp,
    )


def _meta_agent_messages() -> list[AgentMessage]:
    timestamp = datetime(2026, 12, 31, 10, 0, tzinfo=UTC)
    graph_id = uuid4()
    messages = [
        _agent_message(
            AgentName.TECHNICAL,
            {"trend_direction": "up"},
            as_of=timestamp,
        ),
        _agent_message(
            AgentName.MARKET_REGIME,
            {
                "regime": "bull",
                "regime_probabilities": {
                    "bull": 0.6,
                    "bear": 0.1,
                    "sideways": 0.2,
                    "high_volatility": 0.05,
                    "low_volatility": 0.05,
                },
            },
            as_of=timestamp,
        ),
        _agent_message(
            AgentName.DIRECTION_MODEL,
            {
                "direction": "up",
                "probability_up": 0.7,
                "probability_down": 0.1,
                "probability_flat": 0.2,
            },
            as_of=timestamp,
        ),
    ]
    return [message.model_copy(update={"graph_run_id": graph_id}) for message in messages]


def _market_context() -> MetaMarketContext:
    return MetaMarketContext(
        instrument="EUR-USD",
        instrument_id="instrument-eurusd",
        asset_class="forex",
        timeframe="1h",
        volatility=0.004,
        liquidity=0.7,
        spread=0.00008,
        transaction_cost=0.00012,
    )


def test_canonical_meta_feature_assembler_matches_model_contract() -> None:
    row = assemble_meta_feature_row(_meta_agent_messages(), market=_market_context())
    vector = row.to_vector(MetaLearnerConfig().feature_names)
    assert len(vector) == len(MetaLearnerConfig().feature_names)
    assert row.base_predictions == {"technical": 1.0, "regime": 0.5, "direction": 0.6}
    assert row.regime == "bull"
    assert row.liquidity == 0.7
    assert row.spread == pytest.approx(0.00008)
    assert row.transaction_cost == pytest.approx(0.00012)
    assert row.timestamp == datetime(2026, 12, 31, 10, 0, tzinfo=UTC)


def test_canonical_meta_feature_assembler_rejects_mixed_graph_runs() -> None:
    messages = _meta_agent_messages()
    messages[-1] = messages[-1].model_copy(update={"graph_run_id": uuid4()})
    with pytest.raises(ValueError, match="one graph_run_id"):
        assemble_meta_feature_row(messages, market=_market_context())


def test_canonical_meta_feature_assembler_rejects_missing_agent_or_market_cost() -> None:
    with pytest.raises(ValueError, match="missing required agent messages"):
        assemble_meta_feature_row(_meta_agent_messages()[:-1], market=_market_context())
    invalid_market = MetaMarketContext(
        instrument="EUR-USD",
        instrument_id="instrument-eurusd",
        asset_class="forex",
        timeframe="1h",
        volatility=0.004,
        liquidity=0.7,
        spread=-0.00008,
        transaction_cost=0.00012,
    )
    with pytest.raises(ValueError, match="must be non-negative"):
        assemble_meta_feature_row(_meta_agent_messages(), market=invalid_market)


def test_canonical_meta_feature_assembler_rejects_non_point_in_time_messages() -> None:
    messages = _meta_agent_messages()
    messages[-1] = messages[-1].model_copy(update={"as_of": datetime(2026, 12, 31, 10, 1, tzinfo=UTC)})
    with pytest.raises(ValueError, match="one as_of timestamp"):
        assemble_meta_feature_row(messages, market=_market_context())


def test_meta_inference_is_scoped_and_advisory_only() -> None:
    rows, labels = _rows()
    learner = MetaLearner(MetaLearnerConfig(min_samples=200, min_calibration_samples=30, min_test_samples=30))
    learner.train(rows, labels, [True] * len(rows), oof_evidence=_oof_evidence(rows))
    market = _market_context()
    record = ModelRecord(
        model_id="candidate-1",
        name="meta_learner",
        version=1,
        purpose="meta_prediction",
        model_ref=learner.model_ref,
        trained_at=datetime(2026, 12, 31, 9, 0, tzinfo=UTC),
        training_data_start=None,
        training_data_end=None,
        training_label_end=None,
        instrument_id=market.instrument_id,
        timeframe=market.timeframe,
        params={},
        active=False,
    )

    output = predict_meta_advisory(
        record=record,
        learner=learner,
        messages=_meta_agent_messages(),
        market=market,
    )
    assert output.model_ref == learner.model_ref
    assert output.as_of == datetime(2026, 12, 31, 10, 0, tzinfo=UTC).isoformat()

    wrong_scope = replace(record, instrument_id="another-instrument")
    with pytest.raises(ValueError, match="scope does not match"):
        predict_meta_advisory(
            record=wrong_scope,
            learner=learner,
            messages=_meta_agent_messages(),
            market=market,
        )


def _meta_source_refs(
    *,
    observed_at: datetime | None = None,
    received_at: datetime | None = None,
) -> dict[str, dict[str, object]]:
    timestamp = datetime(2026, 12, 31, 10, 0, tzinfo=UTC)
    observed = observed_at or timestamp - timedelta(minutes=1)
    received = received_at or timestamp
    market = _market_context()
    return {
        "volatility": {
            "source": "stored_bars",
            "observation_id": "bars:eurusd:1h:2026-12-31T09:00:00Z",
            "venue": "Forexer",
            "instrument_id": market.instrument_id,
            "unit": "fractional_return",
            "value": market.volatility,
            "observed_at": observed,
            "received_at": received,
        },
        "liquidity": {
            "source": "stored_quote_depth",
            "observation_id": "depth:eurusd:2026-12-31T09:59:00Z",
            "venue": "Forexer",
            "instrument_id": market.instrument_id,
            "unit": "normalized_score_0_1",
            "value": market.liquidity,
            "observed_at": observed,
            "received_at": received,
        },
        "spread": {
            "source": "market_data.spreads",
            "observation_id": "spread:eurusd:2026-12-31T09:59:00Z",
            "venue": "Forexer",
            "instrument_id": market.instrument_id,
            "unit": "fractional_return",
            "value": market.spread,
            "observed_at": observed,
            "received_at": received,
        },
        "transaction_cost": {
            "source": "broker_cost_schedule",
            "observation_id": "costs:eurusd:2026-12-31",
            "venue": "Forexer",
            "instrument_id": market.instrument_id,
            "unit": "fractional_return",
            "value": market.transaction_cost,
            "observed_at": observed,
            "received_at": received,
        },
    }


def test_meta_source_references_bind_values_units_and_point_in_time_lineage() -> None:
    market = _market_context()
    timestamp = datetime(2026, 12, 31, 10, 0, tzinfo=UTC)
    validate_meta_source_refs(_meta_source_refs(), market=market, as_of=timestamp)


def test_meta_source_references_reject_future_observations_and_receipts() -> None:
    market = _market_context()
    timestamp = datetime(2026, 12, 31, 10, 0, tzinfo=UTC)
    future = timestamp + timedelta(seconds=1)
    with pytest.raises(MetaTrainingDataError, match="future information"):
        validate_meta_source_refs(
            _meta_source_refs(observed_at=future, received_at=future),
            market=market,
            as_of=timestamp,
        )


def test_meta_source_references_reject_wrong_unit_or_unbound_value() -> None:
    market = _market_context()
    timestamp = datetime(2026, 12, 31, 10, 0, tzinfo=UTC)
    wrong_unit = _meta_source_refs()
    wrong_unit["spread"]["unit"] = "basis_points"
    with pytest.raises(MetaTrainingDataError, match="source unit"):
        validate_meta_source_refs(wrong_unit, market=market, as_of=timestamp)

    wrong_value = _meta_source_refs()
    wrong_value["transaction_cost"]["value"] = 0.0
    with pytest.raises(MetaTrainingDataError, match="does not match market context"):
        validate_meta_source_refs(wrong_value, market=market, as_of=timestamp)


def test_meta_source_references_reject_incomplete_or_cross_instrument_lineage() -> None:
    market = _market_context()
    timestamp = datetime(2026, 12, 31, 10, 0, tzinfo=UTC)
    incomplete = _meta_source_refs()
    del incomplete["liquidity"]["observation_id"]
    with pytest.raises(MetaTrainingDataError, match="observation_id"):
        validate_meta_source_refs(incomplete, market=market, as_of=timestamp)

    wrong_instrument = _meta_source_refs()
    wrong_instrument["spread"]["instrument_id"] = "another-instrument"
    with pytest.raises(MetaTrainingDataError, match="instrument"):
        validate_meta_source_refs(wrong_instrument, market=market, as_of=timestamp)


def test_meta_learner_rejects_mixed_instrument_or_timeframe_rows() -> None:
    rows, labels = _rows()
    rows[120] = replace(rows[120], instrument="GBP-USD")
    with pytest.raises(ValueError, match="share one instrument"):
        MetaLearner().train(rows, labels, [True] * len(rows), oof_evidence=_oof_evidence(rows))


def test_meta_learner_rejects_non_boolean_oof_flags() -> None:
    rows, labels = _rows()
    flags: list[bool] = [True] * len(rows)
    flags[0] = 1  # type: ignore[assignment]
    with pytest.raises(ValueError, match="oof_flag must be a boolean"):
        MetaLearner().train(rows, labels, flags)


def test_meta_learner_rejects_float_labels_even_when_numerically_binary() -> None:
    rows, labels = _rows()
    labels[0] = 1.0  # type: ignore[assignment]
    with pytest.raises(ValueError, match="binary integers"):
        MetaLearner().train(rows, labels, [True] * len(rows), oof_evidence=_oof_evidence(rows))


def test_meta_learner_rejects_boolean_oof_claim_without_temporal_evidence() -> None:
    rows, labels = _rows()
    with pytest.raises(ValueError, match="boolean flags alone are not proof"):
        MetaLearner().train(rows, labels, [True] * len(rows))


def test_meta_learner_rejects_oof_model_trained_after_decision_time() -> None:
    rows, labels = _rows()
    evidence = _oof_evidence(rows)
    first = evidence[0]
    future = rows[0].timestamp + timedelta(seconds=1)
    evidence[0] = replace(
        first,
        trained_until={name: future for name in first.model_refs},
    )
    with pytest.raises(ValueError, match="future or same-time"):
        MetaLearner().train(rows, labels, [True] * len(rows), oof_evidence=evidence)


def test_meta_learner_accepts_retrospective_oof_generation_with_historical_as_of() -> None:
    rows, _ = _rows(2)
    evidence = _oof_evidence(rows)
    first = evidence[0]
    generated_later = rows[0].timestamp + timedelta(days=365)
    evidence[0] = replace(
        first,
        prediction_generated_at={name: generated_later for name in rows[0].base_predictions},
    )

    MetaLearner().validate_oof(rows, [True] * len(rows), evidence)


def test_meta_learner_rejects_oof_prediction_for_a_different_decision_timestamp() -> None:
    rows, _ = _rows(2)
    evidence = _oof_evidence(rows)
    first = evidence[0]
    wrong_as_of = rows[0].timestamp - timedelta(seconds=1)
    evidence[0] = replace(
        first,
        prediction_as_of={name: wrong_as_of for name in rows[0].base_predictions},
    )

    with pytest.raises(ValueError, match="not generated for the decision timestamp"):
        MetaLearner().validate_oof(rows, [True] * len(rows), evidence)


def test_meta_learner_rejects_missing_or_malformed_oof_artifact_hash() -> None:
    rows, labels = _rows()
    evidence = _oof_evidence(rows)
    first = evidence[0]
    evidence[0] = replace(first, agent_message_sha256={})
    with pytest.raises(ValueError, match="cover every base prediction"):
        MetaLearner().train(rows, labels, [True] * len(rows), oof_evidence=evidence)

    evidence = _oof_evidence(rows)
    first = evidence[0]
    evidence[0] = replace(
        first,
        model_artifact_sha256={
            **first.model_artifact_sha256,
            "direction": "z" * 64,
        },
    )
    with pytest.raises(ValueError, match="lowercase SHA-256"):
        MetaLearner().train(rows, labels, [True] * len(rows), oof_evidence=evidence)


def test_meta_learner_rejects_oof_evidence_missing_a_base_model() -> None:
    rows, labels = _rows()
    evidence = _oof_evidence(rows)
    first = evidence[0]
    evidence[0] = replace(first, model_refs={"technical": "model:technical:v1"})
    with pytest.raises(ValueError, match="cover every base prediction"):
        MetaLearner().train(rows, labels, [True] * len(rows), oof_evidence=evidence)
