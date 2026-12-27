"""Drift detection: data drift, concept drift, and performance drift.

All computations are causal (no look-ahead). Monitors feature distributions
and model performance over time to detect degradation.
"""

from __future__ import annotations

import math
import statistics
from typing import Any


def population_stability_index(
    reference: list[float],
    current: list[float],
    n_bins: int = 10,
) -> float:
    """Population Stability Index (PSI) for detecting data drift.

    PSI < 0.1: no significant change
    0.1 <= PSI < 0.25: moderate change
    PSI >= 0.25: significant change
    """
    if not reference or not current:
        return 0.0
    # Create bins from reference
    sorted_ref = sorted(reference)
    n = len(sorted_ref)
    bin_edges: list[float] = []
    for i in range(1, n_bins):
        idx = int(n * i / n_bins)
        idx = min(idx, n - 1)
        bin_edges.append(sorted_ref[idx])
    bin_edges = sorted(set(bin_edges))
    if not bin_edges:
        return 0.0

    def _bin_counts(data: list[float], edges: list[float]) -> list[float]:
        counts = [0.0] * (len(edges) + 1)
        for v in data:
            placed = False
            for j, edge in enumerate(edges):
                if v <= edge:
                    counts[j] += 1
                    placed = True
                    break
            if not placed:
                counts[-1] += 1
        total = len(data)
        return [c / total if total > 0 else 1e-6 for c in counts]

    ref_pct = _bin_counts(reference, bin_edges)
    cur_pct = _bin_counts(current, bin_edges)
    psi = 0.0
    for rp, cp in zip(ref_pct, cur_pct, strict=False):
        rp = max(rp, 1e-6)
        cp = max(cp, 1e-6)
        psi += (cp - rp) * math.log(cp / rp)
    return round(psi, 6)


def ks_statistic(reference: list[float], current: list[float]) -> float:
    """Kolmogorov-Smirnov statistic for two samples."""
    if not reference or not current:
        return 0.0
    ref_sorted = sorted(reference)
    cur_sorted = sorted(current)
    n1 = len(ref_sorted)
    n2 = len(cur_sorted)
    # Merge and compute max difference in CDFs
    all_vals = sorted(set(ref_sorted + cur_sorted))
    max_diff = 0.0
    for v in all_vals:
        cdf1 = sum(1 for x in ref_sorted if x <= v) / n1
        cdf2 = sum(1 for x in cur_sorted if x <= v) / n2
        diff = abs(cdf1 - cdf2)
        if diff > max_diff:
            max_diff = diff
    return round(max_diff, 6)


def performance_drift(
    reference_returns: list[float],
    current_returns: list[float],
) -> dict[str, Any]:
    """Detect performance drift by comparing return distributions."""
    if not reference_returns or not current_returns:
        return {"drift_detected": False, "psi": 0.0, "ks": 0.0, "severity": "none"}
    psi = population_stability_index(reference_returns, current_returns)
    ks = ks_statistic(reference_returns, current_returns)
    ref_mean = statistics.mean(reference_returns)
    cur_mean = statistics.mean(current_returns)
    ref_std = statistics.stdev(reference_returns) if len(reference_returns) > 1 else 1e-9
    mean_shift = (cur_mean - ref_mean) / max(ref_std, 1e-9)
    if psi >= 0.25 or ks > 0.3 or abs(mean_shift) > 2.0:
        severity = "high"
        drift = True
    elif psi >= 0.1 or ks > 0.15 or abs(mean_shift) > 1.0:
        severity = "moderate"
        drift = True
    else:
        severity = "low"
        drift = False
    return {
        "drift_detected": drift,
        "psi": psi,
        "ks": ks,
        "mean_shift": round(mean_shift, 4),
        "severity": severity,
    }


def drift_report(
    reference: dict[str, list[float]],
    current: dict[str, list[float]],
) -> dict[str, Any]:
    """Comprehensive drift report across multiple features."""
    results: dict[str, Any] = {}
    all_drift = False
    max_severity = "none"
    severity_order = {"none": 0, "low": 1, "moderate": 2, "high": 3}
    for feature in reference:
        if feature in current:
            r = performance_drift(reference[feature], current[feature])
            results[feature] = r
            if r["drift_detected"]:
                all_drift = True
            if severity_order.get(r["severity"], 0) > severity_order.get(max_severity, 0):
                max_severity = r["severity"]
    return {
        "features": results,
        "drift_detected": all_drift,
        "max_severity": max_severity,
        "feature_count": len(results),
    }
