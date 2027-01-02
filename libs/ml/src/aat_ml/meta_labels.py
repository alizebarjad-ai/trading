"""Leakage-safe, policy-versioned outcome labels for MetaLearner snapshots.

This module only validates and persists caller-supplied historical observations.
It never reads market data, downloads bars, executes trades, or runs backtests.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import Engine, text

from aat_ml.meta_training_data import _canonical_json


class MetaLabelError(ValueError):
    """Raised when an outcome observation cannot produce an auditable label."""


@dataclass(frozen=True)
class MetaOutcomePolicy:
    name: str
    version: int
    horizon_seconds: int
    success_threshold: Decimal = Decimal("0")
    fee_adjusted: bool = True

    def __post_init__(self) -> None:
        if not self.name.strip():
            raise MetaLabelError("policy name must not be empty")
        if self.version <= 0 or self.horizon_seconds <= 0:
            raise MetaLabelError("policy version and horizon must be positive")
        if not self.success_threshold.is_finite():
            raise MetaLabelError("success threshold must be finite")
        if not self.fee_adjusted:
            raise MetaLabelError("MetaLearner outcome labels must use fee-adjusted returns")

    @property
    def sha256(self) -> str:
        payload = {
            "name": self.name,
            "version": self.version,
            "horizon_seconds": self.horizon_seconds,
            "success_threshold": str(self.success_threshold),
            "fee_adjusted": self.fee_adjusted,
            "return_definition": "simple_price_return_minus_cost_return",
            "label_definition": "1_if_net_return_strictly_exceeds_success_threshold_else_0",
        }
        return hashlib.sha256(_canonical_json(payload).encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class MetaOutcomeLabel:
    gross_return: Decimal
    cost_return: Decimal | None
    net_return: Decimal | None
    label: int | None
    cost_complete: bool
    label_end_at: datetime


def _aware(value: datetime, field: str) -> None:
    if value.tzinfo is None or value.utcoffset() is None:
        raise MetaLabelError(f"{field} must be timezone-aware")


def _finite_decimal(value: Decimal | int | float | str, field: str) -> Decimal:
    if isinstance(value, bool):
        raise MetaLabelError(f"{field} must be numeric")
    try:
        result = Decimal(str(value))
    except Exception as exc:
        raise MetaLabelError(f"{field} must be numeric") from exc
    if not result.is_finite():
        raise MetaLabelError(f"{field} must be finite")
    return result


def build_meta_outcome_label(
    *,
    policy: MetaOutcomePolicy,
    as_of: datetime,
    entry_at: datetime,
    exit_at: datetime,
    entry_price: Decimal | int | float | str,
    exit_price: Decimal | int | float | str,
    side: str,
    cost_return: Decimal | int | float | str | None,
) -> MetaOutcomeLabel:
    """Calculate a binary label only when fee-adjusted outcome is known."""
    for value, field in ((as_of, "as_of"), (entry_at, "entry_at"), (exit_at, "exit_at")):
        _aware(value, field)
    if entry_at <= as_of:
        raise MetaLabelError("entry observation must occur after the decision timestamp")
    if exit_at <= entry_at:
        raise MetaLabelError("exit observation must occur after entry")
    if exit_at > as_of + timedelta(seconds=policy.horizon_seconds):
        raise MetaLabelError("exit observation exceeds the policy outcome horizon")
    entry = _finite_decimal(entry_price, "entry_price")
    exit_value = _finite_decimal(exit_price, "exit_price")
    if entry <= 0 or exit_value <= 0:
        raise MetaLabelError("entry and exit prices must be positive")
    if side not in {"long", "short"}:
        raise MetaLabelError("side must be long or short")
    gross = (exit_value - entry) / entry if side == "long" else (entry - exit_value) / entry
    if cost_return is None:
        return MetaOutcomeLabel(gross, None, None, None, False, exit_at)
    cost = _finite_decimal(cost_return, "cost_return")
    if cost < 0:
        raise MetaLabelError("cost_return cannot be negative")
    net = gross - cost
    label = int(net > policy.success_threshold)
    return MetaOutcomeLabel(gross, cost, net, label, True, exit_at)


def _reference_timestamp(ref: dict[str, Any], key: str, field: str) -> datetime:
    value = ref.get(field)
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError as exc:
            raise MetaLabelError(f"{key}.{field} must be an ISO-8601 timestamp") from exc
    if not isinstance(value, datetime):
        raise MetaLabelError(f"{key}.{field} must be a datetime")
    _aware(value, f"{key}.{field}")
    return value


def _validate_reference_scope(
    ref: dict[str, Any],
    *,
    key: str,
    instrument_id: str,
    venue: str,
    expected_unit: str,
    source_data_version: str,
) -> None:
    required = ("source", "observation_id", "instrument_id", "venue", "unit", "data_version")
    if any(not isinstance(ref.get(field), str) or not ref[field].strip() for field in required):
        raise MetaLabelError(f"{key} outcome reference scope is incomplete")
    if ref["instrument_id"] != instrument_id or ref["venue"].strip().lower() != venue.strip().lower():
        raise MetaLabelError(f"{key} outcome reference instrument or venue does not match the training row")
    if ref["unit"] != expected_unit:
        raise MetaLabelError(f"{key} outcome reference unit must be {expected_unit}")
    if ref["data_version"] != source_data_version:
        raise MetaLabelError(
            f"{key} outcome reference data_version does not match the label source data version"
        )


def _validate_price_ref(
    refs: dict[str, Any],
    *,
    key: str,
    expected_value: Decimal,
    expected_observation_at: datetime,
    instrument_id: str,
    venue: str,
    source_data_version: str,
    known_by: datetime | None = None,
) -> None:
    ref = refs.get(key)
    if not isinstance(ref, dict):
        raise MetaLabelError(f"{key} outcome reference must be an object")
    _validate_reference_scope(
        ref,
        key=key,
        instrument_id=instrument_id,
        venue=venue,
        expected_unit="instrument_price",
        source_data_version=source_data_version,
    )
    if "value" not in ref or ref["value"] is None:
        raise MetaLabelError(f"{key} outcome reference value is missing")
    observed_at = _reference_timestamp(ref, key, "observed_at")
    received_at = _reference_timestamp(ref, key, "received_at")
    _aware(expected_observation_at, f"{key}.expected_observation_at")
    visibility_cutoff = known_by or expected_observation_at
    _aware(visibility_cutoff, f"{key}.known_by")
    if observed_at != expected_observation_at or observed_at > received_at or received_at > visibility_cutoff:
        raise MetaLabelError(f"{key} price reference was not observed and received by the label timestamp")
    ref_value = _finite_decimal(ref["value"], f"{key}.value")
    if ref_value != expected_value:
        raise MetaLabelError(f"{key} reference value does not match the observed price")


def _validate_cost_ref(
    ref: dict[str, Any],
    *,
    instrument_id: str,
    venue: str,
    expected_value: Decimal,
    as_of: datetime,
    source_data_version: str,
    known_by: datetime | None = None,
) -> None:
    _validate_reference_scope(
        ref,
        key="cost",
        instrument_id=instrument_id,
        venue=venue,
        expected_unit="fractional_return",
        source_data_version=source_data_version,
    )
    if "value" not in ref or ref["value"] is None:
        raise MetaLabelError("cost reference must include its numeric value")
    observed_at = _reference_timestamp(ref, "cost", "observed_at")
    received_at = _reference_timestamp(ref, "cost", "received_at")
    visibility_cutoff = known_by or as_of
    _aware(visibility_cutoff, "cost.known_by")
    if observed_at > received_at or received_at > visibility_cutoff:
        raise MetaLabelError("transaction cost reference was not received by the label timestamp")
    if _finite_decimal(ref["value"], "cost.value") != expected_value:
        raise MetaLabelError("transaction cost reference does not match cost_return")


def persist_meta_training_label(
    engine: Engine,
    *,
    row_id: str,
    policy: MetaOutcomePolicy,
    entry_at: datetime,
    exit_at: datetime,
    entry_price: Decimal | int | float | str,
    exit_price: Decimal | int | float | str,
    side: str,
    cost_return: Decimal | int | float | str | None,
    outcome_refs: dict[str, Any],
    source_data_version: str,
    label_recorded_at: datetime | None = None,
) -> str:
    """Persist an immutable label after independently sourced future observations are supplied."""
    try:
        canonical_row_id = str(UUID(row_id))
    except ValueError as exc:
        raise MetaLabelError("row_id must be a UUID") from exc
    if not source_data_version.strip():
        raise MetaLabelError("source_data_version must not be empty")
    recorded_at = label_recorded_at or datetime.now(UTC)
    _aware(recorded_at, "label_recorded_at")
    if not isinstance(outcome_refs, dict):
        raise MetaLabelError("outcome_refs must be an object")
    expected_ref_keys = {"entry", "exit"} | ({"cost"} if cost_return is not None else set())
    if set(outcome_refs) != expected_ref_keys:
        raise MetaLabelError(
            "outcome_refs must contain exactly the required entry, exit, and optional cost references"
        )
    entry = _finite_decimal(entry_price, "entry_price")
    exit_value = _finite_decimal(exit_price, "exit_price")
    with engine.connect() as conn:
        row = (
            conn.execute(
                text(
                    """
                    SELECT r.as_of, r.instrument_id, lower(i.venue) AS venue
                    FROM ml.meta_training_rows AS r
                    JOIN market_data.instruments AS i ON i.instrument_id = r.instrument_id
                    WHERE r.row_id = :row_id
                    """
                ),
                {"row_id": canonical_row_id},
            )
            .mappings()
            .first()
        )
    if row is None:
        raise MetaLabelError("unknown MetaLearner training row or unresolved instrument venue")
    as_of = row["as_of"]
    instrument_id = str(row["instrument_id"])
    venue = str(row["venue"])
    outcome = build_meta_outcome_label(
        policy=policy,
        as_of=as_of,
        entry_at=entry_at,
        exit_at=exit_at,
        entry_price=entry,
        exit_price=exit_value,
        side=side,
        cost_return=cost_return,
    )
    _validate_price_ref(
        outcome_refs,
        key="entry",
        expected_value=entry,
        expected_observation_at=entry_at,
        instrument_id=instrument_id,
        venue=venue,
        source_data_version=source_data_version,
        known_by=recorded_at,
    )
    _validate_price_ref(
        outcome_refs,
        key="exit",
        expected_value=exit_value,
        expected_observation_at=exit_at,
        instrument_id=instrument_id,
        venue=venue,
        source_data_version=source_data_version,
        known_by=recorded_at,
    )
    if cost_return is not None:
        cost_ref = outcome_refs.get("cost")
        if not isinstance(cost_ref, dict):
            raise MetaLabelError("fee-adjusted label requires a provenance reference for transaction costs")
        assert outcome.cost_return is not None
        _validate_cost_ref(
            cost_ref,
            instrument_id=instrument_id,
            venue=venue,
            expected_value=outcome.cost_return,
            as_of=as_of,
            source_data_version=source_data_version,
            known_by=recorded_at,
        )
    elif "cost" in outcome_refs:
        raise MetaLabelError("cost reference cannot be supplied when transaction costs are unknown")
    params = {
        "row_id": canonical_row_id,
        "policy_name": policy.name,
        "policy_version": policy.version,
        "policy_sha256": policy.sha256,
        "horizon_seconds": policy.horizon_seconds,
        "entry_at": entry_at,
        "exit_at": exit_at,
        "entry_price": entry,
        "exit_price": exit_value,
        "side": side,
        "gross_return": outcome.gross_return,
        "cost_return": outcome.cost_return,
        "net_return": outcome.net_return,
        "success_threshold": policy.success_threshold,
        "cost_complete": outcome.cost_complete,
        "label": outcome.label,
        "label_end_at": outcome.label_end_at,
        "outcome_refs": _canonical_json(outcome_refs),
        "source_data_version": source_data_version,
        "created_at": recorded_at,
    }
    with engine.begin() as conn:
        inserted = conn.execute(
            text(
                """
                INSERT INTO ml.meta_training_labels (
                  row_id, policy_name, policy_version, policy_sha256, horizon_seconds,
                  entry_at, exit_at, entry_price, exit_price, side, gross_return,
                  cost_return, net_return, success_threshold, cost_complete, label,
                  label_end_at, outcome_refs, source_data_version, created_at
                ) VALUES (
                  :row_id, :policy_name, :policy_version, :policy_sha256, :horizon_seconds,
                  :entry_at, :exit_at, :entry_price, :exit_price, :side, :gross_return,
                  :cost_return, :net_return, :success_threshold, :cost_complete, :label,
                  :label_end_at, CAST(:outcome_refs AS jsonb), :source_data_version, :created_at
                )
                ON CONFLICT (row_id, policy_name, policy_version) DO NOTHING
                RETURNING label_id
                """
            ),
            params,
        ).scalar_one_or_none()
        if inserted is not None:
            return str(inserted)
        existing = (
            conn.execute(
                text(
                    """
                    SELECT policy_sha256, entry_at, exit_at, entry_price, exit_price, side,
                           gross_return, cost_return, net_return, success_threshold, cost_complete,
                           label, outcome_refs, source_data_version
                    FROM ml.meta_training_labels
                    WHERE row_id = :row_id AND policy_name = :policy_name AND policy_version = :policy_version
                    """
                ),
                params,
            )
            .mappings()
            .one()
        )
        comparable = (
            existing["policy_sha256"] == policy.sha256
            and existing["entry_at"] == entry_at
            and existing["exit_at"] == exit_at
            and existing["entry_price"] == entry
            and existing["exit_price"] == exit_value
            and existing["side"] == side
            and existing["gross_return"] == outcome.gross_return
            and existing["cost_return"] == outcome.cost_return
            and existing["net_return"] == outcome.net_return
            and existing["success_threshold"] == policy.success_threshold
            and existing["cost_complete"] == outcome.cost_complete
            and existing["label"] == outcome.label
            and _canonical_json(existing["outcome_refs"]) == _canonical_json(outcome_refs)
            and existing["source_data_version"] == source_data_version
        )
        if not comparable:
            raise MetaLabelError(
                "label already exists with different outcome content; immutable label was not changed"
            )
        label_id = conn.execute(
            text(
                """
                SELECT label_id FROM ml.meta_training_labels
                WHERE row_id = :row_id AND policy_name = :policy_name AND policy_version = :policy_version
                """
            ),
            params,
        ).scalar_one()
        return str(label_id)
