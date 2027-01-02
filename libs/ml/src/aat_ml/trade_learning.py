"""Closed-trade attribution and advisory-only learning feedback.

This module consumes only already-persisted execution fills and explicit cost
coverage. It never fetches market data, places orders, runs backtests, trains a
model, or activates a candidate.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID

from aat_core.drift import performance_drift
from sqlalchemy import Engine, text

from aat_ml.meta_labels import MetaLabelError, MetaOutcomePolicy, persist_meta_training_label


class TradeLearningError(ValueError):
    """Raised when trade outcome evidence is malformed or cannot be scoped."""


@dataclass(frozen=True)
class TradeAttributionReport:
    position_id: str
    attribution_id: str | None
    status: str
    reason_codes: tuple[str, ...]
    meta_training_row_id: str | None
    label_id: str | None
    gross_return: Decimal | None
    net_return: Decimal | None
    source_data_version: str | None


@dataclass(frozen=True)
class TradeLearningProposal:
    proposal_id: str
    instrument_id: str
    strategy_id: str
    status: str
    severity: str
    recommendation: str
    report: dict[str, Any]
    evidence_sha256: str


@dataclass(frozen=True)
class TradeLearningCycleReport:
    attributions: tuple[TradeAttributionReport, ...]
    proposal: TradeLearningProposal


def _decimal(value: Any, field: str) -> Decimal:
    try:
        result = Decimal(str(value))
    except Exception as exc:
        raise TradeLearningError(f"{field} is not numeric") from exc
    if not result.is_finite():
        raise TradeLearningError(f"{field} must be finite")
    return result


def _aware(value: datetime, field: str) -> None:
    if value.tzinfo is None or value.utcoffset() is None:
        raise TradeLearningError(f"{field} must be timezone-aware")


def _timestamp(value: Any, field: str) -> datetime:
    if isinstance(value, datetime):
        result = value
    elif isinstance(value, str):
        try:
            result = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError as exc:
            raise TradeLearningError(f"{field} must be an ISO-8601 timestamp") from exc
    else:
        raise TradeLearningError(f"{field} must be a datetime or ISO-8601 string")
    _aware(result, field)
    return result


def _jsonable(value: Any) -> Any:
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (datetime, UUID)):
        return str(value)
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    return value


def _canonical(value: Any) -> str:
    return json.dumps(_jsonable(value), sort_keys=True, separators=(",", ":"), allow_nan=False)


def _sha256(value: Any) -> str:
    return hashlib.sha256(_canonical(value).encode("utf-8")).hexdigest()


def _validate_source_ref(
    source_ref: dict[str, Any],
    *,
    source: str,
    observation_id: str,
    instrument_id: str,
    venue: str,
    data_version: str,
    observed_at: datetime,
    received_at: datetime,
) -> None:
    required = (
        "source",
        "observation_id",
        "instrument_id",
        "venue",
        "data_version",
        "observed_at",
        "received_at",
    )
    if not isinstance(source_ref, dict) or any(source_ref.get(key) is None for key in required):
        raise TradeLearningError("cost source reference is incomplete")
    if (
        source_ref["source"] != source
        or source_ref["observation_id"] != observation_id
        or source_ref["instrument_id"] != instrument_id
        or str(source_ref["venue"]).lower() != venue.lower()
        or source_ref["data_version"] != data_version
    ):
        raise TradeLearningError("cost source reference identity does not match the persisted event")
    ref_observed = _timestamp(source_ref["observed_at"], "source_ref.observed_at")
    ref_received = _timestamp(source_ref["received_at"], "source_ref.received_at")
    if ref_observed != observed_at or ref_received != received_at or ref_received < ref_observed:
        raise TradeLearningError("cost source reference timestamps do not match the persisted event")


def record_position_cost_event(
    engine: Engine,
    *,
    position_id: str,
    component: str,
    amount: Decimal | int | float | str,
    currency: str,
    occurred_at: datetime,
    received_at: datetime,
    source: str,
    source_event_id: str,
    source_data_version: str,
    verified: bool,
    source_ref: dict[str, Any],
) -> str:
    """Append one sourced commission or financing cost; duplicates are idempotent."""
    try:
        canonical_position_id = str(UUID(position_id))
    except ValueError as exc:
        raise TradeLearningError("position_id must be a UUID") from exc
    if component not in {"commission", "swap", "funding", "borrow", "other"}:
        raise TradeLearningError("unsupported position cost component")
    value = _decimal(amount, "amount")
    if value < 0:
        raise TradeLearningError("negative cost credits require a separately reviewed accounting policy")
    _aware(occurred_at, "occurred_at")
    _aware(received_at, "received_at")
    if received_at < occurred_at:
        raise TradeLearningError("received_at cannot precede occurred_at")
    if not all(
        isinstance(v, str) and v.strip() for v in (currency, source, source_event_id, source_data_version)
    ):
        raise TradeLearningError("currency and source identity fields are required")
    if len(source_data_version) != 64 or any(ch not in "0123456789abcdef" for ch in source_data_version):
        raise TradeLearningError("source_data_version must be a lowercase SHA-256 digest")
    with engine.connect() as conn:
        position = (
            conn.execute(
                text(
                    "SELECT p.instrument_id, p.opened_at, p.closed_at, lower(i.venue) AS venue "
                    "FROM trading.positions p JOIN market_data.instruments i USING (instrument_id) "
                    "WHERE p.position_id = :id"
                ),
                {"id": canonical_position_id},
            )
            .mappings()
            .first()
        )
    if position is None:
        raise TradeLearningError("unknown position")
    if occurred_at < position["opened_at"] or (
        position["closed_at"] is not None and occurred_at > position["closed_at"]
    ):
        raise TradeLearningError("cost event falls outside the position lifetime")
    _validate_source_ref(
        source_ref,
        source=source,
        observation_id=source_event_id,
        instrument_id=str(position["instrument_id"]),
        venue=str(position["venue"]),
        data_version=source_data_version,
        observed_at=occurred_at,
        received_at=received_at,
    )
    if (
        source_ref.get("unit") != "currency_amount"
        or str(source_ref.get("currency", "")).upper() != currency.upper()
        or _decimal(source_ref.get("value"), "source_ref.value") != value
        or source_ref.get("component") != component
    ):
        raise TradeLearningError("cost source reference amount, currency or component does not match")
    params = {
        "position_id": canonical_position_id,
        "component": component,
        "amount": str(value),
        "currency": currency.upper(),
        "occurred_at": occurred_at,
        "received_at": received_at,
        "source": source,
        "source_event_id": source_event_id,
        "source_data_version": source_data_version,
        "verified": verified,
        "source_ref": _canonical(source_ref),
    }
    with engine.begin() as conn:
        event_id = conn.execute(
            text(
                """
                INSERT INTO trading.position_cost_events (
                  position_id, component, amount, currency, occurred_at, received_at,
                  source, source_event_id, source_data_version, verified, source_ref
                ) VALUES (
                  :position_id, :component, :amount, :currency, :occurred_at, :received_at,
                  :source, :source_event_id, :source_data_version, :verified, CAST(:source_ref AS jsonb)
                )
                ON CONFLICT (position_id, source, source_event_id) DO NOTHING
                RETURNING cost_event_id
                """
            ),
            params,
        ).scalar_one_or_none()
        if event_id is None:
            existing = (
                conn.execute(
                    text(
                        "SELECT cost_event_id, component, amount, currency, occurred_at, received_at, "
                        "source_data_version, verified, source_ref "
                        "FROM trading.position_cost_events "
                        "WHERE position_id = :position_id AND source = :source AND source_event_id = :source_event_id"
                    ),
                    params,
                )
                .mappings()
                .one()
            )
            if (
                existing["component"] != component
                or _decimal(existing["amount"], "existing.amount") != value
                or str(existing["currency"]).upper() != currency.upper()
                or existing["occurred_at"] != occurred_at
                or existing["received_at"] != received_at
                or existing["source_data_version"] != source_data_version
                or existing["verified"] is not verified
                or _canonical(existing["source_ref"]) != params["source_ref"]
            ):
                raise TradeLearningError(
                    "duplicate cost source event conflicts with its immutable prior record"
                )
            event_id = existing["cost_event_id"]
        return str(event_id)


def record_position_cost_coverage(
    engine: Engine,
    *,
    position_id: str,
    coverage_start: datetime,
    coverage_end: datetime,
    status: str,
    component: str = "financing",
    verified: bool,
    source: str,
    source_ref: dict[str, Any],
) -> str:
    """Append commission/financing coverage; zero requires verified not-applicable evidence."""
    try:
        canonical_position_id = str(UUID(position_id))
    except ValueError as exc:
        raise TradeLearningError("position_id must be a UUID") from exc
    _aware(coverage_start, "coverage_start")
    _aware(coverage_end, "coverage_end")
    if coverage_end < coverage_start:
        raise TradeLearningError("coverage_end must not precede coverage_start")
    if component not in {"commission", "financing"}:
        raise TradeLearningError("unsupported cost coverage component")
    if status not in {"complete", "partial", "unknown", "not_applicable"}:
        raise TradeLearningError("unsupported cost coverage status")
    if status in {"complete", "not_applicable"} and not verified:
        raise TradeLearningError("complete/not_applicable financing coverage must be verified")
    if not isinstance(source, str) or not source.strip() or not isinstance(source_ref, dict):
        raise TradeLearningError("coverage source and source reference are required")
    with engine.connect() as conn:
        position = (
            conn.execute(
                text(
                    "SELECT p.instrument_id, lower(i.venue) AS venue "
                    "FROM trading.positions p JOIN market_data.instruments i USING (instrument_id) "
                    "WHERE p.position_id = :id"
                ),
                {"id": canonical_position_id},
            )
            .mappings()
            .first()
        )
    if position is None:
        raise TradeLearningError("unknown position")
    required = ("observation_id", "data_version", "observed_at", "received_at")
    if any(not isinstance(source_ref.get(key), str) or not source_ref[key].strip() for key in required):
        raise TradeLearningError("coverage source reference is incomplete")
    if len(source_ref["data_version"]) != 64 or any(
        ch not in "0123456789abcdef" for ch in source_ref["data_version"]
    ):
        raise TradeLearningError("coverage data_version must be a lowercase SHA-256 digest")
    observed_at = _timestamp(source_ref["observed_at"], "source_ref.observed_at")
    received_at = _timestamp(source_ref["received_at"], "source_ref.received_at")
    ref_start = _timestamp(source_ref.get("coverage_start"), "source_ref.coverage_start")
    ref_end = _timestamp(source_ref.get("coverage_end"), "source_ref.coverage_end")
    if received_at < observed_at:
        raise TradeLearningError("coverage evidence cannot be received before observation")
    if (
        source_ref.get("source") != source
        or source_ref.get("instrument_id") != str(position["instrument_id"])
        or str(source_ref.get("venue", "")).lower() != str(position["venue"]).lower()
        or ref_start != coverage_start
        or ref_end != coverage_end
        or source_ref.get("unit") != "coverage_period"
        or source_ref.get("status") != status
        or source_ref.get("component") != component
        or source_ref.get("verified") is not verified
    ):
        raise TradeLearningError(
            "coverage reference does not match position scope, period or verification status"
        )
    digest = _sha256(
        {
            "position_id": canonical_position_id,
            "component": component,
            "coverage_start": coverage_start,
            "coverage_end": coverage_end,
            "status": status,
            "verified": verified,
            "source": source,
            "source_ref": source_ref,
        }
    )
    params = {
        "position_id": canonical_position_id,
        "component": component,
        "coverage_start": coverage_start,
        "coverage_end": coverage_end,
        "status": status,
        "verified": verified,
        "source": source,
        "source_ref": _canonical(source_ref),
        "digest": digest,
    }
    with engine.begin() as conn:
        coverage_id = conn.execute(
            text(
                """
                INSERT INTO trading.position_cost_coverage (
                  position_id, component, coverage_start, coverage_end, status, verified,
                  source, source_ref, coverage_sha256
                ) VALUES (
                  :position_id, :component, :coverage_start, :coverage_end, :status, :verified,
                  :source, CAST(:source_ref AS jsonb), :digest
                )
                ON CONFLICT (position_id, component, coverage_sha256) DO NOTHING
                RETURNING coverage_id
                """
            ),
            params,
        ).scalar_one_or_none()
        if coverage_id is None:
            coverage_id = conn.execute(
                text(
                    "SELECT coverage_id FROM trading.position_cost_coverage "
                    "WHERE position_id = :position_id AND component = :component AND coverage_sha256 = :digest"
                ),
                params,
            ).scalar_one()
        return str(coverage_id)


def attribute_closed_position(
    engine: Engine,
    *,
    position_id: str,
    policy: MetaOutcomePolicy,
) -> TradeAttributionReport:
    """Reconstruct one fully closed position from immutable fills and persist its outcome.

    Eligibility requires exact entry-decision/meta-row lineage, reported
    quote-currency fees or a verified commission ledger, and verified
    financing coverage for the full holding period. Unknown costs never become zero.
    """
    try:
        canonical_position_id = str(UUID(position_id))
    except ValueError as exc:
        raise TradeLearningError("position_id must be a UUID") from exc
    with engine.connect() as conn:
        position = (
            conn.execute(
                text(
                    """
                    SELECT p.position_id, p.account_id, p.instrument_id, p.strategy_id,
                           p.strategy_version, p.side, p.avg_entry_price, p.opened_at,
                           p.closed_at, p.quantity, p.state, p.entry_decision_id,
                           i.symbol, i.asset_class, i.quote_ccy, i.contract_size, lower(i.venue) AS venue,
                           d.as_of AS decision_as_of, d.created_at AS decision_created_at,
                           d.meta_training_row_id, d.meta_inference_id, d.signal_bar_ts
                    FROM trading.positions p
                    JOIN market_data.instruments i USING (instrument_id)
                    LEFT JOIN trading.decisions d ON d.decision_id = p.entry_decision_id
                    WHERE p.position_id = :id
                    """
                ),
                {"id": canonical_position_id},
            )
            .mappings()
            .first()
        )
        if position is None:
            raise TradeLearningError("unknown position")
        if (
            str(position["state"]) != "CLOSED"
            or position["closed_at"] is None
            or _decimal(position["quantity"], "position.quantity") != 0
        ):
            raise TradeLearningError("only a fully closed position can be attributed")
        reconciliation_issues = (
            conn.execute(
                text(
                    "SELECT issue_id, severity, issue_type FROM ops.reconciliation_issues "
                    "WHERE account_id = :account_id AND resolved_at IS NULL ORDER BY issue_id"
                ),
                {"account_id": position["account_id"]},
            )
            .mappings()
            .all()
        )
        recon_open = len(reconciliation_issues)
        fills = (
            conn.execute(
                text(
                    """
                    SELECT f.fill_id, f.venue_fill_id, f.quantity, f.price, f.fee, f.fee_currency,
                           f.fee_reported, f.slippage_bps, f.filled_at, f.received_at,
                           pfl.role, d.decision_id, d.meta_training_row_id, d.meta_inference_id
                    FROM trading.position_fill_links pfl
                    JOIN trading.fills f ON f.fill_id = pfl.fill_id
                    JOIN trading.orders o ON o.order_id = f.order_id
                    JOIN trading.decisions d ON d.decision_id = o.decision_id
                    WHERE pfl.position_id = :position_id
                    ORDER BY f.filled_at, f.fill_id
                    """
                ),
                {"position_id": canonical_position_id},
            )
            .mappings()
            .all()
        )
        coverages = (
            conn.execute(
                text(
                    """
                    SELECT DISTINCT ON (component)
                           coverage_id, component, coverage_start, coverage_end, status, verified,
                           source, source_ref, coverage_sha256, created_at
                    FROM trading.position_cost_coverage
                    WHERE position_id = :position_id
                    ORDER BY component, created_at DESC
                    """
                ),
                {"position_id": canonical_position_id},
            )
            .mappings()
            .all()
        )
        coverage_by_component = {row["component"]: row for row in coverages}
        financing_coverage = coverage_by_component.get("financing")
        commission_coverage = coverage_by_component.get("commission")
        cost_events = (
            conn.execute(
                text(
                    """
                    SELECT cost_event_id, component, amount, currency, occurred_at, received_at,
                           source, source_event_id, source_data_version, verified, source_ref
                    FROM trading.position_cost_events
                    WHERE position_id = :position_id
                    ORDER BY occurred_at, cost_event_id
                    """
                ),
                {"position_id": canonical_position_id},
            )
            .mappings()
            .all()
        )
        meta_row = None
        if position["meta_training_row_id"] is not None:
            meta_row = (
                conn.execute(
                    text("SELECT row_id, as_of, instrument_id FROM ml.meta_training_rows WHERE row_id = :id"),
                    {"id": str(position["meta_training_row_id"])},
                )
                .mappings()
                .first()
            )
        inference = None
        if position["meta_inference_id"] is not None:
            inference = (
                conn.execute(
                    text(
                        "SELECT inference_id, row_id, status, created_at FROM ml.meta_inference_logs WHERE inference_id = :id"
                    ),
                    {"id": str(position["meta_inference_id"])},
                )
                .mappings()
                .first()
            )

    reasons: list[str] = []
    if position["entry_decision_id"] is None:
        reasons.append("entry_decision_lineage_missing")
    if recon_open:
        reasons.append("account_reconciliation_open")
    entry_fills = [row for row in fills if row["role"] == "entry"]
    exit_fills = [row for row in fills if row["role"] == "exit"]
    entry_decision_ids = {str(row["decision_id"]) for row in entry_fills}
    multiple_entry_decisions = len(entry_decision_ids) > 1
    if multiple_entry_decisions:
        reasons.append("multiple_entry_decisions_not_labelable")
    if not entry_fills or not exit_fills:
        reasons.append("entry_or_exit_fills_missing")
    if (
        entry_fills
        and exit_fills
        and max(row["filled_at"] for row in entry_fills) >= min(row["filled_at"] for row in exit_fills)
    ):
        reasons.append("interleaved_entry_exit_fills_unsupported")
    if meta_row is None:
        reasons.append("meta_training_row_unlinked")
    elif (
        str(meta_row["instrument_id"]) != str(position["instrument_id"])
        or meta_row["as_of"] != position["decision_as_of"]
    ):
        reasons.append("meta_training_row_scope_mismatch")
    if position["meta_inference_id"] is not None and (
        inference is None
        or str(inference["row_id"]) != str(position["meta_training_row_id"])
        or inference["status"] != "available"
        or inference["created_at"] > position["decision_created_at"]
    ):
        reasons.append("meta_inference_lineage_invalid")

    def _vwap(rows: list[Any]) -> tuple[Decimal, Decimal]:
        quantity = sum((_decimal(row["quantity"], "fill.quantity") for row in rows), Decimal("0"))
        notional = sum(
            (
                _decimal(row["quantity"], "fill.quantity") * _decimal(row["price"], "fill.price")
                for row in rows
            ),
            Decimal("0"),
        )
        if quantity <= 0:
            raise TradeLearningError("fill quantity must be positive")
        return quantity, notional / quantity

    entry_qty = exit_qty = Decimal("0")
    entry_vwap = exit_vwap = None
    if entry_fills and exit_fills:
        entry_qty, entry_vwap = _vwap(entry_fills)
        exit_qty, exit_vwap = _vwap(exit_fills)
        if entry_qty != exit_qty:
            reasons.append("entry_exit_fill_quantity_mismatch")

    quote_ccy = str(position["quote_ccy"] or "").upper()
    contract_size = _decimal(position["contract_size"], "instrument.contract_size")
    if contract_size <= 0:
        reasons.append("invalid_contract_size")
    gross_pnl = gross_return = None
    if entry_vwap is not None and exit_vwap is not None and entry_qty == exit_qty and contract_size > 0:
        movement = exit_vwap - entry_vwap if str(position["side"]) == "long" else entry_vwap - exit_vwap
        gross_pnl = movement * entry_qty * contract_size
        notional = entry_vwap * entry_qty * contract_size
        gross_return = gross_pnl / notional

    all_fills = entry_fills + exit_fills
    fill_fee_complete = bool(all_fills) and all(bool(row["fee_reported"]) for row in all_fills)
    fill_fee_currencies = {str(row["fee_currency"]).upper() for row in all_fills}
    financing_events = [row for row in cost_events if row["component"] != "commission"]
    commission_events = [row for row in cost_events if row["component"] == "commission"]

    def _coverage_complete(record: Any) -> bool:
        return bool(
            record
            and record["verified"]
            and record["status"] in {"complete", "not_applicable"}
            and record["coverage_start"] <= position["opened_at"]
            and record["coverage_end"] >= position["closed_at"]
        )

    financing_coverage_ok = _coverage_complete(financing_coverage)
    commission_coverage_ok = _coverage_complete(commission_coverage)
    if not financing_coverage_ok:
        reasons.append("financing_coverage_incomplete")

    coverage_provenance_ok: dict[str, bool] = {"commission": True, "financing": True}
    coverage_observations: list[datetime] = []
    coverage_receipts: list[datetime] = []
    for coverage_record in coverages:
        component = str(coverage_record["component"])
        coverage_ref = coverage_record["source_ref"]
        try:
            coverage_observed = _timestamp(coverage_ref.get("observed_at"), "coverage.observed_at")
            coverage_received = _timestamp(coverage_ref.get("received_at"), "coverage.received_at")
            _validate_source_ref(
                coverage_ref,
                source=str(coverage_record["source"]),
                observation_id=str(coverage_ref.get("observation_id", "")),
                instrument_id=str(position["instrument_id"]),
                venue=str(position["venue"]),
                data_version=str(coverage_ref.get("data_version", "")),
                observed_at=coverage_observed,
                received_at=coverage_received,
            )
            if (
                _timestamp(coverage_ref.get("coverage_start"), "coverage.coverage_start")
                != coverage_record["coverage_start"]
                or _timestamp(coverage_ref.get("coverage_end"), "coverage.coverage_end")
                != coverage_record["coverage_end"]
                or coverage_ref.get("unit") != "coverage_period"
                or coverage_ref.get("status") != coverage_record["status"]
                or coverage_ref.get("component") != component
                or coverage_ref.get("verified") is not coverage_record["verified"]
            ):
                raise TradeLearningError("cost coverage metadata mismatch")
            coverage_observations.append(coverage_observed)
            coverage_receipts.append(coverage_received)
        except (TradeLearningError, AttributeError, TypeError):
            coverage_provenance_ok[component] = False
            reasons.append(f"{component}_coverage_provenance_invalid")

    event_provenance_ok = True
    for cost_event in cost_events:
        try:
            event_ref = cost_event["source_ref"]
            _validate_source_ref(
                event_ref,
                source=str(cost_event["source"]),
                observation_id=str(cost_event["source_event_id"]),
                instrument_id=str(position["instrument_id"]),
                venue=str(position["venue"]),
                data_version=str(cost_event["source_data_version"]),
                observed_at=cost_event["occurred_at"],
                received_at=cost_event["received_at"],
            )
            if (
                event_ref.get("unit") != "currency_amount"
                or str(event_ref.get("currency", "")).upper() != str(cost_event["currency"]).upper()
                or _decimal(event_ref.get("value"), "cost_event.source_ref.value")
                != _decimal(cost_event["amount"], "cost_event.amount")
                or event_ref.get("component") != cost_event["component"]
            ):
                raise TradeLearningError("position cost source reference value mismatch")
        except (TradeLearningError, AttributeError, TypeError):
            event_provenance_ok = False
            reasons.append("position_cost_event_provenance_invalid")
            break

    if any(row["received_at"] < row["filled_at"] for row in fills):
        reasons.append("fill_receipt_precedes_execution")

    financing_complete = (
        financing_coverage_ok
        and coverage_provenance_ok["financing"]
        and event_provenance_ok
        and all(bool(row["verified"]) for row in financing_events)
    )
    if (
        financing_coverage is not None
        and financing_coverage_ok
        and financing_coverage["status"] == "not_applicable"
        and financing_events
    ):
        financing_complete = False
        reasons.append("financing_events_conflict_with_not_applicable_coverage")
    if financing_complete and any(str(row["currency"]).upper() != quote_ccy for row in financing_events):
        financing_complete = False
        reasons.append("financing_currency_conversion_missing")
    if (
        financing_coverage_ok
        and not financing_complete
        and not any(reason.startswith("financing_") for reason in reasons)
    ):
        reasons.append("financing_cost_event_unverified")

    fees = None
    if fill_fee_complete and fill_fee_currencies == {quote_ccy}:
        if commission_events:
            reasons.append("duplicate_commission_cost_evidence")
        else:
            fees = sum((_decimal(row["fee"], "fill.fee") for row in all_fills), Decimal("0"))
    elif (
        commission_coverage_ok
        and coverage_provenance_ok["commission"]
        and event_provenance_ok
        and all(bool(row["verified"]) for row in commission_events)
        and all(str(row["currency"]).upper() == quote_ccy for row in commission_events)
    ):
        reported_nonzero_fill_fees = any(
            bool(row["fee_reported"]) and _decimal(row["fee"], "fill.fee") != 0 for row in all_fills
        )
        if (
            commission_coverage is not None
            and commission_coverage["status"] == "not_applicable"
            and commission_events
        ):
            reasons.append("commission_events_conflict_with_not_applicable_coverage")
        elif reported_nonzero_fill_fees and not commission_events:
            reasons.append("commission_coverage_conflicts_with_reported_fill_fees")
        else:
            fees = (
                sum(
                    (_decimal(row["amount"], "commission_event.amount") for row in commission_events),
                    Decimal("0"),
                )
                if commission_coverage is not None and commission_coverage["status"] == "complete"
                else Decimal("0")
            )
    else:
        if not fill_fee_complete:
            reasons.append("fill_fees_unreported")
        elif fill_fee_currencies != {quote_ccy}:
            reasons.append("fill_fee_currency_conversion_missing")
        if not commission_coverage_ok:
            reasons.append("commission_coverage_incomplete")
        elif not coverage_provenance_ok["commission"]:
            reasons.append("commission_coverage_provenance_invalid")
        elif not event_provenance_ok or not all(bool(row["verified"]) for row in commission_events):
            reasons.append("commission_cost_event_unverified")
        elif any(str(row["currency"]).upper() != quote_ccy for row in commission_events):
            reasons.append("commission_currency_conversion_missing")

    financing = None
    if financing_complete:
        assert financing_coverage is not None
        financing = (
            sum((_decimal(row["amount"], "financing_cost.amount") for row in financing_events), Decimal("0"))
            if financing_coverage["status"] == "complete"
            else Decimal("0")
        )
    if (
        fees is not None
        and financing is not None
        and gross_pnl is not None
        and gross_return is not None
        and entry_vwap is not None
    ):
        total_cost = fees + financing
        if total_cost < 0:
            reasons.append("negative_total_cost_unsupported")
        else:
            notional = entry_vwap * entry_qty * contract_size
            cost_return = total_cost / notional
            net_pnl = gross_pnl - total_cost
            net_return = gross_return - cost_return

    outcome_refs: dict[str, Any]
    if (
        not reasons
        and meta_row is not None
        and cost_return is not None
        and entry_vwap is not None
        and exit_vwap is not None
    ):
        entry_at = max(row["filled_at"] for row in entry_fills)
        exit_at = max(row["filled_at"] for row in exit_fills)
        label_recorded_at = datetime.now(UTC)
        fill_payload = [
            {
                "fill_id": str(row["fill_id"]),
                "venue_fill_id": str(row["venue_fill_id"]),
                "decision_id": str(row["decision_id"]),
                "role": str(row["role"]),
                "quantity": str(row["quantity"]),
                "price": str(row["price"]),
                "fee": str(row["fee"]),
                "fee_currency": row["fee_currency"],
                "fee_reported": bool(row["fee_reported"]),
                "filled_at": row["filled_at"].isoformat(),
                "received_at": row["received_at"].isoformat(),
            }
            for row in all_fills
        ]
        cost_payload = [
            {
                "cost_event_id": str(row["cost_event_id"]),
                "amount": str(row["amount"]),
                "currency": row["currency"],
                "occurred_at": row["occurred_at"].isoformat(),
                "received_at": row["received_at"].isoformat(),
                "source_data_version": row["source_data_version"],
                "source_ref": row["source_ref"],
            }
            for row in cost_events
        ]
        coverage_payload = {component: dict(record) for component, record in coverage_by_component.items()}
        attribution_context = {
            "position_id": canonical_position_id,
            "instrument_id": str(position["instrument_id"]),
            "strategy_id": str(position["strategy_id"]),
            "strategy_version": int(position["strategy_version"]),
            "side": str(position["side"]),
            "contract_size": str(contract_size),
            "quote_currency": quote_ccy,
            "entry_decision_id": str(position["entry_decision_id"])
            if position["entry_decision_id"]
            else None,
            "meta_training_row_id": str(position["meta_training_row_id"])
            if position["meta_training_row_id"]
            else None,
            "meta_inference_id": str(position["meta_inference_id"])
            if position["meta_inference_id"]
            else None,
            "reconciliation_issues": [
                {
                    "issue_id": str(row["issue_id"]),
                    "severity": str(row["severity"]),
                    "issue_type": str(row["issue_type"]),
                }
                for row in reconciliation_issues
            ],
        }
        source_data_version = _sha256(
            {
                "context": attribution_context,
                "fills": fill_payload,
                "cost_events": cost_payload,
                "coverage": coverage_payload,
            }
        )
        entry_ref = {
            "source": str(position["venue"]),
            "observation_id": _sha256(
                [
                    {"venue_fill_id": row["venue_fill_id"], "decision_id": str(row["decision_id"])}
                    for row in entry_fills
                ]
            ),
            "instrument_id": str(position["instrument_id"]),
            "venue": str(position["venue"]),
            "unit": "instrument_price",
            "data_version": source_data_version,
            "value": str(entry_vwap),
            "observed_at": entry_at.isoformat(),
            "received_at": max(row["received_at"] for row in entry_fills).isoformat(),
        }
        exit_ref = {
            "source": str(position["venue"]),
            "observation_id": _sha256(
                [
                    {"venue_fill_id": row["venue_fill_id"], "decision_id": str(row["decision_id"])}
                    for row in exit_fills
                ]
            ),
            "instrument_id": str(position["instrument_id"]),
            "venue": str(position["venue"]),
            "unit": "instrument_price",
            "data_version": source_data_version,
            "value": str(exit_vwap),
            "observed_at": exit_at.isoformat(),
            "received_at": max(row["received_at"] for row in exit_fills).isoformat(),
        }
        cost_observed = max(
            [row["filled_at"] for row in all_fills]
            + [row["occurred_at"] for row in cost_events]
            + coverage_observations
        )
        cost_received = max(
            [row["received_at"] for row in all_fills]
            + [row["received_at"] for row in cost_events]
            + coverage_receipts
            + [record["created_at"] for record in coverages]
        )
        slippage_rows = [row for row in all_fills if row["slippage_bps"] is not None]
        weighted_slippage = (
            sum(
                (
                    _decimal(row["slippage_bps"], "fill.slippage_bps")
                    * _decimal(row["quantity"], "fill.quantity")
                    for row in slippage_rows
                ),
                Decimal("0"),
            )
            / sum((_decimal(row["quantity"], "fill.quantity") for row in slippage_rows), Decimal("0"))
            if slippage_rows
            else None
        )
        outcome_refs = {
            "entry": entry_ref,
            "exit": exit_ref,
            "cost": {
                "source": "execution_cost_ledger",
                "observation_id": _sha256(
                    {
                        "fill_ids": [row["venue_fill_id"] for row in all_fills],
                        "cost_event_ids": [str(row["cost_event_id"]) for row in cost_events],
                        "coverage_ids": [str(record["coverage_id"]) for record in coverages],
                    }
                ),
                "instrument_id": str(position["instrument_id"]),
                "venue": str(position["venue"]),
                "unit": "fractional_return",
                "data_version": source_data_version,
                "value": str(cost_return),
                "observed_at": cost_observed.isoformat(),
                "received_at": cost_received.isoformat(),
            },
            "execution_quality": {
                "weighted_slippage_bps": str(weighted_slippage) if weighted_slippage is not None else None,
                "slippage_fill_count": len(slippage_rows),
                "fill_count": len(all_fills),
            },
        }
        if exit_at > meta_row["as_of"] + timedelta(seconds=policy.horizon_seconds):
            reasons.append("meta_label_horizon_exceeded")
            label_id = None
        else:
            try:
                label_id = persist_meta_training_label(
                    engine,
                    row_id=str(meta_row["row_id"]),
                    policy=policy,
                    entry_at=entry_at,
                    exit_at=exit_at,
                    entry_price=entry_vwap,
                    exit_price=exit_vwap,
                    side=str(position["side"]),
                    cost_return=cost_return,
                    outcome_refs=outcome_refs,
                    source_data_version=source_data_version,
                    label_recorded_at=label_recorded_at,
                )
            except MetaLabelError as exc:
                reasons.append(f"meta_label_rejected:{exc}")
                label_id = None
    else:
        label_id = None
        source_data_version = _sha256(
            {
                "position_id": canonical_position_id,
                "fills": [
                    {
                        "fill_id": str(row["fill_id"]),
                        "venue_fill_id": str(row["venue_fill_id"]),
                        "quantity": str(row["quantity"]),
                        "price": str(row["price"]),
                        "fee": str(row["fee"]),
                        "fee_currency": row["fee_currency"],
                        "fee_reported": bool(row["fee_reported"]),
                        "filled_at": row["filled_at"].isoformat(),
                        "received_at": row["received_at"].isoformat(),
                    }
                    for row in fills
                ],
                "context": {
                    "instrument_id": str(position["instrument_id"]),
                    "strategy_id": str(position["strategy_id"]),
                    "strategy_version": int(position["strategy_version"]),
                    "contract_size": str(contract_size),
                    "quote_currency": quote_ccy,
                    "side": str(position["side"]),
                    "entry_decision_id": str(position["entry_decision_id"])
                    if position["entry_decision_id"]
                    else None,
                    "meta_training_row_id": str(position["meta_training_row_id"])
                    if position["meta_training_row_id"]
                    else None,
                    "meta_inference_id": str(position["meta_inference_id"])
                    if position["meta_inference_id"]
                    else None,
                    "reconciliation_issue_ids": [str(row["issue_id"]) for row in reconciliation_issues],
                },
                "coverage": {component: dict(record) for component, record in coverage_by_component.items()},
                "cost_events": [dict(row) for row in cost_events],
            }
        )
        entry_at = max((row["filled_at"] for row in entry_fills), default=position["opened_at"])
        exit_at = max((row["filled_at"] for row in exit_fills), default=position["closed_at"])
        outcome_refs = {
            "fills": [str(row["venue_fill_id"]) for row in fills],
            "coverage_ids": [str(record["coverage_id"]) for record in coverages],
            "cost_event_ids": [str(row["cost_event_id"]) for row in cost_events],
        }

    linkage_only_reasons = {
        "meta_training_row_unlinked",
        "multiple_entry_decisions_not_labelable",
        "meta_label_horizon_exceeded",
    }
    status = (
        "eligible"
        if not reasons and label_id is not None
        else "not_linked"
        if reasons and set(reasons) <= linkage_only_reasons and net_return is not None
        else "blocked"
    )
    params = {
        "position_id": canonical_position_id,
        "entry_decision_id": str(position["entry_decision_id"]) if position["entry_decision_id"] else None,
        "meta_training_row_id": str(position["meta_training_row_id"])
        if position["meta_training_row_id"] and not multiple_entry_decisions
        else None,
        "meta_inference_id": str(position["meta_inference_id"])
        if position["meta_inference_id"] and not multiple_entry_decisions
        else None,
        "instrument_id": str(position["instrument_id"]),
        "strategy_id": str(position["strategy_id"]),
        "strategy_version": int(position["strategy_version"]),
        "venue": str(position["venue"]),
        "side": str(position["side"]),
        "entry_at": entry_at,
        "exit_at": exit_at,
        "quantity": str(entry_qty if entry_qty > 0 else exit_qty)
        if (entry_qty > 0 or exit_qty > 0)
        else None,
        "entry_vwap": str(entry_vwap) if entry_vwap is not None else None,
        "exit_vwap": str(exit_vwap) if exit_vwap is not None else None,
        "gross_pnl": str(gross_pnl) if gross_pnl is not None else None,
        "gross_return": str(gross_return) if gross_return is not None else None,
        "fees": str(fees) if fees is not None else None,
        "financing": str(financing) if financing is not None else None,
        "cost_return": str(cost_return) if cost_return is not None else None,
        "net_pnl": str(net_pnl) if net_pnl is not None else None,
        "net_return": str(net_return) if net_return is not None else None,
        "label": int(net_return > policy.success_threshold) if net_return is not None else None,
        "status": status,
        "reason_codes": reasons,
        "outcome_refs": _canonical(outcome_refs),
        "source_data_version": source_data_version,
        "policy_name": policy.name,
        "policy_version": policy.version,
    }
    with engine.begin() as conn:
        attribution_id = conn.execute(
            text(
                """
                INSERT INTO ml.trade_outcome_attributions (
                  position_id, entry_decision_id, meta_training_row_id, meta_inference_id,
                  instrument_id, strategy_id, strategy_version, venue, side, entry_at, exit_at,
                  quantity, entry_vwap, exit_vwap, gross_pnl, gross_return, fees, financing,
                  cost_return, net_pnl, net_return, label, status, reason_codes, outcome_refs,
                  source_data_version, policy_name, policy_version
                ) VALUES (
                  :position_id, :entry_decision_id, :meta_training_row_id, :meta_inference_id,
                  :instrument_id, :strategy_id, :strategy_version, :venue, :side, :entry_at, :exit_at,
                  :quantity, :entry_vwap, :exit_vwap, :gross_pnl, :gross_return, :fees, :financing,
                  :cost_return, :net_pnl, :net_return, :label, :status, :reason_codes,
                  CAST(:outcome_refs AS jsonb), :source_data_version, :policy_name, :policy_version
                )
                ON CONFLICT (position_id, source_data_version, policy_name, policy_version) DO NOTHING
                RETURNING attribution_id
                """
            ),
            params,
        ).scalar_one_or_none()
        if attribution_id is None:
            existing = (
                conn.execute(
                    text(
                        "SELECT attribution_id, status, meta_training_row_id, fees, financing, cost_return, "
                        "net_pnl, net_return, label, reason_codes, outcome_refs "
                        "FROM ml.trade_outcome_attributions "
                        "WHERE position_id = :position_id AND source_data_version = :source_data_version "
                        "AND policy_name = :policy_name AND policy_version = :policy_version"
                    ),
                    params,
                )
                .mappings()
                .one()
            )
            comparisons = (
                existing["status"] == status,
                (str(existing["meta_training_row_id"]) if existing["meta_training_row_id"] else None)
                == params["meta_training_row_id"],
                existing["fees"] == (Decimal(params["fees"]) if params["fees"] is not None else None),
                existing["financing"]
                == (Decimal(params["financing"]) if params["financing"] is not None else None),
                existing["cost_return"]
                == (Decimal(params["cost_return"]) if params["cost_return"] is not None else None),
                existing["net_pnl"]
                == (Decimal(params["net_pnl"]) if params["net_pnl"] is not None else None),
                existing["net_return"]
                == (Decimal(params["net_return"]) if params["net_return"] is not None else None),
                existing["label"] == params["label"],
                list(existing["reason_codes"]) == params["reason_codes"],
                _canonical(existing["outcome_refs"]) == params["outcome_refs"],
            )
            if not all(comparisons):
                raise TradeLearningError(
                    "identical source evidence produced conflicting immutable attribution"
                )
            attribution_id = existing["attribution_id"]
    return TradeAttributionReport(
        position_id=canonical_position_id,
        attribution_id=str(attribution_id),
        status=status,
        reason_codes=tuple(reasons),
        meta_training_row_id=params["meta_training_row_id"],
        label_id=label_id,
        gross_return=gross_return,
        net_return=net_return,
        source_data_version=source_data_version,
    )


def evaluate_trade_learning_drift(
    engine: Engine,
    *,
    instrument_id: str,
    strategy_id: str,
    as_of: datetime,
    min_sample_size: int = 20,
) -> TradeLearningProposal:
    """Persist an advisory drift/retraining proposal from completed, eligible outcomes."""
    try:
        canonical_instrument_id = str(UUID(instrument_id))
        canonical_strategy_id = str(UUID(strategy_id))
    except ValueError as exc:
        raise TradeLearningError("instrument_id and strategy_id must be UUIDs") from exc
    _aware(as_of, "as_of")
    if isinstance(min_sample_size, bool) or not isinstance(min_sample_size, int) or min_sample_size < 20:
        raise TradeLearningError("min_sample_size must be an integer >= 20")
    with engine.connect() as conn:
        rows = (
            conn.execute(
                text(
                    """
                    WITH latest AS (
                      SELECT DISTINCT ON (position_id)
                             attribution_id, position_id, status, net_return, exit_at
                      FROM ml.trade_outcome_attributions
                      WHERE instrument_id = :instrument_id
                        AND strategy_id = :strategy_id
                        AND created_at <= :as_of
                      ORDER BY position_id, created_at DESC, attribution_id DESC
                    )
                    SELECT attribution_id, net_return, exit_at
                    FROM latest
                    WHERE status IN ('eligible','not_linked') AND net_return IS NOT NULL AND exit_at <= :as_of
                    ORDER BY exit_at, attribution_id
                    """
                ),
                {
                    "instrument_id": canonical_instrument_id,
                    "strategy_id": canonical_strategy_id,
                    "as_of": as_of,
                },
            )
            .mappings()
            .all()
        )
    attribution_ids = [str(row["attribution_id"]) for row in rows]
    returns = [float(_decimal(row["net_return"], "net_return")) for row in rows]
    if len(returns) < 2 * min_sample_size:
        report = {
            "status": "insufficient_data",
            "drift_detected": None,
            "severity": "insufficient_data",
            "reference_n": min(len(returns), min_sample_size),
            "current_n": max(0, len(returns) - min_sample_size),
            "required_per_window": min_sample_size,
            "eligible_outcomes": len(returns),
        }
        status, severity, recommendation = "insufficient_data", "insufficient_data", "collect_more_outcomes"
    else:
        reference = returns[-2 * min_sample_size : -min_sample_size]
        current = returns[-min_sample_size:]
        report = performance_drift(reference, current, min_sample_size=min_sample_size)
        report["eligible_outcomes"] = len(returns)
        status = "drift_detected" if report["drift_detected"] else "stable"
        severity = str(report["severity"])
        recommendation = (
            "propose_inactive_candidate"
            if severity == "high"
            else "review_strategy"
            if severity == "moderate"
            else "continue_monitoring"
        )
    evidence_sha256 = _sha256(
        {
            "instrument_id": canonical_instrument_id,
            "strategy_id": canonical_strategy_id,
            "as_of": as_of,
            "attribution_ids": attribution_ids,
            "report": report,
        }
    )
    params = {
        "instrument_id": canonical_instrument_id,
        "strategy_id": canonical_strategy_id,
        "scope_key": f"{canonical_instrument_id}:{canonical_strategy_id}",
        "status": status,
        "severity": severity,
        "recommendation": recommendation,
        "report": _canonical(report),
        "attribution_ids": _canonical(attribution_ids),
        "evidence_sha256": evidence_sha256,
    }
    with engine.begin() as conn:
        proposal_id = conn.execute(
            text(
                """
                INSERT INTO ml.trade_learning_proposals (
                  instrument_id, strategy_id, scope_key, status, severity, recommendation,
                  report, attribution_ids, evidence_sha256
                ) VALUES (
                  :instrument_id, :strategy_id, :scope_key, :status, :severity, :recommendation,
                  CAST(:report AS jsonb), CAST(:attribution_ids AS jsonb), :evidence_sha256
                )
                ON CONFLICT (evidence_sha256) DO NOTHING
                RETURNING proposal_id
                """
            ),
            params,
        ).scalar_one_or_none()
        if proposal_id is None:
            proposal_id = conn.execute(
                text(
                    "SELECT proposal_id FROM ml.trade_learning_proposals WHERE evidence_sha256 = :evidence_sha256"
                ),
                params,
            ).scalar_one()
    return TradeLearningProposal(
        proposal_id=str(proposal_id),
        instrument_id=canonical_instrument_id,
        strategy_id=canonical_strategy_id,
        status=status,
        severity=severity,
        recommendation=recommendation,
        report=report,
        evidence_sha256=evidence_sha256,
    )


def run_trade_learning_cycle(
    engine: Engine,
    *,
    position_ids: Iterable[str],
    policy: MetaOutcomePolicy,
    instrument_id: str,
    strategy_id: str,
    as_of: datetime,
    min_sample_size: int = 20,
) -> TradeLearningCycleReport:
    """Attribute closed trades, label eligible outcomes, and persist drift proposals.

    This operator-invoked function is deliberately advisory: it never trains or
    activates a model. Candidate training remains a separate explicit action.
    """
    _aware(as_of, "as_of")
    try:
        canonical_instrument_id = str(UUID(instrument_id))
        canonical_strategy_id = str(UUID(strategy_id))
    except ValueError as exc:
        raise TradeLearningError("instrument_id and strategy_id must be UUIDs") from exc
    reports_list: list[TradeAttributionReport] = []
    for position_id in position_ids:
        with engine.connect() as conn:
            scope = (
                conn.execute(
                    text(
                        "SELECT instrument_id, strategy_id FROM trading.positions WHERE position_id = :position_id"
                    ),
                    {"position_id": str(UUID(position_id))},
                )
                .mappings()
                .first()
            )
        if (
            scope is None
            or str(scope["instrument_id"]) != canonical_instrument_id
            or str(scope["strategy_id"]) != canonical_strategy_id
        ):
            raise TradeLearningError(
                "all cycle positions must match the requested instrument and strategy scope"
            )
        reports_list.append(attribute_closed_position(engine, position_id=position_id, policy=policy))
    reports = tuple(reports_list)
    proposal = evaluate_trade_learning_drift(
        engine,
        instrument_id=canonical_instrument_id,
        strategy_id=canonical_strategy_id,
        as_of=as_of,
        min_sample_size=min_sample_size,
    )
    return TradeLearningCycleReport(attributions=reports, proposal=proposal)
