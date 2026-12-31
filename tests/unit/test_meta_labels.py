"""Tests for fee-adjusted, point-in-time MetaLearner outcome labels."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from aat_ml.meta_labels import MetaLabelError, MetaOutcomePolicy, build_meta_outcome_label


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
