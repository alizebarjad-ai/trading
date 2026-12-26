"""Generated smoke test for the strategy artifact."""

from strategy import TradingStrategy


def test_manifest_has_entrypoint() -> None:
    strategy = TradingStrategy({})
    assert strategy.manifest()["entrypoint"] == "strategy.py:TradingStrategy"
