"""Advisory-only MetaLearner inference for an exact registry candidate."""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict
from uuid import UUID, uuid4

from aat_core.contracts.agent import AgentMessage
from sqlalchemy import Engine, text

from aat_ml.meta_features import MetaMarketContext, assemble_meta_feature_row
from aat_ml.meta_model import MetaLearner, MetaLearnerConfig, MetaOutput
from aat_ml.meta_training_data import _canonical_json
from aat_ml.registry import ModelRecord


def predict_meta_advisory(
    *,
    record: ModelRecord,
    learner: MetaLearner,
    messages: list[AgentMessage],
    market: MetaMarketContext,
) -> MetaOutput:
    """Score one point-in-time agent snapshot without triggering downstream actions.

    The registry record and portable artifact must identify the same MetaLearner
    candidate and exact instrument/timeframe scope. This function performs no
    registry writes, graph mutation, strategy selection, risk approval or execution.
    """
    if record.name != "meta_learner" or record.purpose != "meta_prediction":
        raise ValueError("registry record is not a MetaLearner candidate")
    if record.instrument_id != market.instrument_id or record.timeframe != market.timeframe:
        raise ValueError("MetaLearner candidate scope does not match market context")
    if record.model_ref != learner.model_ref:
        raise ValueError("MetaLearner artifact model_ref does not match registry record")
    if not learner.is_trained:
        raise ValueError("MetaLearner candidate artifact is not trained")

    row = assemble_meta_feature_row(messages, market=market)
    return learner.predict(row)



def persist_meta_inference_log(
    engine: Engine,
    *,
    row_id: str,
    graph_run_id: str,
    status: str,
    messages: list[AgentMessage],
    market: MetaMarketContext,
    model_id: str | None = None,
    model_ref: str | None = None,
    learner: MetaLearner | None = None,
    output: dict[str, object] | None = None,
) -> str:
    """Persist an immutable, idempotent audit record for every attempted advisory inference.

    The canonical feature assembler and the model's exact feature order are hashed
    so training/inference parity can be independently checked without storing
    additional market data. This function never changes model or execution state.
    """
    allowed_statuses = {
        "available",
        "unavailable_no_active_model",
        "unavailable_scope_mismatch",
        "failed",
    }
    if status not in allowed_statuses:
        raise ValueError("unsupported MetaLearner inference status")
    try:
        row_uuid = str(UUID(row_id))
        graph_uuid = str(UUID(graph_run_id))
        model_uuid = str(UUID(model_id)) if model_id is not None else None
    except (TypeError, ValueError, AttributeError) as exc:
        raise ValueError("MetaLearner inference identifiers must be UUIDs") from exc
    if (model_uuid is None) != (model_ref is None):
        raise ValueError("model_id and model_ref must either both be present or both be absent")
    if status == "available" and (model_uuid is None or output is None):
        raise ValueError("available inference requires exact model identity and output")
    if status != "available" and output is not None:
        raise ValueError("unavailable or failed inference must not persist a prediction output")

    feature = assemble_meta_feature_row(messages, market=market)
    feature_payload = asdict(feature)
    feature_sha256 = hashlib.sha256(_canonical_json(feature_payload).encode("utf-8")).hexdigest()
    feature_names = (
        list(learner.config.feature_names) if learner is not None else list(MetaLearnerConfig().feature_names)
    )
    if not feature_names or len(feature_names) != len(set(feature_names)):
        raise ValueError("MetaLearner feature contract is empty or contains duplicate names")
    schema_sha256 = hashlib.sha256(_canonical_json(feature_names).encode("utf-8")).hexdigest()
    try:
        feature_vector = feature.to_vector(feature_names)
        vector_sha256 = hashlib.sha256(_canonical_json(feature_vector).encode("utf-8")).hexdigest()
    except ValueError:
        if status != "failed":
            raise
        vector_sha256 = None
    inference_key = hashlib.sha256(
        _canonical_json({"row_id": row_uuid, "model_ref": model_ref, "status": status}).encode("utf-8")
    ).hexdigest()
    record = {
        "row_id": row_uuid,
        "inference_key": inference_key,
        "graph_run_id": graph_uuid,
        "status": status,
        "model_id": model_uuid,
        "model_ref": model_ref,
        "feature_schema_sha256": schema_sha256,
        "feature_row_sha256": feature_sha256,
        "feature_vector_sha256": vector_sha256,
        "output": output,
        "reason_code": status if status != "available" else None,
    }
    digest = hashlib.sha256(_canonical_json(record).encode("utf-8")).hexdigest()
    inference_id = str(uuid4())
    with engine.begin() as conn:
        inserted = conn.execute(
            text(
                """
                INSERT INTO ml.meta_inference_logs (
                  inference_id, row_id, graph_run_id, status, model_id, model_ref,
                  feature_schema_sha256, feature_row_sha256, feature_vector_sha256,
                  output, reason_code, inference_key, log_sha256
                ) VALUES (
                  :inference_id, :row_id, :graph_run_id, :status, :model_id, :model_ref,
                  :schema_sha256, :feature_sha256, :vector_sha256,
                  CAST(:output AS jsonb), :reason_code, :inference_key, :log_sha256
                )
                ON CONFLICT (row_id, inference_key) DO NOTHING
                RETURNING inference_id
                """
            ),
            {
                "inference_id": inference_id,
                "row_id": row_uuid,
                "graph_run_id": graph_uuid,
                "status": status,
                "model_id": model_uuid,
                "model_ref": model_ref,
                "schema_sha256": schema_sha256,
                "feature_sha256": feature_sha256,
                "vector_sha256": vector_sha256,
                "output": json.dumps(output) if output is not None else None,
                "reason_code": record["reason_code"],
                "inference_key": inference_key,
                "log_sha256": digest,
            },
        ).scalar_one_or_none()
        if inserted is not None:
            return str(inserted)
        existing = (
            conn.execute(
                text(
                    "SELECT inference_id, log_sha256 FROM ml.meta_inference_logs "
                    "WHERE row_id = :row_id AND inference_key = :inference_key"
                ),
                {"row_id": row_uuid, "inference_key": inference_key},
            )
            .mappings()
            .one()
        )
        if existing["log_sha256"] != digest:
            raise ValueError("MetaLearner inference log already exists with different content")
        return str(existing["inference_id"])
