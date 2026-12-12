"""AC-10: the in-process metric catalog matches context §6.6 exactly."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from card_market_tracker.infrastructure.metrics import CATALOG, Counter, Histogram, MetricKind

CONTEXT = Path(__file__).resolve().parents[2] / "docs" / "context.md"


def _context_metric_names() -> set[str]:
    text = CONTEXT.read_text(encoding="utf-8")
    line = next(ln for ln in text.splitlines() if ln.startswith("- Baseline metrics:"))
    return set(re.findall(r"`([a-z_]+)`", line))


def test_metric_catalog_matches_context() -> None:
    names = _context_metric_names()
    assert len(names) == 11
    assert set(CATALOG) == names


def test_kinds_follow_naming() -> None:
    for name, metric in CATALOG.items():
        expected = MetricKind.COUNTER if name.endswith("_total") else MetricKind.HISTOGRAM
        assert metric.kind is expected, name


def test_counter_counts_per_label_set() -> None:
    counter = Counter("demo_total", "demo")
    counter.inc(source="a")
    counter.inc(2, source="a")
    counter.inc(source="b")
    assert counter.value(source="a") == 3
    assert counter.value(source="b") == 1
    assert counter.value(source="c") == 0


def test_counter_rejects_negative() -> None:
    with pytest.raises(ValueError):
        Counter("demo_total", "demo").inc(-1)


def test_histogram_tracks_count_sum_and_buckets() -> None:
    histogram = Histogram("demo_seconds", "demo", buckets=(0.1, 1.0))
    histogram.observe(0.05, adapter="x")
    histogram.observe(0.5, adapter="x")
    histogram.observe(5.0, adapter="x")
    snapshot = histogram.snapshot(adapter="x")
    assert snapshot.count == 3
    assert snapshot.total == pytest.approx(5.55)
    assert snapshot.bucket_counts == (1, 2, 3)  # cumulative: <=0.1, <=1.0, +Inf


def test_adapter_duration_buckets_reach_one_hour() -> None:
    histogram = CATALOG["adapter_duration_seconds"]
    assert isinstance(histogram, Histogram)
    assert histogram.buckets[-1] == 3600.0
    assert set(histogram.buckets) > {60.0, 300.0, 900.0, 1800.0}
