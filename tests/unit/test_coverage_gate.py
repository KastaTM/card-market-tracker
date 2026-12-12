"""P02 AC-13: per-package coverage and the no-regression baseline in scripts/gates.py."""

from __future__ import annotations

import json
import os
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
    tmp_path: Path,
    report: dict[str, Any] | None,
    baseline: object = {"overall_percent": 90.0},
    on_disk: tuple[str, ...] = gates.COVERAGE_PACKAGES,
) -> gates.Context:
    for name in on_disk:
        package = tmp_path / PKG / name
        package.mkdir(parents=True, exist_ok=True)
        (package / "module.py").write_text("x = 1\n", encoding="utf-8")
    if baseline is not None:
        (tmp_path / gates.COVERAGE_BASELINE).write_text(json.dumps(baseline), encoding="utf-8")
    return gates.Context(root=tmp_path, coverage=report)


@pytest.mark.parametrize(("covered", "expected"), [(899, gates.FAIL), (900, gates.PASS)])
def test_coverage_gate_per_package(covered: int, expected: str, tmp_path: Path) -> None:
    report = _report(
        packages={"catalog": (990, 1000), "normalization": (covered, 1000), "observations": (0, 0)}
    )
    status, reason = gates.coverage_gate(_ctx(tmp_path, report))
    assert status == expected
    expected_text = "normalization 89.90%" if covered == 899 else "normalization 90.00%"
    assert expected_text in reason


@pytest.mark.parametrize(
    ("overall", "expected"),
    [
        (93.69, gates.FAIL),
        (93.6949, gates.FAIL),
        (93.6951, gates.PASS),
        (93.7, gates.PASS),
        (93.704, gates.PASS),
        (94.0, gates.PASS),
    ],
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


@pytest.mark.parametrize(("covered", "expected"), [(89994, gates.FAIL), (89996, gates.PASS)])
def test_package_compared_at_two_decimals(covered: int, expected: str, tmp_path: Path) -> None:
    report = _report(
        packages={"catalog": (covered, 100000), "normalization": (95, 100), "observations": (0, 0)}
    )
    status, reason = gates.coverage_gate(_ctx(tmp_path, report))
    assert status == expected
    assert ("catalog 89.99%" if expected == gates.FAIL else "catalog 90.00%") in reason


def test_package_on_disk_but_not_in_report_fails(tmp_path: Path) -> None:
    report = _report(packages={"catalog": (99, 100), "normalization": (95, 100)})
    status, reason = gates.coverage_gate(_ctx(tmp_path, report))
    assert status == gates.FAIL
    assert "observations: files on disk but none in the coverage report" in reason


def test_package_missing_on_disk_fails(tmp_path: Path) -> None:
    ctx = _ctx(tmp_path, _report(), on_disk=("catalog", "normalization"))
    status, reason = gates.coverage_gate(ctx)
    assert status == gates.FAIL
    assert "observations: no Python files" in reason


def test_windows_paths_are_matched(tmp_path: Path) -> None:
    win = PKG.replace("/", "\\")
    report = {
        "totals": {"percent_covered": 95.0},
        "files": {
            f"{win}\\catalog\\entities.py": _file(50, 100),
            f"{win}\\normalization\\matching.py": _file(95, 100),
            f"{win}\\observations\\__init__.py": _file(0, 0),
        },
    }
    status, reason = gates.coverage_gate(_ctx(tmp_path, report))
    assert status == gates.FAIL
    assert "catalog 50.00%" in reason


def test_repo_package_files_match_report_keys() -> None:
    """Report keys as coverage.py writes them for this repo (relative, OS separator) match."""
    files = {
        os.path.relpath(path, gates.ROOT): _file(9, 10) for path in (gates.ROOT / PKG).rglob("*.py")
    }
    for name in gates.COVERAGE_PACKAGES:
        if any((gates.ROOT / PKG / name).rglob("*.py")):
            assert gates.package_coverage(gates.ROOT, files, name) is not None


def test_lookalike_package_is_not_counted(tmp_path: Path) -> None:
    report = _report(
        packages={
            "catalog": (99, 100),
            "catalog_extra": (0, 100),
            "normalization": (95, 100),
            "observations": (0, 0),
        }
    )
    reason = gates.coverage_gate(_ctx(tmp_path, report))[1]
    assert "catalog 99.00%" in reason


def test_no_coverage_data_fails(tmp_path: Path) -> None:
    status, reason = gates.coverage_gate(_ctx(tmp_path, None))
    assert status == gates.FAIL
    assert "no coverage data" in reason


@pytest.mark.parametrize(
    ("report", "text"),
    [
        ({"files": {}}, "KeyError"),
        ({"totals": {"percent_covered": 95.0}}, "KeyError"),
        ({"totals": {"percent_covered": "95"}, "files": {}}, "not a number"),
        ({"totals": {"percent_covered": float("inf")}, "files": {}}, "not finite"),
        ({"totals": {"percent_covered": float("nan")}, "files": {}}, "not finite"),
        ({"totals": {"percent_covered": 95.0}, "files": []}, "files is not an object"),
        (
            {
                "totals": {"percent_covered": 95.0},
                "files": {f"{PKG}/catalog/m.py": {"summary": {"covered_lines": 1}}},
            },
            "KeyError",
        ),
    ],
)
def test_malformed_coverage_report_fails(report: dict[str, Any], text: str, tmp_path: Path) -> None:
    status, reason = gates.coverage_gate(_ctx(tmp_path, report))
    assert status == gates.FAIL
    assert "malformed coverage data" in reason
    assert text in reason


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
