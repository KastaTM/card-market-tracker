"""P02 AC-13: per-package coverage and the no-regression baseline in scripts/gates.py."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import gates
import pytest

PKG = "src/card_market_tracker"


def _file(covered: int, total: int) -> dict[str, Any]:
    """One coverage.py JSON file entry; statements and branches split like the real report."""
    branches = total // 4
    covered_branches = min(covered, branches)
    return {
        "summary": {
            "covered_lines": covered - covered_branches,
            "num_statements": total - branches,
            "covered_branches": covered_branches,
            "num_branches": branches,
        }
    }


def _report(
    overall: float = 95.0, packages: dict[str, tuple[int, int]] | None = None
) -> dict[str, Any]:
    if packages is None:
        packages = {"catalog": (99, 100), "normalization": (95, 100), "observations": (0, 0)}
    files = {f"{PKG}/{name}/module.py": _file(*counts) for name, counts in packages.items()}
    files["scripts/gates.py"] = _file(10, 10)
    return {"totals": {"percent_covered": overall}, "files": files}


def _ctx(
    tmp_path: Path, report: dict[str, Any] | None, baseline: object = {"overall_percent": 90.0}
) -> gates.Context:
    if baseline is not None:
        (tmp_path / gates.COVERAGE_BASELINE).write_text(json.dumps(baseline), encoding="utf-8")
    return gates.Context(root=tmp_path, coverage=report)


@pytest.mark.parametrize(("covered", "expected"), [(899, gates.FAIL), (900, gates.PASS)])
def test_coverage_gate_per_package(covered: int, expected: str, tmp_path: Path) -> None:
    report = _report(packages={"catalog": (990, 1000), "normalization": (covered, 1000)})
    status, reason = gates.coverage_gate(_ctx(tmp_path, report))
    assert status == expected
    expected_text = "normalization 89.90%" if covered == 899 else "normalization 90.00%"
    assert expected_text in reason


@pytest.mark.parametrize(
    ("overall", "expected"),
    [(93.69, gates.FAIL), (93.7, gates.PASS), (93.704, gates.PASS), (94.0, gates.PASS)],
)
def test_coverage_gate_no_regression(overall: float, expected: str, tmp_path: Path) -> None:
    ctx = _ctx(tmp_path, _report(overall=overall), baseline={"overall_percent": 93.7})
    status, reason = gates.coverage_gate(ctx)
    assert status == expected
    assert "baseline 93.70%" in reason


@pytest.mark.parametrize(("overall", "expected"), [(79.99, gates.FAIL), (80.0, gates.PASS)])
def test_coverage_gate_overall_minimum(overall: float, expected: str, tmp_path: Path) -> None:
    ctx = _ctx(tmp_path, _report(overall=overall), baseline={"overall_percent": 50.0})
    assert gates.coverage_gate(ctx)[0] == expected


def test_coverage_reason_lists_each_package(tmp_path: Path) -> None:
    status, reason = gates.coverage_gate(_ctx(tmp_path, _report()))
    assert status == gates.PASS
    assert "catalog 99.00%" in reason
    assert "normalization 95.00%" in reason
    assert "observations skipped (no measured code)" in reason


def test_missing_package_is_skipped_and_named(tmp_path: Path) -> None:
    report = _report(packages={"catalog": (99, 100)})
    status, reason = gates.coverage_gate(_ctx(tmp_path, report))
    assert status == gates.PASS
    assert "normalization skipped (no measured code)" in reason
    assert "observations skipped (no measured code)" in reason


def test_windows_paths_are_matched(tmp_path: Path) -> None:
    report = {
        "totals": {"percent_covered": 95.0},
        "files": {"src\\card_market_tracker\\catalog\\entities.py": _file(50, 100)},
    }
    status, reason = gates.coverage_gate(_ctx(tmp_path, report))
    assert status == gates.FAIL
    assert "catalog 50.00%" in reason


def test_lookalike_package_is_not_counted(tmp_path: Path) -> None:
    report = _report(packages={"catalog": (99, 100), "catalog_extra": (0, 100)})
    reason = gates.coverage_gate(_ctx(tmp_path, report))[1]
    assert "catalog 99.00%" in reason


def test_no_coverage_data_fails(tmp_path: Path) -> None:
    status, reason = gates.coverage_gate(_ctx(tmp_path, None))
    assert status == gates.FAIL
    assert "no coverage data" in reason


@pytest.mark.parametrize(
    "baseline",
    [
        None,
        "not json {",
        {"overall": 90.0},
        {"overall_percent": "90"},
        {"overall_percent": True},
        {"overall_percent": 100.5},
        {"overall_percent": -1},
        {"overall_percent": 90.123},
    ],
)
def test_invalid_baseline_fails(baseline: object, tmp_path: Path) -> None:
    if isinstance(baseline, str):
        (tmp_path / gates.COVERAGE_BASELINE).write_text(baseline, encoding="utf-8")
        baseline = None
    status, reason = gates.coverage_gate(_ctx(tmp_path, _report(), baseline=baseline))
    assert status == gates.FAIL
    assert gates.COVERAGE_BASELINE in reason


def test_committed_baseline_is_valid() -> None:
    baseline = gates.read_coverage_baseline(gates.ROOT)
    assert gates.COVERAGE_MIN <= baseline <= 100.0
