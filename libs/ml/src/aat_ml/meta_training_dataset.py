"""Assemble a leakage-safe MetaLearner dataset from persisted labels and trusted OOF evidence."""

from __future__ import annotations

from dataclasses import dataclass, replace
from decimal import Decimal
from typing import Any

from sqlalchemy import Engine, text

from aat_ml.meta_labels import (
    MetaLabelError,
    MetaOutcomeLabel,
    MetaOutcomePolicy,
    _validate_cost_ref,
    _validate_price_ref,
    build_meta_outcome_label,
)
from aat_ml.meta_model import MetaFeatureRow, MetaLearner, OOFRowEvidence
from aat_ml.trusted_meta_evidence import (
    TrustedMetaEvidenceError,
    assemble_trusted_meta_training_example,
)


class MetaTrainingDatasetError(ValueError):
    """Raised when persisted labels cannot form one consistent trusted dataset."""


@dataclass(frozen=True)
class TrustedMetaTrainingDataset:
    """Chronologically ordered, fully labeled examples ready for explicit training."""

    policy_name: str
    policy_version: int
    policy_sha256: str
    instrument_id: str
    instrument: str
    asset_class: str
    timeframe: str
    rows: list[MetaFeatureRow]
    labels: list[int]
    oof_flags: list[bool]
    oof_evidence: list[OOFRowEvidence]
    row_ids: list[str]
    label_ids: list[str]


def _decimal_matches(actual: Any, expected: Decimal, field: str) -> None:
    try:
        value = Decimal(str(actual))
    except Exception as exc:
        raise MetaTrainingDatasetError(f"persisted {field} is not numeric") from exc
    if not value.is_finite() or abs(value - expected) > Decimal("0.000000000001"):
        raise MetaTrainingDatasetError(f"persisted {field} does not match the recomputed outcome")


def _validate_persisted_label(
    record: Any,
    *,
    policy: MetaOutcomePolicy,
    as_of: Any,
    instrument_id: str,
    venue: str,
) -> MetaOutcomeLabel:
    """Recompute a stored outcome and revalidate every source reference before use."""
    if record["policy_name"] != policy.name or record["policy_version"] != policy.version:
        raise MetaTrainingDatasetError("persisted outcome label uses a different policy")
    if record["policy_sha256"] != policy.sha256 or record["horizon_seconds"] != policy.horizon_seconds:
        raise MetaTrainingDatasetError("persisted outcome label policy hash or horizon does not match")
    if Decimal(str(record["success_threshold"])) != policy.success_threshold:
        raise MetaTrainingDatasetError("persisted outcome label threshold does not match policy")
    if not record["cost_complete"] or record["label"] not in (0, 1) or record["cost_return"] is None:
        raise MetaTrainingDatasetError(
            "only complete fee-adjusted binary labels can enter the training dataset"
        )
    if record["label_end_at"] != record["exit_at"]:
        raise MetaTrainingDatasetError("persisted label_end_at must equal its exit observation")
    if not isinstance(record["outcome_refs"], dict):
        raise MetaTrainingDatasetError("persisted outcome references must be a JSON object")
    refs = record["outcome_refs"]
    if set(refs) != {"entry", "exit", "cost"}:
        raise MetaTrainingDatasetError(
            "persisted fee-adjusted label must have exact entry, exit and cost references"
        )

    try:
        outcome = build_meta_outcome_label(
            policy=policy,
            as_of=as_of,
            entry_at=record["entry_at"],
            exit_at=record["exit_at"],
            entry_price=record["entry_price"],
            exit_price=record["exit_price"],
            side=record["side"],
            cost_return=record["cost_return"],
        )
        _validate_price_ref(
            refs,
            key="entry",
            expected_value=Decimal(str(record["entry_price"])),
            expected_observation_at=record["entry_at"],
            instrument_id=instrument_id,
            venue=venue,
            source_data_version=record["source_data_version"],
            known_by=record.get("created_at", as_of),
        )
        _validate_price_ref(
            refs,
            key="exit",
            expected_value=Decimal(str(record["exit_price"])),
            expected_observation_at=record["exit_at"],
            instrument_id=instrument_id,
            venue=venue,
            source_data_version=record["source_data_version"],
            known_by=record.get("created_at", as_of),
        )
        assert outcome.cost_return is not None
        _validate_cost_ref(
            refs["cost"],
            instrument_id=instrument_id,
            venue=venue,
            expected_value=outcome.cost_return,
            as_of=as_of,
            source_data_version=record["source_data_version"],
            known_by=record.get("created_at", as_of),
        )
    except (MetaLabelError, AssertionError) as exc:
        raise MetaTrainingDatasetError(f"persisted outcome provenance failed validation: {exc}") from exc

    _decimal_matches(record["gross_return"], outcome.gross_return, "gross_return")
    _decimal_matches(record["cost_return"], outcome.cost_return, "cost_return")
    assert outcome.net_return is not None
    _decimal_matches(record["net_return"], outcome.net_return, "net_return")
    if record["label"] != outcome.label:
        raise MetaTrainingDatasetError(
            "persisted binary label does not match the recomputed fee-adjusted outcome"
        )
    return outcome


def load_trusted_meta_training_dataset(
    engine: Engine,
    *,
    policy: MetaOutcomePolicy,
    instrument_id: str | None = None,
    timeframe: str | None = None,
) -> TrustedMetaTrainingDataset:
    """Load complete labels and independently resolve each row's trusted OOF evidence.

    This function only reads existing records. It does not train, calibrate, evaluate,
    mutate model state, collect data, or activate a candidate.
    """
    if instrument_id is not None and not instrument_id.strip():
        raise MetaTrainingDatasetError("instrument_id filter must not be empty")
    if timeframe is not None and not timeframe.strip():
        raise MetaTrainingDatasetError("timeframe filter must not be empty")

    filters = ["l.policy_name = :policy_name", "l.policy_version = :policy_version"]
    params: dict[str, Any] = {"policy_name": policy.name, "policy_version": policy.version}
    if instrument_id is not None:
        filters.append("r.instrument_id = :instrument_id")
        params["instrument_id"] = instrument_id
    if timeframe is not None:
        filters.append("r.timeframe = :timeframe")
        params["timeframe"] = timeframe

    query = text(
        """
        SELECT l.label_id, l.row_id, l.policy_name, l.policy_version, l.policy_sha256,
               l.horizon_seconds, l.entry_at, l.exit_at, l.entry_price, l.exit_price,
               l.side, l.gross_return, l.cost_return, l.net_return, l.success_threshold,
               l.cost_complete, l.label, l.label_end_at, l.outcome_refs, l.source_data_version, l.created_at,
               r.instrument_id, r.instrument, r.asset_class, r.timeframe, r.as_of,
               lower(i.venue) AS venue
        FROM ml.meta_training_labels AS l
        JOIN ml.meta_training_rows AS r ON r.row_id = l.row_id
        JOIN market_data.instruments AS i ON i.instrument_id = r.instrument_id
        WHERE """
        + " AND ".join(filters)
        + """
          AND l.label IS NOT NULL
          AND l.cost_complete = TRUE
        ORDER BY r.as_of ASC, l.row_id ASC
        """
    )
    with engine.connect() as conn:
        records = conn.execute(query, params).mappings().all()

    if not records:
        raise MetaTrainingDatasetError(
            "no complete fee-adjusted labels exist for the requested policy and scope"
        )

    rows: list[MetaFeatureRow] = []
    labels: list[int] = []
    evidence: list[OOFRowEvidence] = []
    row_ids: list[str] = []
    label_ids: list[str] = []
    scopes: set[tuple[str, str, str, str, str]] = set()
    previous_as_of = None

    for record in records:
        row_id = str(record["row_id"])
        as_of = record["as_of"]
        if previous_as_of is not None and as_of <= previous_as_of:
            raise MetaTrainingDatasetError(
                "training decisions must have unique, strictly increasing timestamps"
            )
        previous_as_of = as_of
        _validate_persisted_label(
            record,
            policy=policy,
            as_of=as_of,
            instrument_id=str(record["instrument_id"]),
            venue=str(record["venue"]),
        )
        try:
            example = assemble_trusted_meta_training_example(engine, row_id=row_id)
        except (TrustedMetaEvidenceError, ValueError) as exc:
            raise MetaTrainingDatasetError(f"trusted OOF evidence failed for row {row_id}: {exc}") from exc
        if example.as_of != as_of:
            raise MetaTrainingDatasetError(
                "trusted OOF evidence timestamp differs from its outcome label row"
            )
        if example.row_id != row_id:
            raise MetaTrainingDatasetError("trusted OOF evidence resolved a different MetaTrainingRow")

        feature = replace(example.feature_row, label_end_at=record["label_end_at"])
        scopes.add(
            (
                str(record["instrument_id"]),
                str(record["instrument"]),
                str(record["asset_class"]),
                str(record["timeframe"]),
                str(record["venue"]),
            )
        )
        rows.append(feature)
        labels.append(int(record["label"]))
        evidence.append(example.oof_evidence)
        row_ids.append(row_id)
        label_ids.append(str(record["label_id"]))

    if len(scopes) != 1:
        raise MetaTrainingDatasetError(
            "one MetaLearner training dataset must contain exactly one instrument, asset class, timeframe and venue"
        )

    instrument_id_value, instrument, asset_class, timeframe_value, _venue = next(iter(scopes))
    try:
        MetaLearner().validate_oof(rows, [True] * len(rows), evidence)
    except ValueError as exc:
        raise MetaTrainingDatasetError(f"assembled dataset failed MetaLearner OOF validation: {exc}") from exc

    return TrustedMetaTrainingDataset(
        policy_name=policy.name,
        policy_version=policy.version,
        policy_sha256=policy.sha256,
        instrument_id=instrument_id_value,
        instrument=instrument,
        asset_class=asset_class,
        timeframe=timeframe_value,
        rows=rows,
        labels=labels,
        oof_flags=[True] * len(rows),
        oof_evidence=evidence,
        row_ids=row_ids,
        label_ids=label_ids,
    )
