"""Tests for independent feed-disruption detector."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from aat_risk.rules import feed_disruption_detected

from .risk_helpers import BAR_TS, NOW, make_ctx, make_policy


def test_no_disruption_when_fresh() -> None:
    ctx = make_ctx(last_bar_ts=BAR_TS, now=BAR_TS + timedelta(seconds=5), timeframe_seconds=3600)
    policy = make_policy(feed_staleness_threshold_bars=5)
    assert feed_disruption_detected(ctx, policy) is False


def test_disruption_when_stale() -> None:
    ctx = make_ctx(last_bar_ts=BAR_TS, now=BAR_TS + timedelta(hours=10), timeframe_seconds=3600)
    policy = make_policy(feed_staleness_threshold_bars=5)
    assert feed_disruption_detected(ctx, policy) is True


def test_disruption_when_no_bar() -> None:
    ctx = make_ctx(last_bar_ts=None, now=NOW)
    policy = make_policy()
    assert feed_disruption_detected(ctx, policy) is True


def test_disruption_disabled_threshold_zero_timeframe() -> None:
    ctx = make_ctx(last_bar_ts=BAR_TS, now=BAR_TS + timedelta(hours=10), timeframe_seconds=0)
    policy = make_policy()
    assert feed_disruption_detected(ctx, policy) is False


def test_policy_flag_default_true() -> None:
    policy = make_policy()
    assert policy.feed_disruption_flatten is True
    assert policy.feed_staleness_threshold_bars == 5
