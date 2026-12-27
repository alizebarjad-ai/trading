"""Shadow evaluation: run strategies in shadow mode without real execution.

Compares predicted outcomes against actual market outcomes to assess
strategy quality before live deployment.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class ShadowTrade:
    symbol: str
    direction: str
    entry_ts: str
    predicted_exit: str
    actual_exit: str | None = None
    predicted_pnl: float = 0.0
    actual_pnl: float | None = None
    deviation: float | None = None


@dataclass(frozen=True)
class ShadowReport:
    total_signals: int
    executed_signals: int
    prediction_accuracy: float
    avg_deviation: float
    max_deviation: float
    trades: list[ShadowTrade] = field(default_factory=list)


def shadow_evaluate(
    predictions: list[dict[str, Any]],
    actuals: list[dict[str, Any]],
) -> ShadowReport:
    """Compare shadow predictions against actual outcomes."""
    trades: list[ShadowTrade] = []
    deviations: list[float] = []
    correct = 0
    for pred, actual in zip(predictions, actuals, strict=False):
        pred_pnl = float(pred.get("predicted_pnl", 0.0))
        actual_pnl = float(actual.get("actual_pnl", 0.0)) if actual.get("actual_pnl") is not None else None
        dev = (actual_pnl - pred_pnl) if actual_pnl is not None else None
        if dev is not None:
            deviations.append(dev)
        if actual_pnl is not None and (pred_pnl > 0) == (actual_pnl > 0):
            correct += 1
        trades.append(
            ShadowTrade(
                symbol=str(pred.get("symbol", "")),
                direction=str(pred.get("direction", "")),
                entry_ts=str(pred.get("entry_ts", "")),
                predicted_exit=str(pred.get("predicted_exit", "")),
                actual_exit=str(actual.get("actual_exit", "")) if actual.get("actual_exit") else None,
                predicted_pnl=pred_pnl,
                actual_pnl=actual_pnl,
                deviation=dev,
            )
        )
    n = len(predictions)
    accuracy = correct / n if n > 0 else 0.0
    avg_dev = sum(deviations) / len(deviations) if deviations else 0.0
    max_dev = max((abs(d) for d in deviations), default=0.0)
    return ShadowReport(
        total_signals=n,
        executed_signals=len(actuals),
        prediction_accuracy=round(accuracy, 6),
        avg_deviation=round(avg_dev, 6),
        max_deviation=round(max_dev, 6),
        trades=trades,
    )


def shadow_summary(report: ShadowReport) -> dict[str, Any]:
    """Summarize shadow evaluation results."""
    return {
        "total_signals": report.total_signals,
        "executed_signals": report.executed_signals,
        "prediction_accuracy": report.prediction_accuracy,
        "avg_deviation": report.avg_deviation,
        "max_deviation": report.max_deviation,
        "pass": report.prediction_accuracy >= 0.5 and report.avg_deviation >= -0.01,
    }
