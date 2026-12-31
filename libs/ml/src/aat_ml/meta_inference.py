"""Advisory-only MetaLearner inference for an exact registry candidate."""

from __future__ import annotations

from aat_core.contracts.agent import AgentMessage

from aat_ml.meta_features import MetaMarketContext, assemble_meta_feature_row
from aat_ml.meta_model import MetaLearner, MetaOutput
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
