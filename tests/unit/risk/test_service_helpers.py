"""Unit tests for Risk Kernel service helpers: sessions and portfolio check."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import UUID

from aat_risk.context_loader import session_is_open
from aat_risk_service.schemas import PortfolioCheckRequest
from aat_risk_service.service import check_portfolio

from tests.unit.risk.risk_helpers import NOW, make_policy

PORTFOLIO_ID = UUID("00000000-0000-0000-0000-000000000402")


def test_session_rules_per_asset_class() -> None:
    # Thursday 15:00 UTC: equity/etf/forex open, crypto always open
    assert NOW.weekday() == 3
    assert session_is_open("crypto", NOW) is True
    assert session_is_open("forex", NOW) is True
    assert session_is_open("equity", NOW) is True
    assert session_is_open("etf", NOW) is True
    # 21:00 UTC is after the US cash session
    assert session_is_open("equity", NOW.replace(hour=21)) is False
    # Saturday 15:00 UTC: forex and equity closed, crypto open
    saturday = datetime(2026, 12, 26, 15, 0, tzinfo=UTC)
    assert saturday.weekday() == 5
    assert session_is_open("forex", saturday) is False
    assert session_is_open("equity", saturday) is False
    assert session_is_open("crypto", saturday) is True


def _request(**overrides: object) -> PortfolioCheckRequest:
    data: dict[str, object] = {
        "portfolio_id": PORTFOLIO_ID,
        "target_weights": {"AAPL": Decimal("0.1"), "MSFT": Decimal("0.1")},
    }
    data.update(overrides)
    return PortfolioCheckRequest(**data)  # type: ignore[arg-type]


def test_portfolio_check_approves_concentrated_safe_weights() -> None:
    result = check_portfolio(_request(), make_policy(), now=NOW)
    assert result.verdict == "approve"
    assert result.reason_codes == []
    assert all(c.result in {"pass", "resize"} for c in result.checks)


def test_portfolio_check_rejects_instrument_concentration() -> None:
    result = check_portfolio(_request(target_weights={"AAPL": Decimal("0.25")}), make_policy(), now=NOW)
    assert result.verdict == "reject"
    assert result.reason_codes == ["R016"]
    reject = next(c for c in result.checks if c.result == "reject")
    assert reject.detail == "R016_INSTRUMENT_CONCENTRATION"


def test_portfolio_check_rejects_family_concentration() -> None:
    result = check_portfolio(
        _request(
            target_weights={
                "AAPL": Decimal("0.15"),
                "MSFT": Decimal("0.15"),
                "SPY": Decimal("0.15"),
            },
            instrument_families={
                "AAPL": "trend_following",
                "MSFT": "trend_following",
                "SPY": "trend_following",
            },
        ),
        make_policy(),
        now=NOW,
    )
    assert result.verdict == "reject"
    assert result.reason_codes == ["R016"]
    reject = next(c for c in result.checks if c.result == "reject")
    assert reject.detail == "R016_FAMILY_CONCENTRATION"


def test_portfolio_check_rejects_correlated_cluster() -> None:
    result = check_portfolio(
        _request(
            target_weights={"AAPL": Decimal("0.2"), "MSFT": Decimal("0.2"), "SPY": Decimal("0.1")},
            correlation_clusters=[["AAPL", "MSFT", "SPY"]],
        ),
        make_policy(),
        now=NOW,
    )
    assert result.verdict == "reject"
    assert result.reason_codes == ["R017"]


def test_portfolio_check_rejects_leverage_above_cash_only_cap() -> None:
    result = check_portfolio(
        _request(
            target_weights={
                "AAPL": Decimal("0.15"),
                "MSFT": Decimal("0.15"),
                "SPY": Decimal("0.15"),
                "QQQ": Decimal("0.15"),
                "BTC-USD": Decimal("0.15"),
                "ETH-USD": Decimal("0.15"),
                "EURUSD": Decimal("0.15"),
            }
        ),
        make_policy(),
        now=NOW,
    )
    assert result.verdict == "reject"
    assert "R015" in result.reason_codes


def test_portfolio_check_boundary_equal_to_cap_passes() -> None:
    result = check_portfolio(_request(target_weights={"AAPL": Decimal("0.20")}), make_policy(), now=NOW)
    assert result.verdict == "approve"

    exactly_cap = check_portfolio(
        _request(
            target_weights={"AAPL": Decimal("0.40")},
            correlation_clusters=[["AAPL"]],
        ),
        make_policy(),
        now=NOW,
    )
    assert exactly_cap.reason_codes == ["R016"]

    cluster_boundary = check_portfolio(
        _request(
            target_weights={"AAPL": Decimal("0.20"), "MSFT": Decimal("0.20")},
            correlation_clusters=[["AAPL", "MSFT"]],
        ),
        make_policy(),
        now=NOW,
    )
    assert cluster_boundary.verdict == "approve"


def test_portfolio_check_negative_weight_is_invalid() -> None:
    import pytest
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        _request(target_weights={"AAPL": Decimal("-0.1")})


def test_portfolio_check_checked_at_uses_injected_clock() -> None:
    later = NOW + timedelta(seconds=12)
    result = check_portfolio(_request(), make_policy(), now=later)
    assert result.checked_at == later
