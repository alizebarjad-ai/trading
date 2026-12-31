"""Integration tests: model registry and evaluation store in PostgreSQL.

Needs a real PostgreSQL: AAT_TEST_DATABASE_URL=postgresql+psycopg://aat:aat@localhost:5432/aat_test
"""

from __future__ import annotations

import json
import math
import os
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from aat_core.config.constants import AgentName, AgentStatus
from aat_core.contracts.agent import AgentMessage, EvidenceRef, InputRefs
from aat_core.db.session import make_engine
from aat_data.canonical import Bar
from aat_ml.direction import (
    labelled_frame,
    predict_direction,
    predict_direction_fold,
    train_direction_fold_model,
    train_direction_model,
)
from aat_ml.fold_data import prepare_direction_fold_data, prepare_regime_fold_data
from aat_ml.meta_features import MetaMarketContext
from aat_ml.meta_labels import MetaOutcomePolicy, persist_meta_training_label
from aat_ml.meta_model import MetaFeatureRow, MetaLearner, MetaLearnerConfig, OOFRowEvidence
from aat_ml.meta_training_data import persist_meta_training_snapshot
from aat_ml.meta_training_dataset import load_trusted_meta_training_dataset
from aat_ml.oof import WalkForwardFold, build_walk_forward_folds
from aat_ml.oof_persistence import (
    load_oof_predictions,
    save_oof_prediction,
    save_oof_prediction_batch,
)
from aat_ml.oof_runner import run_technical_oof
from aat_ml.regime import (
    predict_regime,
    predict_regime_fold,
    train_regime_fold_model,
    train_regime_hmm,
)
from aat_ml.registry import (
    ModelStore,
    activate_model,
    latest_evaluation,
    load_active_model,
    load_meta_learner_candidate,
    load_oof_fold_model,
    save_evaluation,
    save_meta_learner_candidate,
    save_model,
    save_oof_fold_model,
)
from aat_ml.train import train_symbol
from aat_ml.trusted_meta_evidence import assemble_trusted_meta_training_example
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, text

TEST_DB_URL = os.environ.get("AAT_TEST_DATABASE_URL")

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not TEST_DB_URL, reason="AAT_TEST_DATABASE_URL is not set"),
]

BTC_ID = "0194a0b1-0000-7000-8000-000000000001"
END = datetime(2026, 11, 1, 0, 0, tzinfo=UTC)


@pytest.fixture(scope="module")
def engine() -> Iterator[Engine]:
    assert TEST_DB_URL is not None
    os.environ["AAT_MIGRATION_DATABASE_URL"] = TEST_DB_URL
    command.upgrade(Config("infra/migrations/alembic.ini"), "head")
    eng = make_engine(TEST_DB_URL)
    with eng.begin() as conn:
        conn.execute(text("TRUNCATE TABLE ml.meta_training_labels"))
        conn.execute(text("TRUNCATE TABLE ml.oof_prediction_batches"))
        conn.execute(text("DELETE FROM ml.evaluations"))
        conn.execute(text("DELETE FROM ml.models"))
    yield eng
    with eng.begin() as conn:
        conn.execute(text("TRUNCATE TABLE ml.meta_training_labels"))
        conn.execute(text("TRUNCATE TABLE ml.oof_prediction_batches"))
        conn.execute(text("DELETE FROM ml.evaluations"))
        conn.execute(text("DELETE FROM ml.models"))
    eng.dispose()


def _bars(n: int = 600) -> list[Bar]:
    returns = [0.001]
    for i in range(n):
        returns.append(-0.6 * returns[-1] + 0.002 * math.sin(i * 1.7) + 0.001 * math.cos(i * 0.9))
    prices = [100.0]
    for r in returns:
        prices.append(prices[-1] * (1.0 + r))
    start = END - timedelta(hours=n)
    out: list[Bar] = []
    for i in range(n):
        prev, cur = prices[i], prices[i + 1]
        out.append(
            Bar(
                ts=start + timedelta(hours=i + 1),
                open=Decimal(str(round(prev, 6))),
                high=Decimal(str(round(max(prev, cur) + 0.1, 6))),
                low=Decimal(str(round(min(prev, cur) - 0.1, 6))),
                close=Decimal(str(round(cur, 6))),
                volume=Decimal("1000"),
            )
        )
    return out


def test_save_load_versions_and_evaluation_roundtrip(engine: Engine) -> None:
    bars = _bars()
    hmm = train_regime_hmm(bars)
    first = save_model(
        engine,
        name="regime_hmm",
        purpose="market_regime",
        model_ref=hmm.model_ref,
        artifact=hmm.model_bytes,
        params=hmm.params,
        instrument_id=BTC_ID,
        timeframe="1d",
        training_data_start=hmm.training_data_start,
        training_data_end=hmm.training_data_end,
        training_label_end=hmm.training_data_end,
    )
    second = save_model(
        engine,
        name="regime_hmm",
        purpose="market_regime",
        model_ref=hmm.model_ref + ":v2",
        artifact=hmm.model_bytes,
        params=hmm.params,
        instrument_id=BTC_ID,
        timeframe="1d",
    )
    assert first.version == 1 and second.version == 2
    assert first.training_data_start == hmm.training_data_start
    assert first.training_data_end == hmm.training_data_end
    assert first.training_label_end == hmm.training_data_end
    activate_model(
        engine,
        model_id=second.model_id,
        metrics={"n_obs": hmm.n_obs, "state_to_regime": hmm.params["state_to_regime"]},
    )
    loaded = load_active_model(engine, name="regime_hmm", instrument_id=BTC_ID, timeframe="1d")
    assert loaded is not None
    record, artifact = loaded
    assert record.model_id == second.model_id
    assert record.active is True and record.model_ref.endswith(":v2")
    assert artifact == hmm.model_bytes
    # the old version is deactivated but still stored
    with engine.connect() as conn:
        old_active = conn.execute(
            text("SELECT active FROM ml.models WHERE model_id = :id"), {"id": first.model_id}
        ).scalar_one()
    assert old_active is False
    # the stored artifact is still usable for prediction
    _regime, probs = predict_regime(artifact, bars)
    assert abs(sum(probs.values()) - 1.0) < 1e-6

    # a global (instrument-less) model is used as fallback for other instruments
    glob = save_model(
        engine,
        name="regime_hmm",
        purpose="market_regime",
        model_ref="hmm:global",
        artifact=hmm.model_bytes,
        timeframe="1d",
    )
    activate_model(
        engine,
        model_id=glob.model_id,
        metrics={"n_obs": hmm.n_obs, "state_to_regime": hmm.params["state_to_regime"]},
    )
    fallback = ModelStore(engine).get_active("regime_hmm", "0194a0b1-0000-7000-8000-000000000101", "1d")
    assert fallback is not None and fallback[0].model_id == glob.model_id
    # instrument-specific still wins for BTC
    assert ModelStore(engine).get_active("regime_hmm", BTC_ID, "1d")[0].model_id == second.model_id  # type: ignore[index]

    # direction model + evaluation
    direction = train_direction_model(bars)
    rec = save_model(
        engine,
        name="direction_lgbm",
        purpose="direction",
        model_ref=direction.model_ref,
        artifact=direction.model_bytes,
        params=direction.params,
        instrument_id=BTC_ID,
        timeframe="1d",
        training_data_start=direction.training_data_start,
        training_data_end=direction.training_data_end,
        training_label_end=direction.training_label_end,
    )
    assert rec.training_data_start == direction.training_data_start
    assert rec.training_data_end == direction.training_data_end
    assert rec.training_label_end == direction.training_label_end
    ev_id = save_evaluation(
        engine,
        model_id=rec.model_id,
        metrics=direction.metrics,
        report=direction.report,
        n_train=direction.n_train,
        n_calibration=direction.n_calibration,
        n_test=direction.n_test,
    )
    assert ev_id
    stored = latest_evaluation(engine, model_id=rec.model_id)
    assert stored is not None
    assert stored["metrics"]["brier_calibrated"] == direction.metrics["brier_calibrated"]
    assert stored["report"]["params"]["calibration"] in {"isotonic_per_class", "identity_fallback"}
    cv = stored["report"]["params"]["calibration_cv"]
    if cv["isotonic_selected"]:
        assert cv["calibrated_brier"] <= cv["raw_brier"] + 1e-9
    else:
        # Identity fallback: either already well-calibrated (raw<=0.1) or CV did not improve.
        assert cv["raw_brier"] <= 0.1 or cv["calibrated_brier"] >= cv["raw_brier"] - 1e-9
    assert stored["report"]["params"]["calibration"] == (
        "isotonic_per_class" if cv["isotonic_selected"] else "identity_fallback"
    )
    activate_model(engine, model_id=rec.model_id, metrics=direction.metrics)
    loaded_dir = load_active_model(engine, name="direction_lgbm", instrument_id=BTC_ID, timeframe="1d")
    assert loaded_dir is not None
    d, probs = predict_direction(loaded_dir[1], bars)
    assert abs(sum(probs.values()) - 1.0) < 1e-6
    assert d in ("up", "down", "flat")


def test_oof_fold_model_artifact_roundtrip_is_inactive_and_run_scoped(engine: Engine) -> None:
    run_id = uuid4()
    start = datetime(2026, 10, 1, tzinfo=UTC)
    training_end = start + timedelta(days=10)
    label_end = training_end + timedelta(hours=1)
    prediction_start = label_end + timedelta(hours=1)
    prediction_end = prediction_start + timedelta(days=2)
    fold = WalkForwardFold(
        fold_id="wf-" + "a" * 20,
        train_indices=tuple(range(100)),
        prediction_indices=tuple(range(100, 120)),
        training_data_start=start,
        training_data_end=training_end,
        training_label_end=label_end,
        prediction_start=prediction_start,
        prediction_end=prediction_end,
    )
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO intel.graph_runs "
                "(graph_run_id, instrument_id, timeframe, as_of, status) "
                "VALUES (:id, :instrument_id, :timeframe, :as_of, 'ok')"
            ),
            {
                "id": run_id,
                "instrument_id": BTC_ID,
                "timeframe": "1h",
                "as_of": prediction_start,
            },
        )

    record_id: str | None = None
    try:
        artifact = b"immutable-fold-model-artifact"
        record = save_oof_fold_model(
            engine,
            fold=fold,
            source_run_id=str(run_id),
            model_name="direction_lgbm",
            model_ref="direction:fold-test:v1",
            artifact=artifact,
            instrument_id=BTC_ID,
            timeframe="1h",
            params={"seed": 42},
        )
        record_id = record.model_id
        assert record.active is False
        assert record.purpose == "oof_fold_base_model"
        assert record.training_data_start == fold.training_data_start
        assert record.training_data_end == fold.training_data_end
        assert record.training_label_end == fold.training_label_end

        loaded_record, loaded_artifact, metadata = load_oof_fold_model(
            engine,
            model_id=record.model_id,
        )
        assert loaded_record.model_id == record.model_id
        assert loaded_artifact == artifact
        assert metadata["fold_id"] == fold.fold_id
        assert metadata["source_run_id"] == str(run_id)
        assert metadata["prediction_start"] == prediction_start.isoformat()
        with engine.begin() as conn:
            conn.execute(
                text("UPDATE ml.models SET artifact = :artifact WHERE model_id = :id"),
                {"artifact": b"tampered", "id": record.model_id},
            )
        with pytest.raises(ValueError, match="artifact hash mismatch"):
            load_oof_fold_model(engine, model_id=record.model_id)
    finally:
        with engine.begin() as conn:
            if record_id is not None:
                conn.execute(text("DELETE FROM ml.models WHERE model_id = :id"), {"id": record_id})
            conn.execute(text("DELETE FROM intel.graph_runs WHERE graph_run_id = :id"), {"id": run_id})


def test_oof_prediction_persistence_binds_row_artifact_and_actual_generation_time(engine: Engine) -> None:
    source_run_id = uuid4()
    target_run_id = uuid4()
    row_id: str | None = None
    model_id: str | None = None
    start = datetime(2026, 9, 1, tzinfo=UTC)
    training_end = start + timedelta(days=10)
    label_end = training_end + timedelta(hours=1)
    prediction_start = label_end + timedelta(hours=1)
    prediction_end = prediction_start + timedelta(days=2)
    target_as_of = prediction_end + timedelta(days=1)
    fold = WalkForwardFold(
        fold_id="wf-" + "c" * 20,
        train_indices=tuple(range(100)),
        prediction_indices=tuple(range(100, 120)),
        training_data_start=start,
        training_data_end=training_end,
        training_label_end=label_end,
        prediction_start=prediction_start,
        prediction_end=prediction_end,
    )
    with engine.begin() as conn:
        for run_id, as_of in ((source_run_id, prediction_start), (target_run_id, target_as_of)):
            conn.execute(
                text(
                    "INSERT INTO intel.graph_runs "
                    "(graph_run_id, instrument_id, timeframe, as_of, status) "
                    "VALUES (:id, :instrument_id, :timeframe, :as_of, 'ok')"
                ),
                {"id": run_id, "instrument_id": BTC_ID, "timeframe": "1h", "as_of": as_of},
            )
        row_id = str(
            conn.execute(
                text(
                    """
                    INSERT INTO ml.meta_training_rows (
                      graph_run_id, instrument_id, instrument, asset_class, timeframe, as_of,
                      agent_messages, market_context, feature_row, source_refs, snapshot_sha256
                    ) VALUES (
                      :graph_run_id, :instrument_id, 'BTC-USD', 'crypto', '1h', :as_of,
                      '{}'::jsonb, '{}'::jsonb, '{}'::jsonb, '{}'::jsonb, :digest
                    ) RETURNING row_id
                    """
                ),
                {
                    "graph_run_id": target_run_id,
                    "instrument_id": BTC_ID,
                    "as_of": target_as_of,
                    "digest": "c" * 64,
                },
            ).scalar_one()
        )

    try:
        record = save_oof_fold_model(
            engine,
            fold=fold,
            source_run_id=str(source_run_id),
            model_name="direction",
            model_ref="direction:fold-persistence-test:v1",
            artifact=b"fold-direction-artifact",
            instrument_id=BTC_ID,
            timeframe="1h",
            params={"data_version": "test-data-version"},
        )
        model_id = record.model_id
        generated_at = target_as_of + timedelta(days=2)
        saved = save_oof_prediction(
            engine,
            row_id=row_id,
            model_id=record.model_id,
            model_name="direction",
            predictions={"down": 0.1, "flat": 0.2, "up": 0.7},
            prediction_generated_at=generated_at,
        )
        assert saved.prediction_as_of == target_as_of
        assert saved.prediction_generated_at == generated_at
        assert saved.trained_until == fold.training_label_end

        retry = save_oof_prediction(
            engine,
            row_id=row_id,
            model_id=record.model_id,
            model_name="direction",
            predictions={"down": 0.1, "flat": 0.2, "up": 0.7},
            prediction_generated_at=generated_at + timedelta(days=1),
        )
        assert retry.prediction_id == saved.prediction_id
        assert retry.prediction_generated_at == generated_at

        loaded = load_oof_predictions(engine, row_id=row_id)
        assert len(loaded) == 1
        assert loaded[0].model_artifact_sha256 == saved.model_artifact_sha256
        assert loaded[0].predictions == saved.predictions
        with engine.begin() as conn:
            conn.execute(
                text(
                    "UPDATE ml.oof_predictions SET predictions = CAST(:payload AS jsonb) "
                    "WHERE prediction_id = :id"
                ),
                {
                    "payload": '{"down":0.2,"flat":0.2,"up":0.6}',
                    "id": saved.prediction_id,
                },
            )
        with pytest.raises(ValueError, match="payload hash mismatch"):
            load_oof_predictions(engine, row_id=row_id)
    finally:
        with engine.begin() as conn:
            if row_id is not None:
                conn.execute(text("TRUNCATE TABLE ml.meta_training_labels"))
                conn.execute(text("DELETE FROM ml.oof_predictions WHERE row_id = :id"), {"id": row_id})
                conn.execute(text("DELETE FROM ml.meta_training_rows WHERE row_id = :id"), {"id": row_id})
            if model_id is not None:
                conn.execute(text("DELETE FROM ml.models WHERE model_id = :id"), {"id": model_id})
            conn.execute(
                text("DELETE FROM intel.graph_runs WHERE graph_run_id IN (:source, :target)"),
                {"source": source_run_id, "target": target_run_id},
            )


def test_train_symbol_end_to_end(engine: Engine) -> None:
    """Train from bars stored in the DB and register both models."""
    tf = "30m"  # a timeframe no other test uses
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM market_data.bars WHERE timeframe = :tf"), {"tf": tf})
    bars = _bars(600)
    from aat_data.ingest import RawCapture, ingest_bars

    ingest_bars(
        engine,
        source="test",
        venue="bybit",
        instrument_id=BTC_ID,
        timeframe=tf,
        bars=bars,
        raw_captures=[RawCapture(url="test://ml", body="ml", fetched_at=bars[0].ts)],
        now=bars[-1].ts + timedelta(seconds=1),
    )
    try:
        entry = train_symbol(engine, "BTC-USD", tf, now=END + timedelta(days=1))
    finally:
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM ml.evaluations"))
            conn.execute(text("DELETE FROM ml.models WHERE timeframe = :tf"), {"tf": tf})
            conn.execute(text("DELETE FROM market_data.bars WHERE timeframe = :tf"), {"tf": tf})
    assert entry["bars"] == 600
    assert entry["regime_hmm"]["version"] >= 1
    assert "metrics" in entry["direction_lgbm"]
    m = entry["direction_lgbm"]["metrics"]
    assert m["brier_calibrated"] <= m["brier_raw"] + 1e-9
    assert entry["direction_lgbm"]["evaluation_id"]
    assert entry["venue"] == "bybit"
    assert entry["regime_hmm"]["promotion_status"] == (
        "candidate_pending_walk_forward_and_economic_validation"
    )
    assert entry["direction_lgbm"]["promotion_status"] == (
        "candidate_pending_walk_forward_and_economic_validation"
    )
    with engine.connect() as conn:
        active_count = conn.execute(
            text("SELECT count(*) FROM ml.models WHERE timeframe = :tf AND active = TRUE"),
            {"tf": tf},
        ).scalar_one()
    assert active_count == 0


def test_meta_learner_candidate_registry_roundtrip_stays_inactive(engine: Engine) -> None:
    start = datetime(2026, 1, 1, tzinfo=UTC)
    rows: list[MetaFeatureRow] = []
    labels: list[int] = []
    for index in range(250):
        timestamp = start + timedelta(hours=index * 2)
        label = index % 2
        signal = 0.8 if label else 0.2
        rows.append(
            MetaFeatureRow(
                base_predictions={"technical": signal, "regime": 0.6, "direction": signal},
                base_confidences={"technical": 0.8, "regime": 0.7, "direction": 0.75},
                timestamp=timestamp,
                label_end_at=timestamp + timedelta(hours=1),
                volatility=0.01,
                liquidity=0.5,
                spread=0.0001,
                transaction_cost=0.0002,
                regime="bull",
                instrument="BTC-USD",
                asset_class="crypto",
                timeframe="1h",
            )
        )
        labels.append(label)

    learner = MetaLearner(
        MetaLearnerConfig(
            min_samples=200,
            min_calibration_samples=30,
            min_test_samples=30,
        )
    )
    # This fixture supplies explicit synthetic lineage for the registry roundtrip.
    # It exercises the evidence contract; it is not a production OOF-generation pipeline.
    oof_evidence = [
        OOFRowEvidence(
            fold_id=f"integration-fold-{index // 25}",
            source_run_id=f"integration-run-{index}",
            model_refs={name: f"fixture:{name}:v1" for name in row.base_predictions if name != "technical"},
            model_artifact_sha256={name: "b" * 64 for name in row.base_predictions if name != "technical"},
            agent_message_sha256={"technical": "c" * 64},
            trained_until={
                name: start + timedelta(hours=index * 2) - timedelta(days=30)
                for name in row.base_predictions
                if name != "technical"
            },
            prediction_as_of={name: start + timedelta(hours=index * 2) for name in row.base_predictions},
            prediction_generated_at={
                name: start + timedelta(hours=index * 2) for name in row.base_predictions
            },
        )
        for index, row in enumerate(rows)
    ]
    learner.train(rows, labels, [True] * len(rows), oof_evidence=oof_evidence)
    expected = learner.predict(rows[-1])

    record, evaluation_id = save_meta_learner_candidate(
        engine,
        learner=learner,
        instrument_id=BTC_ID,
        timeframe="1h",
    )
    assert record.name == "meta_learner"
    assert record.purpose == "meta_prediction"
    assert record.active is False
    assert record.training_data_start == datetime.fromisoformat(
        learner.training_metrics["training_data_start"]
    )
    assert record.training_data_end == datetime.fromisoformat(learner.training_metrics["training_data_end"])
    assert record.training_label_end == datetime.fromisoformat(learner.training_metrics["training_label_end"])
    assert evaluation_id

    with pytest.raises(ValueError, match="MetaLearner activation is disabled"):
        activate_model(
            engine,
            model_id=record.model_id,
            metrics={
                "brier_skill_score": 0.5,
                "brier_calibrated": 0.1,
                "brier_raw": 0.2,
                "accuracy_calibrated": 0.8,
                "economic_performance_after_costs": 0.1,
            },
            force=True,
        )

    loaded = load_meta_learner_candidate(engine, model_id=record.model_id)
    assert loaded is not None
    loaded_record, restored = loaded
    actual = restored.predict(rows[-1])
    assert loaded_record.model_ref == learner.model_ref
    assert restored.model_ref == learner.model_ref
    assert actual.probability_success == pytest.approx(expected.probability_success, abs=1e-9)
    assert actual.opportunity_score == pytest.approx(expected.opportunity_score, abs=1e-9)

    active = load_active_model(
        engine,
        name="meta_learner",
        instrument_id=BTC_ID,
        timeframe="1h",
    )
    assert active is None


def test_technical_oof_runner_persists_both_models_and_is_idempotent(engine: Engine) -> None:
    bars = _bars(600)
    frame = labelled_frame(bars)
    timestamps = frame["ts"].to_list()
    label_end_at = [*timestamps[1:], bars[-1].ts]
    plan = build_walk_forward_folds(
        timestamps,
        label_end_at,
        n_splits=2,
        min_train_size=100,
        initial_train_size=200,
        embargo_rows=2,
    )
    source_run_ids = {fold.fold_id: str(uuid4()) for fold in plan.folds}
    generated_at = bars[-1].ts + timedelta(days=2)
    row_ids: list[str] = []
    model_ids: list[str] = []
    source_by_fold = {fold: uuid4() for fold in plan.folds}
    target_run_ids: list[str] = []
    run_ids = [*(str(value) for value in source_by_fold.values())]

    with engine.begin() as conn:
        for fold, run_id in source_by_fold.items():
            source_run_ids[fold.fold_id] = str(run_id)
            conn.execute(
                text(
                    "INSERT INTO intel.graph_runs "
                    "(graph_run_id, instrument_id, timeframe, as_of, status) "
                    "VALUES (:id, :instrument_id, '1h', :as_of, 'ok')"
                ),
                {
                    "id": run_id,
                    "instrument_id": BTC_ID,
                    "as_of": fold.prediction_end + timedelta(hours=1),
                },
            )
        prediction_timestamps = [
            timestamp
            for fold in plan.folds
            for timestamp in (timestamps[index] for index in fold.prediction_indices)
        ]
        for index, as_of in enumerate(prediction_timestamps):
            target_run_id = uuid4()
            target_run_ids.append(str(target_run_id))
            conn.execute(
                text(
                    "INSERT INTO intel.graph_runs "
                    "(graph_run_id, instrument_id, timeframe, as_of, status) "
                    "VALUES (:id, :instrument_id, '1h', :as_of, 'ok')"
                ),
                {
                    "id": target_run_id,
                    "instrument_id": BTC_ID,
                    "as_of": as_of,
                },
            )
            row_id = conn.execute(
                text(
                    """
                    INSERT INTO ml.meta_training_rows (
                      graph_run_id, instrument_id, instrument, asset_class, timeframe, as_of,
                      agent_messages, market_context, feature_row, source_refs, snapshot_sha256
                    ) VALUES (
                      :graph_run_id, :instrument_id, 'BTC-USD', 'crypto', '1h', :as_of,
                      '{}'::jsonb, '{}'::jsonb, '{}'::jsonb, '{}'::jsonb, :digest
                    ) RETURNING row_id
                    """
                ),
                {
                    "graph_run_id": target_run_id,
                    "instrument_id": BTC_ID,
                    "as_of": as_of,
                    "digest": f"{index:064x}",
                },
            ).scalar_one()
            row_ids.append(str(row_id))

    try:
        result = run_technical_oof(
            engine,
            bars=bars,
            fold_plan=plan,
            instrument_id=BTC_ID,
            timeframe="1h",
            source_run_ids=source_run_ids,
            generated_at=generated_at,
        )
        expected_rows = sum(len(fold.prediction_indices) for fold in plan.folds)
        assert result.prediction_count == expected_rows * 2
        assert len(result.folds) == len(plan.folds)
        assert all(fold.prediction_count == len(fold.direction_predictions) * 2 for fold in result.folds)
        assert all(fold.direction_model_id != fold.regime_model_id for fold in result.folds)

        with engine.connect() as conn:
            persisted_count = conn.execute(
                text("SELECT count(*) FROM ml.oof_predictions WHERE row_id = ANY(:row_ids)"),
                {"row_ids": row_ids},
            ).scalar_one()
            model_ids = [
                str(value)
                for value in conn.execute(
                    text(
                        "SELECT model_id FROM ml.models "
                        "WHERE purpose = 'oof_fold_base_model' AND instrument_id = :instrument_id "
                        "AND timeframe = '1h' AND params->'oof_fold'->>'fold_id' = ANY(:fold_ids)"
                    ),
                    {"instrument_id": BTC_ID, "fold_ids": [fold.fold_id for fold in plan.folds]},
                ).scalars()
            ]
        assert persisted_count == expected_rows * 2
        assert len(model_ids) == len(plan.folds) * 2

        retry = run_technical_oof(
            engine,
            bars=bars,
            fold_plan=plan,
            instrument_id=BTC_ID,
            timeframe="1h",
            source_run_ids=source_run_ids,
            generated_at=generated_at + timedelta(days=1),
        )
        assert retry.prediction_count == result.prediction_count
        assert [(fold.direction_model_id, fold.regime_model_id) for fold in retry.folds] == [
            (fold.direction_model_id, fold.regime_model_id) for fold in result.folds
        ]
    finally:
        with engine.connect() as conn:
            orphaned_model_ids = [
                str(value)
                for value in conn.execute(
                    text(
                        "SELECT model_id FROM ml.models "
                        "WHERE purpose = 'oof_fold_base_model' AND instrument_id = :instrument_id "
                        "AND timeframe = '1h' AND params->'oof_fold'->>'fold_id' = ANY(:fold_ids) "
                        "AND params->'oof_fold'->>'source_run_id' = ANY(:source_run_ids)"
                    ),
                    {
                        "instrument_id": BTC_ID,
                        "fold_ids": [fold.fold_id for fold in plan.folds],
                        "source_run_ids": list(source_run_ids.values()),
                    },
                ).scalars()
            ]
        with engine.begin() as conn:
            if row_ids:
                conn.execute(
                    text("DELETE FROM ml.oof_predictions WHERE row_id = ANY(:row_ids)"),
                    {"row_ids": row_ids},
                )
                conn.execute(
                    text("DELETE FROM ml.meta_training_rows WHERE row_id = ANY(:row_ids)"),
                    {"row_ids": row_ids},
                )
            conn.execute(text("TRUNCATE TABLE ml.oof_prediction_batches"))
            cleanup_model_ids = sorted(set(model_ids).union(orphaned_model_ids))
            if cleanup_model_ids:
                conn.execute(
                    text("DELETE FROM ml.models WHERE model_id = ANY(:model_ids)"),
                    {"model_ids": cleanup_model_ids},
                )
            conn.execute(
                text("DELETE FROM intel.graph_runs WHERE graph_run_id = ANY(:run_ids)"),
                {"run_ids": [*run_ids, *target_run_ids]},
            )


def test_trusted_meta_evidence_resolves_persisted_messages_and_oof_artifacts(engine: Engine) -> None:
    bars = _bars(600)
    frame = labelled_frame(bars)
    timestamps = frame["ts"].to_list()
    label_end_at = [*timestamps[1:], bars[-1].ts]
    plan = build_walk_forward_folds(
        timestamps,
        label_end_at,
        n_splits=2,
        min_train_size=100,
        initial_train_size=200,
        embargo_rows=2,
    )
    fold = plan.folds[0]
    as_of = fold.prediction_start
    prediction_generated_at = fold.prediction_end + timedelta(days=2)
    source_run_id = uuid4()
    graph_run_id = uuid4()
    market = MetaMarketContext(
        instrument="BTC-USD",
        instrument_id=BTC_ID,
        asset_class="crypto",
        timeframe="1h",
        volatility=0.01,
        liquidity=0.6,
        spread=0.0001,
        transaction_cost=0.0002,
    )
    messages = [
        AgentMessage(
            message_id=uuid4(),
            graph_run_id=graph_run_id,
            agent=AgentName.TECHNICAL,
            agent_version="1.0.0",
            as_of=as_of,
            status=AgentStatus.OK,
            input_refs=InputRefs(as_of=as_of),
            confidence=0.9,
            horizon="intraday",
            payload={"trend_direction": "up", "timeframe": "1h"},
            evidence=[
                EvidenceRef(
                    kind="bar",
                    ref=f"{BTC_ID}:1h:{as_of.isoformat()}",
                    published_at=as_of,
                )
            ],
            model_ref="technical_v1",
            created_at=prediction_generated_at,
        ),
        AgentMessage(
            message_id=uuid4(),
            graph_run_id=graph_run_id,
            agent=AgentName.MARKET_REGIME,
            agent_version="1.0.0",
            as_of=as_of,
            status=AgentStatus.OK,
            input_refs=InputRefs(as_of=as_of),
            confidence=0.7,
            horizon="intraday",
            payload={
                "regime": "bull",
                "regime_probabilities": {
                    "bull": 0.6,
                    "bear": 0.1,
                    "sideways": 0.2,
                    "high_volatility": 0.05,
                    "low_volatility": 0.05,
                },
            },
            model_ref="active-regime-fixture",
            created_at=prediction_generated_at,
        ),
        AgentMessage(
            message_id=uuid4(),
            graph_run_id=graph_run_id,
            agent=AgentName.DIRECTION_MODEL,
            agent_version="1.0.0",
            as_of=as_of,
            status=AgentStatus.OK,
            input_refs=InputRefs(as_of=as_of),
            confidence=0.8,
            horizon="intraday",
            payload={
                "direction": "up",
                "probability_up": 0.7,
                "probability_down": 0.1,
                "probability_flat": 0.2,
            },
            model_ref="active-direction-fixture",
            created_at=prediction_generated_at,
        ),
    ]
    source_refs = {
        key: {
            "source": "fixture",
            "observation_id": f"{key}-observation",
            "venue": "bybit",
            "instrument_id": BTC_ID,
            "unit": unit,
            "value": value,
            "observed_at": as_of - timedelta(minutes=5),
            "received_at": as_of - timedelta(minutes=4),
        }
        for key, unit, value in (
            ("volatility", "fractional_return", market.volatility),
            ("liquidity", "normalized_score_0_1", market.liquidity),
            ("spread", "fractional_return", market.spread),
            ("transaction_cost", "fractional_return", market.transaction_cost),
        )
    }
    direction_model_id: str | None = None
    regime_model_id: str | None = None
    row_id: str | None = None
    with engine.begin() as conn:
        for run_id, run_as_of in (
            (graph_run_id, as_of),
            (source_run_id, fold.prediction_end + timedelta(hours=1)),
        ):
            conn.execute(
                text(
                    "INSERT INTO intel.graph_runs "
                    "(graph_run_id, instrument_id, timeframe, as_of, status) "
                    "VALUES (:id, :instrument_id, '1h', :as_of, 'ok')"
                ),
                {"id": run_id, "instrument_id": BTC_ID, "as_of": run_as_of},
            )
        for message in messages:
            conn.execute(
                text(
                    """
                    INSERT INTO intel.agent_runs (
                      run_id, agent, graph_run_id, as_of, input_refs, output, schema_version,
                      model_ref, status, latency_ms, message_envelope
                    ) VALUES (
                      :run_id, :agent, :graph_run_id, :as_of, CAST(:input_refs AS jsonb),
                      CAST(:output AS jsonb), :schema_version, :model_ref, :status, 1,
                      CAST(:message_envelope AS jsonb)
                    )
                    """
                ),
                {
                    "run_id": message.message_id,
                    "agent": message.agent.value,
                    "graph_run_id": graph_run_id,
                    "as_of": as_of,
                    "input_refs": json.dumps(message.input_refs.model_dump(mode="json")),
                    "output": json.dumps(message.payload),
                    "schema_version": message.schema_version,
                    "model_ref": message.model_ref,
                    "status": message.status.value,
                    "message_envelope": json.dumps(message.model_dump(mode="json")),
                },
            )

    try:
        snapshot = persist_meta_training_snapshot(
            engine,
            messages=messages,
            market=market,
            source_refs=source_refs,
        )
        row_id = snapshot.row_id
        direction_data = prepare_direction_fold_data(bars, fold)
        regime_data = prepare_regime_fold_data(bars, fold)
        direction_trained = train_direction_fold_model(bars, fold)
        regime_trained = train_regime_fold_model(bars, fold)
        assert direction_trained.data_version == regime_trained.data_version

        direction_record = save_oof_fold_model(
            engine,
            fold=fold,
            source_run_id=str(source_run_id),
            model_name="direction",
            model_ref=direction_trained.model_ref,
            artifact=direction_trained.model_bytes,
            instrument_id=BTC_ID,
            timeframe="1h",
            params=direction_trained.params,
        )
        direction_model_id = direction_record.model_id
        regime_record = save_oof_fold_model(
            engine,
            fold=fold,
            source_run_id=str(source_run_id),
            model_name="regime",
            model_ref=regime_trained.model_ref,
            artifact=regime_trained.model_bytes,
            instrument_id=BTC_ID,
            timeframe="1h",
            params=regime_trained.params,
        )
        regime_model_id = regime_record.model_id
        save_oof_prediction_batch(
            engine,
            fold=fold,
            source_run_id=str(source_run_id),
            source_data_version=direction_trained.data_version,
            direction_model_id=direction_record.model_id,
            regime_model_id=regime_record.model_id,
            prediction_generated_at=prediction_generated_at,
            prediction_timestamps=direction_data.prediction_timestamps,
            direction_features=direction_data.prediction_features.tolist(),
            regime_train_features=regime_data.train_features.tolist(),
            regime_filter_context_features=regime_data.filter_context_features.tolist(),
            regime_prediction_features=regime_data.prediction_features.tolist(),
        )
        direction_outputs = predict_direction_fold(direction_trained.model_bytes, direction_data)
        regime_outputs = predict_regime_fold(regime_trained.model_bytes, regime_data)
        assert direction_outputs[0][0] == as_of
        assert regime_outputs[0][0] == as_of
        direction_probs = direction_outputs[0][1]
        regime_probs = regime_outputs[0][1]
        save_oof_prediction(
            engine,
            row_id=row_id,
            model_id=direction_record.model_id,
            model_name="direction",
            predictions=direction_probs,
            prediction_generated_at=prediction_generated_at,
        )
        save_oof_prediction(
            engine,
            row_id=row_id,
            model_id=regime_record.model_id,
            model_name="regime",
            predictions=regime_probs,
            prediction_generated_at=prediction_generated_at,
        )

        example = assemble_trusted_meta_training_example(engine, row_id=row_id)
        assert example.row_id == row_id
        assert example.fold_id == fold.fold_id
        assert example.source_run_id == str(source_run_id)
        assert example.source_data_version == direction_trained.data_version
        assert example.feature_row.base_predictions["technical"] == 1.0
        assert example.feature_row.base_predictions["direction"] == pytest.approx(
            direction_probs["up"] - direction_probs["down"]
        )
        assert example.feature_row.base_predictions["regime"] == pytest.approx(
            regime_probs["bull"] - regime_probs["bear"]
        )
        assert example.feature_row.regime == max(regime_probs, key=lambda name: regime_probs[name])
        assert set(example.oof_evidence.model_refs) == {"direction", "regime"}
        assert set(example.oof_evidence.agent_message_sha256) == {"technical"}
        assert set(example.oof_evidence.trained_until) == {"direction", "regime"}

        policy = MetaOutcomePolicy(
            "integration-fee-adjusted",
            1,
            3600,
            Decimal("0.001"),
        )
        entry_at = as_of + timedelta(minutes=5)
        exit_at = as_of + timedelta(minutes=30)
        source_data_version = direction_trained.data_version
        outcome_refs = {
            "entry": {
                "source": "test-broker",
                "observation_id": "entry-observation",
                "instrument_id": BTC_ID,
                "venue": "bybit",
                "unit": "instrument_price",
                "data_version": source_data_version,
                "value": "100",
                "observed_at": entry_at,
                "received_at": entry_at,
            },
            "exit": {
                "source": "test-broker",
                "observation_id": "exit-observation",
                "instrument_id": BTC_ID,
                "venue": "bybit",
                "unit": "instrument_price",
                "data_version": source_data_version,
                "value": "101",
                "observed_at": exit_at,
                "received_at": exit_at,
            },
            "cost": {
                "source": "test-broker",
                "observation_id": "cost-observation",
                "instrument_id": BTC_ID,
                "venue": "bybit",
                "unit": "fractional_return",
                "data_version": source_data_version,
                "value": "0.0002",
                "observed_at": as_of - timedelta(minutes=5),
                "received_at": as_of,
            },
        }
        label_id = persist_meta_training_label(
            engine,
            row_id=row_id,
            policy=policy,
            entry_at=entry_at,
            exit_at=exit_at,
            entry_price="100",
            exit_price="101",
            side="long",
            cost_return="0.0002",
            outcome_refs=outcome_refs,
            source_data_version=source_data_version,
        )
        retry_label_id = persist_meta_training_label(
            engine,
            row_id=row_id,
            policy=policy,
            entry_at=entry_at,
            exit_at=exit_at,
            entry_price="100",
            exit_price="101",
            side="long",
            cost_return="0.0002",
            outcome_refs=outcome_refs,
            source_data_version=source_data_version,
        )
        assert retry_label_id == label_id
        dataset = load_trusted_meta_training_dataset(
            engine,
            policy=policy,
            instrument_id=BTC_ID,
            timeframe="1h",
        )
        assert dataset.labels == [1]
        assert dataset.row_ids == [row_id]
        assert dataset.label_ids == [label_id]
        assert dataset.oof_flags == [True]
        assert dataset.rows[0].label_end_at == exit_at

        with engine.begin() as conn:
            conn.execute(
                text("UPDATE ml.meta_training_rows SET snapshot_sha256 = :digest WHERE row_id = :row_id"),
                {"digest": "0" * 64, "row_id": row_id},
            )
        with pytest.raises(ValueError, match="snapshot SHA-256"):
            assemble_trusted_meta_training_example(engine, row_id=row_id)
    finally:
        with engine.begin() as conn:
            if row_id is not None:
                conn.execute(text("TRUNCATE TABLE ml.meta_training_labels"))
                conn.execute(text("DELETE FROM ml.oof_predictions WHERE row_id = :id"), {"id": row_id})
                conn.execute(text("DELETE FROM ml.meta_training_rows WHERE row_id = :id"), {"id": row_id})
            conn.execute(text("TRUNCATE TABLE ml.oof_prediction_batches"))
            if direction_model_id is not None:
                conn.execute(text("DELETE FROM ml.models WHERE model_id = :id"), {"id": direction_model_id})
            if regime_model_id is not None:
                conn.execute(text("DELETE FROM ml.models WHERE model_id = :id"), {"id": regime_model_id})
            conn.execute(
                text("DELETE FROM intel.agent_runs WHERE graph_run_id = :id"),
                {"id": graph_run_id},
            )
            conn.execute(
                text("DELETE FROM intel.graph_runs WHERE graph_run_id IN (:graph, :source)"),
                {"graph": graph_run_id, "source": source_run_id},
            )
