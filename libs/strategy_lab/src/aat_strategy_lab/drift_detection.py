"""Strategy-lab compatibility exports for shared drift statistics."""

from aat_core.drift import (
    drift_report,
    ks_statistic,
    performance_drift,
    population_stability_index,
)

__all__ = [
    "drift_report",
    "ks_statistic",
    "performance_drift",
    "population_stability_index",
]
