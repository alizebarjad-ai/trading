"""Drift detection: data drift, concept drift, and performance drift.

The monitor is fail-closed: absent or undersized samples are reported as
insufficient evidence, never as proof that drift is absent. Inputs must be
finite numeric observations and all comparisons are causal.
"""

from __future__ import annotations

import bisect
import math
import statistics
from typing import Any


def _validated_sample(values: list[float], name: str) -> list[float]:
    if not isinstance(values, list) or not values:
        raise ValueError(f"{name} sample must be a non-empty list")
    result: list[float] = []
    for index, value in enumerate(values):
        if isinstance(value, bool) or not isinstance(value, int | float):
            raise ValueError(f"{name}[{index}] must be numeric")
        number = float(value)
        if not math.isfinite(number):
            raise ValueError(f"{name}[{index}] must be finite")
        result.append(number)
    return result


def population_stability_index(
    reference: list[float],
    current: list[float],
    n_bins: int = 10,
) -> float:
    """Population Stability Index (PSI) using quantile edges from reference."""
    ref = _validated_sample(reference, "reference")
    cur = _validated_sample(current, "current")
    if isinstance(n_bins, bool) or not isinstance(n_bins, int) or n_bins < 2:
        raise ValueError("n_bins must be an integer >= 2")
    sorted_ref = sorted(ref)
    edges = sorted(
        {
            sorted_ref[min(int(len(sorted_ref) * i / n_bins), len(sorted_ref) - 1)]
            for i in range(1, n_bins)
        }
    )

    def _bin_counts(data: list[float]) -> list[float]:
        counts = [0] * (len(edges) + 1)
        for value in data:
            counts[bisect.bisect_left(edges, value)] += 1
        return [count / len(data) for count in counts]

    ref_pct, cur_pct = _bin_counts(ref), _bin_counts(cur)
    epsilon = 1e-6
    psi = sum(
        (max(cp, epsilon) - max(rp, epsilon))
        * math.log(max(cp, epsilon) / max(rp, epsilon))
        for rp, cp in zip(ref_pct, cur_pct, strict=True)
    )
    return round(psi, 6)


def ks_statistic(reference: list[float], current: list[float]) -> float:
    """Two-sample Kolmogorov-Smirnov distance in O(n log n)."""
    ref = sorted(_validated_sample(reference, "reference"))
    cur = sorted(_validated_sample(current, "current"))
    values = sorted(set(ref).union(cur))
    n_ref, n_cur = len(ref), len(cur)
    distance = max(
        abs(
            bisect.bisect_right(ref, value) / n_ref
            - bisect.bisect_right(cur, value) / n_cur
        )
        for value in values
    )
    return round(distance, 6)


def performance_drift(
    reference_returns: list[float],
    current_returns: list[float],
    *,
    min_sample_size: int = 20,
) -> dict[str, Any]:
    """Compare return distributions; insufficient evidence is explicitly inconclusive."""
    if (
        isinstance(min_sample_size, bool)
        or not isinstance(min_sample_size, int)
        or min_sample_size < 2
    ):
        raise ValueError("min_sample_size must be an integer >= 2")
    if not reference_returns or not current_returns:
        return {
            "status": "insufficient_data",
            "drift_detected": None,
            "psi": None,
            "ks": None,
            "mean_shift": None,
            "severity": "insufficient_data",
            "reference_n": len(reference_returns),
            "current_n": len(current_returns),
        }
    reference = _validated_sample(reference_returns, "reference_returns")
    current = _validated_sample(current_returns, "current_returns")
    if len(reference) < min_sample_size or len(current) < min_sample_size:
        return {
            "status": "insufficient_data",
            "drift_detected": None,
            "psi": None,
            "ks": None,
            "mean_shift": None,
            "severity": "insufficient_data",
            "reference_n": len(reference),
            "current_n": len(current),
        }
    psi = population_stability_index(reference, current)
    ks = ks_statistic(reference, current)
    ref_mean, cur_mean = statistics.mean(reference), statistics.mean(current)
    mean_shift = (cur_mean - ref_mean) / max(statistics.stdev(reference), 1e-9)
    if psi >= 0.25 or ks > 0.3 or abs(mean_shift) > 2.0:
        severity, drift = "high", True
    elif psi >= 0.1 or ks > 0.15 or abs(mean_shift) > 1.0:
        severity, drift = "moderate", True
    else:
        severity, drift = "low", False
    return {
        "status": "evaluated",
        "drift_detected": drift,
        "psi": psi,
        "ks": ks,
        "mean_shift": round(mean_shift, 4),
        "severity": severity,
        "reference_n": len(reference),
        "current_n": len(current),
    }


def drift_report(
    reference: dict[str, list[float]],
    current: dict[str, list[float]],
    *,
    min_sample_size: int = 20,
) -> dict[str, Any]:
    """Report feature drift and preserve inconclusive or missing feature states."""
    if not isinstance(reference, dict) or not isinstance(current, dict):
        raise ValueError("reference and current must be feature-to-sample mappings")
    results: dict[str, Any] = {}
    for feature in sorted(set(reference).union(current)):
        if feature not in reference or feature not in current:
            results[feature] = {
                "status": "insufficient_data",
                "drift_detected": None,
                "psi": None,
                "ks": None,
                "mean_shift": None,
                "severity": "insufficient_data",
                "reason": "feature missing from reference or current window",
            }
        else:
            results[feature] = performance_drift(
                reference[feature],
                current[feature],
                min_sample_size=min_sample_size,
            )
    evaluated = [item for item in results.values() if item["status"] == "evaluated"]
    severity_order = {"low": 1, "moderate": 2, "high": 3}
    max_severity = (
        max((item["severity"] for item in evaluated), key=severity_order.get)
        if evaluated
        else "insufficient_data"
    )
    detected = any(item["drift_detected"] is True for item in evaluated) if evaluated else None
    return {
        "features": results,
        "status": "evaluated" if evaluated else "insufficient_data",
        "drift_detected": detected,
        "max_severity": max_severity,
        "feature_count": len(evaluated),
        "insufficient_feature_count": len(results) - len(evaluated),
    }
