"""Tests for fee-adjusted, point-in-time MetaLearner outcome labels."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from aat_ml.meta_labels import (
    MetaLabelError,
    MetaOutcomePolicy,
    _validate_cost_ref,
    _validate_price_ref,
    build_meta_outcome_label,
)


def test_long_label_uses_net_return_after_costs() -> None:
    as_of = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)
    policy = MetaOutcomePolicy("intraday-success", 1, 3600, Decimal("0.001"))
    result = build_meta_outcome_label(
        policy=policy,
        as_of=as_of,
        entry_at=as_of + timedelta(minutes=1),
        exit_at=as_of + timedelta(minutes=30),
        entry_price="100",
        exit_price="101",
        side="long",
        cost_return="0.002",
    )
    assert result.gross_return == Decimal("0.01")
    assert result.net_return == Decimal("0.008")
    assert result.label == 1
    assert result.cost_complete is True


def test_short_label_uses_adverse_price_move_and_costs() -> None:
    as_of = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)
    policy = MetaOutcomePolicy("intraday-success", 1, 3600)
    result = build_meta_outcome_label(
        policy=policy,
        as_of=as_of,
        entry_at=as_of + timedelta(minutes=1),
        exit_at=as_of + timedelta(minutes=30),
        entry_price="100",
        exit_price="101",
        side="short",
        cost_return="0.001",
    )
    assert result.gross_return == Decimal("-0.01")
    assert result.net_return == Decimal("-0.011")
    assert result.label == 0


def test_unknown_cost_keeps_outcome_unlabeled() -> None:
    as_of = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)
    result = build_meta_outcome_label(
        policy=MetaOutcomePolicy("intraday-success", 1, 3600),
        as_of=as_of,
        entry_at=as_of + timedelta(minutes=1),
        exit_at=as_of + timedelta(minutes=30),
        entry_price="100",
        exit_price="102",
        side="long",
        cost_return=None,
    )
    assert result.gross_return == Decimal("0.02")
    assert result.net_return is None
    assert result.label is None
    assert result.cost_complete is False


@pytest.mark.parametrize(
    ("entry_offset", "exit_offset"),
    [(0, 60), (60, 60), (60, 3601)],
)
def test_rejects_temporal_leakage_and_horizon_violations(entry_offset: int, exit_offset: int) -> None:
    as_of = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)
    with pytest.raises(MetaLabelError):
        build_meta_outcome_label(
            policy=MetaOutcomePolicy("intraday-success", 1, 3600),
            as_of=as_of,
            entry_at=as_of + timedelta(seconds=entry_offset),
            exit_at=as_of + timedelta(seconds=exit_offset),
            entry_price="100",
            exit_price="101",
            side="long",
            cost_return="0.001",
        )


def test_rejects_non_fee_adjusted_policy() -> None:
    with pytest.raises(MetaLabelError, match="fee-adjusted"):
        MetaOutcomePolicy("gross-only", 1, 3600, fee_adjusted=False)


def test_price_reference_must_match_instrument_venue_and_exact_observation_time() -> None:
    observed_at = datetime(2026, 12, 1, 10, 1, tzinfo=UTC)
    ref = {
        "source": "broker",
        "observation_id": "quote-1",
        "instrument_id": "instrument-eurusd",
        "venue": "forexer",
        "unit": "instrument_price",
        "data_version": "bars-sha256",
        "value": "1.05",
        "observed_at": observed_at,
        "received_at": observed_at,
    }
    _validate_price_ref(
        {"entry": ref},
        key="entry",
        expected_value=Decimal("1.05"),
        expected_observation_at=observed_at,
        instrument_id="instrument-eurusd",
        venue="forexer",
        source_data_version="bars-sha256",
    )
    with pytest.raises(MetaLabelError, match="instrument or venue"):
        _validate_price_ref(
            {"entry": {**ref, "instrument_id": "another-instrument"}},
            key="entry",
            expected_value=Decimal("1.05"),
            expected_observation_at=observed_at,
            instrument_id="instrument-eurusd",
            venue="forexer",
            source_data_version="bars-sha256",
        )
    with pytest.raises(MetaLabelError, match="not observed and received by the label timestamp"):
        _validate_price_ref(
            {"entry": {**ref, "observed_at": observed_at - timedelta(seconds=1)}},
            key="entry",
            expected_value=Decimal("1.05"),
            expected_observation_at=observed_at,
            instrument_id="instrument-eurusd",
            venue="forexer",
            source_data_version="bars-sha256",
        )


def test_cost_reference_must_be_point_in_time_scoped_and_match_cost_value() -> None:
    as_of = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)
    ref = {
        "source": "broker",
        "observation_id": "cost-1",
        "instrument_id": "instrument-eurusd",
        "venue": "forexer",
        "unit": "fractional_return",
        "data_version": "bars-sha256",
        "value": "0.001",
        "observed_at": as_of - timedelta(minutes=1),
        "received_at": as_of,
    }
    _validate_cost_ref(
        ref,
        instrument_id="instrument-eurusd",
        venue="forexer",
        expected_value=Decimal("0.001"),
        as_of=as_of,
        source_data_version="bars-sha256",
    )
    with pytest.raises(MetaLabelError, match="not received by the label timestamp"):
        _validate_cost_ref(
            {**ref, "received_at": as_of + timedelta(seconds=1)},
            instrument_id="instrument-eurusd",
            venue="forexer",
            expected_value=Decimal("0.001"),
            as_of=as_of,
            source_data_version="bars-sha256",
        )


def test_outcome_reference_must_match_source_data_version() -> None:
    observed_at = datetime(2026, 12, 1, 10, 1, tzinfo=UTC)
    ref = {
        "source": "broker",
        "observation_id": "quote-2",
        "instrument_id": "instrument-eurusd",
        "venue": "forexer",
        "unit": "instrument_price",
        "data_version": "another-bars-version",
        "value": "1.05",
        "observed_at": observed_at,
        "received_at": observed_at,
    }
    with pytest.raises(MetaLabelError, match="data_version"):
        _validate_price_ref(
            {"entry": ref},
            key="entry",
            expected_value=Decimal("1.05"),
            expected_observation_at=observed_at,
            instrument_id="instrument-eurusd",
            venue="forexer",
            source_data_version="bars-sha256",
        )


def test_realized_fill_references_may_arrive_after_observation_before_label_time() -> None:
    as_of = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)
    observed_at = as_of + timedelta(minutes=5)
    received_at = observed_at + timedelta(seconds=3)
    label_recorded_at = received_at + timedelta(seconds=10)
    price_ref = {
        "source": "forexer",
        "observation_id": "fill-entry-1",
        "instrument_id": "instrument-eurusd",
        "venue": "forexer",
        "unit": "instrument_price",
        "data_version": "a" * 64,
        "value": "1.05",
        "observed_at": observed_at,
        "received_at": received_at,
    }
    _validate_price_ref(
        {"entry": price_ref},
        key="entry",
        expected_value=Decimal("1.05"),
        expected_observation_at=observed_at,
        instrument_id="instrument-eurusd",
        venue="forexer",
        source_data_version="a" * 64,
        known_by=label_recorded_at,
    )
    cost_ref = {
        "source": "execution_cost_ledger",
        "observation_id": "cost-1",
        "instrument_id": "instrument-eurusd",
        "venue": "forexer",
        "unit": "fractional_return",
        "data_version": "a" * 64,
        "value": "0.001",
        "observed_at": observed_at,
        "received_at": received_at,
    }
    _validate_cost_ref(
        cost_ref,
        instrument_id="instrument-eurusd",
        venue="forexer",
        expected_value=Decimal("0.001"),
        as_of=as_of,
        source_data_version="a" * 64,
        known_by=label_recorded_at,
    )


def test_realized_outcome_reference_received_after_label_time_is_rejected() -> None:
    observed_at = datetime(2026, 12, 1, 10, 5, tzinfo=UTC)
    received_at = observed_at + timedelta(seconds=10)
    with pytest.raises(MetaLabelError, match="label timestamp"):
        _validate_price_ref(
            {
                "entry": {
                    "source": "forexer",
                    "observation_id": "fill-entry-late",
                    "instrument_id": "instrument-eurusd",
                    "venue": "forexer",
                    "unit": "instrument_price",
                    "data_version": "a" * 64,
                    "value": "1.05",
                    "observed_at": observed_at,
                    "received_at": received_at,
                }
            },
            key="entry",
            expected_value=Decimal("1.05"),
            expected_observation_at=observed_at,
            instrument_id="instrument-eurusd",
            venue="forexer",
            source_data_version="a" * 64,
            known_by=observed_at + timedelta(seconds=5),
        )
