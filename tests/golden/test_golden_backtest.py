"""Golden backtest: fixed data/params/cost must reproduce the stored fingerprint (docs/07 §4)."""

from __future__ import annotations

import json
import math
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

from aat_data.canonical import Bar
from aat_strategy_lab.costs import load_cost_model
from aat_strategy_lab.engine import result_fingerprint, run_backtest
from aat_strategy_lab.generator import generate_strategy_code, spec_from_family, validate_params

GOLDEN_PATH = Path(__file__).with_name("strategy_golden.json")


def _bars() -> list[Bar]:
    t = datetime(2024, 1, 1, tzinfo=UTC)
    price = 100.0
    bars: list[Bar] = []
    for i in range(300):
        price *= 1.0 + 0.0015 + 0.006 * math.sin(i / 9.0) + 0.004 * math.sin(i / 3.7)
        bars.append(
            Bar(
                ts=t + timedelta(days=i + 1),
                open=Decimal(str(round(price * 0.999, 4))),
                high=Decimal(str(round(price * 1.003, 4))),
                low=Decimal(str(round(price * 0.997, 4))),
                close=Decimal(str(round(price, 4))),
                volume=Decimal("100000"),
            )
        )
    return bars


def test_golden_backtest_fingerprint() -> None:
    expected = json.loads(GOLDEN_PATH.read_text(encoding="utf-8"))
    spec = spec_from_family("golden_breakout", "breakout", "equity")
    params = validate_params(
        spec.template, {"lookback": 15, "ema_exit": 15, "risk_per_trade": 0.01, "max_bars": 20}
    )
    params["strategy_family"] = spec.family
    source = generate_strategy_code(spec)
    result = run_backtest(
        {"GOLD": _bars()}, source, params, load_cost_model("equity"), data_version="golden-v1"
    )
    print(
        "GOLDEN_METRICS="
        + json.dumps(
            {
                key: result.metrics[key]
                for key in (
                    "num_trades",
                    "total_return",
                    "sharpe",
                    "profit_factor",
                    "win_rate",
                    "max_drawdown",
                    "expectancy",
                    "gross_profit",
                    "gross_loss",
                )
            },
            sort_keys=True,
        )
    )
    actual_fingerprint = result_fingerprint(result)
    assert actual_fingerprint == expected["fingerprint"], {
        "expected_fingerprint": expected["fingerprint"],
        "actual_fingerprint": actual_fingerprint,
        "num_trades": result.metrics["num_trades"],
        "total_return": result.metrics["total_return"],
        "metrics": {
            key: result.metrics[key]
            for key in (
                "num_trades",
                "total_return",
                "sharpe",
                "profit_factor",
                "win_rate",
                "max_drawdown",
                "expectancy",
            )
        },
    }
    assert result.metrics["num_trades"] == expected["num_trades"]
    assert round(float(result.metrics["total_return"]), 6) == expected["total_return"]
