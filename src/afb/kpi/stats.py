"""Spread inside a run and across seeds (spec Section 6.3)."""

from __future__ import annotations

import random
import statistics
from collections.abc import Sequence
from typing import Any

RESAMPLES = 10_000


def percentile(values: Sequence[float], p: float) -> float:
    """Linear interpolation between the closest ranks, as numpy does by default."""
    ordered = sorted(values)
    at = (len(ordered) - 1) * p / 100
    low = int(at)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (at - low)


def summary(values: Sequence[float]) -> dict[str, float]:
    """The measured iterations of one run."""
    return {"mean": statistics.fmean(values)} | {
        f"p{p}": percentile(values, p) for p in (50, 95, 99)
    }


def bootstrap_ci95(values: Sequence[float]) -> tuple[float, float]:
    """95% confidence interval of the mean, always from the same resamples."""
    rng = random.Random(0)
    means = [statistics.fmean(rng.choices(values, k=len(values))) for _ in range(RESAMPLES)]
    return percentile(means, 2.5), percentile(means, 97.5)


def spread(values: Sequence[float]) -> dict[str, Any]:
    """The run means of one scenario across its seeds."""
    mean, several = statistics.fmean(values), len(values) > 1
    stdev = statistics.stdev(values) if several else None
    return {
        "n": len(values),
        "mean": mean,
        "stdev": stdev,
        "cv": stdev / mean if stdev is not None else None,
        "min": min(values),
        "max": max(values),
        "ci95": bootstrap_ci95(values) if several else None,
    }
