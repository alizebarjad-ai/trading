"""Property-based invariants for risk sizing and trailing stops (docs/08 §1)."""

from __future__ import annotations

from decimal import Decimal

from aat_risk.sizing import floor_to_step, position_size, risk_per_unit
from aat_risk.trailing import apply_trailing
from hypothesis import given
from hypothesis import strategies as st

equity_st = st.decimals(min_value=Decimal("100"), max_value=Decimal("10000000"), places=2)
risk_pct_st = st.decimals(min_value=Decimal("0.01"), max_value=Decimal("0.50"), places=2)
price_st = st.decimals(min_value=Decimal("1"), max_value=Decimal("100000"), places=4)
dist_st = st.decimals(min_value=Decimal("0.0001"), max_value=Decimal("1000"), places=4)
contract_st = st.sampled_from([Decimal("1"), Decimal("100"), Decimal("1000"), Decimal("100000")])
step_st = st.sampled_from([Decimal("1"), Decimal("0.1"), Decimal("0.01"), Decimal("0.001")])


@given(equity_st, risk_pct_st, price_st, dist_st, contract_st, step_st)
def test_position_size_never_exceeds_risk_budget(
    equity: Decimal,
    risk_pct: Decimal,
    entry: Decimal,
    dist: Decimal,
    contract: Decimal,
    step: Decimal,
) -> None:
    stop = entry - dist
    qty = position_size(
        equity=equity,
        risk_pct=risk_pct,
        entry_price=entry,
        stop_price=stop,
        contract_size=contract,
        lot_step=step,
    )
    per_unit = risk_per_unit(entry_price=entry, stop_price=stop, contract_size=contract)
    budget = equity * risk_pct / Decimal("100")
    assert qty >= 0
    assert qty * per_unit <= budget
    # always a whole multiple of lot_step
    assert qty == floor_to_step(qty, step)


@given(
    st.decimals(min_value=Decimal("0"), max_value=Decimal("1000"), places=2),
    st.decimals(min_value=Decimal("0"), max_value=Decimal("1000"), places=2),
    st.sampled_from(["long", "short"]),
)
def test_trailing_stop_never_moves_away_from_price(current: Decimal, candidate: Decimal, side: str) -> None:
    new_stop = apply_trailing(current, candidate, side)
    if side == "long":
        assert new_stop >= current
    else:
        assert new_stop <= current
