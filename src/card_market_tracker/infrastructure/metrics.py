"""In-process metric catalog: exactly the context §6.6 baseline (AC-10).

Counters and histograms live in memory only; no exporter yet (TECHNICAL_DEBT).
"""

from __future__ import annotations

import bisect
import threading
from dataclasses import dataclass
from enum import StrEnum
from itertools import accumulate

Labels = tuple[tuple[str, str], ...]
DEFAULT_BUCKETS = (0.1, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0, 60.0)
ADAPTER_DURATION_BUCKETS = (*DEFAULT_BUCKETS, 300.0, 900.0, 1800.0, 3600.0)


class MetricKind(StrEnum):
    COUNTER = "counter"
    HISTOGRAM = "histogram"


def _key(labels: dict[str, str]) -> Labels:
    return tuple(sorted(labels.items()))


class Counter:
    kind = MetricKind.COUNTER

    def __init__(self, name: str, description: str) -> None:
        self.name, self.description = name, description
        self._values: dict[Labels, float] = {}
        self._lock = threading.Lock()

    def inc(self, amount: float = 1.0, **labels: str) -> None:
        if amount < 0:
            raise ValueError(f"{self.name}: counters only go up")
        with self._lock:
            key = _key(labels)
            self._values[key] = self._values.get(key, 0.0) + amount

    def value(self, **labels: str) -> float:
        return self._values.get(_key(labels), 0.0)

    def samples(self) -> list[dict[str, object]]:
        with self._lock:
            return [{"labels": dict(k), "value": v} for k, v in sorted(self._values.items())]


@dataclass(frozen=True)
class HistogramSnapshot:
    count: int
    total: float
    bucket_counts: tuple[int, ...]  # cumulative, last entry is +Inf


class Histogram:
    kind = MetricKind.HISTOGRAM

    def __init__(
        self, name: str, description: str, buckets: tuple[float, ...] = DEFAULT_BUCKETS
    ) -> None:
        self.name, self.description, self.buckets = name, description, tuple(sorted(buckets))
        self._counts: dict[Labels, list[int]] = {}
        self._sums: dict[Labels, float] = {}
        self._lock = threading.Lock()

    def observe(self, value: float, **labels: str) -> None:
        with self._lock:
            key = _key(labels)
            counts = self._counts.setdefault(key, [0] * (len(self.buckets) + 1))
            counts[bisect.bisect_left(self.buckets, value)] += 1
            self._sums[key] = self._sums.get(key, 0.0) + value

    def snapshot(self, **labels: str) -> HistogramSnapshot:
        key = _key(labels)
        counts = self._counts.get(key, [0] * (len(self.buckets) + 1))
        cumulative = tuple(accumulate(counts))
        return HistogramSnapshot(cumulative[-1], self._sums.get(key, 0.0), cumulative)

    def samples(self) -> list[dict[str, object]]:
        with self._lock:
            keys = sorted(self._counts)
        return [
            {"labels": dict(key), "count": snap.count, "sum": round(snap.total, 3)}
            for key in keys
            for snap in [self.snapshot(**dict(key))]
        ]


_COUNTERS = {
    "collector_runs_total": "Collector runs started",
    "collector_failures_total": "Collector runs that failed",
    "provider_requests_total": "Requests sent to external providers",
    "provider_errors_total": "Provider requests that failed",
    "products_processed_total": "Products processed by the pipeline",
    "new_products_detected_total": "Products seen for the first time",
    "observations_created_total": "Observations stored",
    "anomalies_flagged_total": "Observations flagged ANOMALOUS_INPUT",
    "opportunities_detected_total": "Opportunities detected",
    "alerts_sent_total": "Alerts delivered",
}

CATALOG: dict[str, Counter | Histogram] = {
    **{name: Counter(name, text) for name, text in _COUNTERS.items()},
    # Runs last up to 45 min (delta) or 14 h (full import): buckets reach 1 h (ADR-0005).
    "adapter_duration_seconds": Histogram(
        "adapter_duration_seconds", "Adapter run duration", buckets=ADAPTER_DURATION_BUCKETS
    ),
}


def snapshot() -> dict[str, list[dict[str, object]]]:
    """Every §6.6 metric with its current samples: the `metrics_snapshot` log event (PSC-06)."""
    return {name: metric.samples() for name, metric in CATALOG.items()}
