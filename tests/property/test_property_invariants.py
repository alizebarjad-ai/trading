"""Property-based invariants for shared primitives."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from aat_core.contracts.signing import canonical_json
from aat_core.secrets.provider import redact
from hypothesis import given
from hypothesis import strategies as st

keys = st.text(alphabet="abcxyz_", min_size=1, max_size=6)
values = st.one_of(st.integers(-(10**6), 10**6), st.text(alphabet="abcxyz ", max_size=6), st.booleans())


@given(st.dictionaries(keys, values, max_size=8))
def test_canonical_json_is_key_order_independent(data: dict[str, Any]) -> None:
    reversed_data = dict(reversed(list(data.items())))
    assert canonical_json(data) == canonical_json(reversed_data)


@given(st.lists(st.tuples(keys, values), max_size=8))
def test_canonical_json_roundtrip(pairs: list[tuple[str, Any]]) -> None:
    data = dict(pairs)
    import json

    assert json.loads(canonical_json(data)) == data


@given(st.text(min_size=1, max_size=64))
def test_redact_never_leaks_long_secret(secret: str) -> None:
    masked = redact(secret)
    if len(secret) > 8:
        assert secret not in masked
    else:
        assert masked == "***"


@given(st.decimals(min_value=Decimal("0.00001"), max_value=Decimal("100000"), places=5))
def test_decimal_serialization_is_lossless(value: Decimal) -> None:
    import json

    assert Decimal(json.loads(canonical_json({"v": value}))["v"]) == value
