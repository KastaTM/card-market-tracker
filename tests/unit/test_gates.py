"""AC-04: scripts/gates.py statuses, report schema and exit code."""

from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path
from subprocess import CompletedProcess
from typing import Any

import gates
import pytest


def _gate(name: str, status: str, reason: str = "") -> gates.Gate:
    return gates.Gate(name, lambda ctx: (status, reason), lambda: "fake 1.0")


def _boom(ctx: gates.Context) -> tuple[str, str]:
    raise RuntimeError("tool crashed")


def _run(tmp_path: Path, selected: list[gates.Gate], *argv: str) -> tuple[int, dict[str, Any]]:
    code = gates.main(list(argv), gates=selected, root=tmp_path, out_dir=tmp_path)
    return code, json.loads((tmp_path / "gates.json").read_text(encoding="utf-8"))


def test_records_pass_fail_and_na(tmp_path: Path) -> None:
    selected = [_gate("a", gates.PASS), _gate("b", gates.FAIL, "bad"), _gate("c", gates.NA, "why")]
    _, report = _run(tmp_path, selected)
    assert [(g["name"], g["status"]) for g in report["gates"]] == [
        ("a", "PASS"),
        ("b", "FAIL"),
        ("c", "N/A"),
    ]


def test_json_schema(tmp_path: Path) -> None:
    _, report = _run(tmp_path, [_gate("a", gates.PASS)])
    assert set(report) == {"git_sha", "timestamp_utc", "gates"}
    assert datetime.fromisoformat(report["timestamp_utc"]).utcoffset() is not None
    gate = report["gates"][0]
    assert set(gate) == {"name", "status", "reason", "duration_s", "tool_version"}
    assert isinstance(gate["duration_s"], float)
    assert gate["tool_version"] == "fake 1.0"


def test_failing_gate_sets_nonzero_exit(tmp_path: Path) -> None:
    code, _ = _run(tmp_path, [_gate("a", gates.PASS), _gate("b", gates.FAIL)])
    assert code != 0


def test_pass_and_na_exit_zero(tmp_path: Path) -> None:
    code, _ = _run(tmp_path, [_gate("a", gates.PASS), _gate("b", gates.NA, "later")])
    assert code == 0


def test_na_without_reason_is_fail(tmp_path: Path) -> None:
    code, report = _run(tmp_path, [_gate("a", gates.NA, "")])
    assert code != 0
    assert report["gates"][0]["status"] == "FAIL"


def test_gate_exception_is_fail(tmp_path: Path) -> None:
    selected = [gates.Gate("boom", _boom, lambda: None)]
    code, report = _run(tmp_path, selected)
    assert code != 0
    assert report["gates"][0]["status"] == "FAIL"
    assert "tool crashed" in report["gates"][0]["reason"]


def test_only_runs_selected_gates_and_writes_no_report(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    selected = [_gate("a", gates.PASS), _gate("b", gates.FAIL)]
    code = gates.main(["--only", "a"], gates=selected, root=tmp_path, out_dir=tmp_path)
    assert code == 0
    assert "PASS  a" in capsys.readouterr().out
    assert not (tmp_path / "gates.json").exists()
    assert not (tmp_path / "gates.md").exists()


def test_fix_run_writes_no_report(tmp_path: Path) -> None:
    gates.main(["--fix"], gates=[_gate("a", gates.PASS)], root=tmp_path, out_dir=tmp_path)
    assert not (tmp_path / "gates.json").exists()


@pytest.mark.parametrize("value", ["", ",", " , "])
def test_empty_only_is_rejected(value: str, tmp_path: Path) -> None:
    with pytest.raises(SystemExit) as excinfo:
        gates.main(["--only", value], gates=[_gate("a", gates.PASS)], out_dir=tmp_path)
    assert excinfo.value.code == 2
    assert not (tmp_path / "gates.json").exists()


def test_unknown_gate_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(SystemExit) as excinfo:
        gates.main(["--only", "nope"], gates=[_gate("a", gates.PASS)], out_dir=tmp_path)
    assert excinfo.value.code == 2


def test_markdown_report_written(tmp_path: Path) -> None:
    _run(tmp_path, [_gate("a", gates.PASS)])
    text = (tmp_path / "gates.md").read_text(encoding="utf-8")
    assert "| a | PASS |" in text


def test_default_gate_set() -> None:
    names = [g.name for g in gates.DEFAULT_GATES]
    assert names == [
        "format",
        "lint",
        "types",
        "tests",
        "coverage",
        "docs-layout",
        "security",
        "docker",
    ]


@pytest.mark.parametrize(
    ("value", "expected"),
    [(None, "N/A"), ("success", "PASS"), ("failure", "FAIL"), ("cancelled", "FAIL")],
)
def test_docker_gate_reads_ci_result(
    value: str | None, expected: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    if value is None:
        monkeypatch.delenv(gates.DOCKER_RESULT_ENV, raising=False)
    else:
        monkeypatch.setenv(gates.DOCKER_RESULT_ENV, value)
    status, reason = gates.docker_gate(gates.Context(root=tmp_path))
    assert status == expected
    assert reason


@pytest.mark.parametrize(
    ("percent", "expected"), [(None, "FAIL"), (79.9, "FAIL"), (80.0, "PASS"), (95.0, "PASS")]
)
def test_coverage_threshold(percent: float | None, expected: str, tmp_path: Path) -> None:
    status, _ = gates.coverage_gate(gates.Context(root=tmp_path, coverage_percent=percent))
    assert status == expected


def test_docs_layout_gate(tmp_path: Path) -> None:
    assert gates.docs_layout_gate(gates.Context(root=gates.ROOT))[0] == gates.PASS
    status, reason = gates.docs_layout_gate(gates.Context(root=tmp_path))
    assert status == gates.FAIL
    assert "README.md" in reason


@pytest.mark.parametrize(("code", "expected"), [(0, "PASS"), (1, "FAIL")])
def test_command_status_uses_exit_code(code: int, expected: str, tmp_path: Path) -> None:
    command = [sys.executable, "-c", f"print('out'); raise SystemExit({code})"]
    status, _ = gates.command_status(command, tmp_path)
    assert status == expected


@pytest.mark.parametrize(
    ("name", "fix", "expected"),
    [
        ("format", False, ["ruff", "format", "--check", "."]),
        ("format", True, ["ruff", "format", "."]),
        ("lint", False, ["ruff", "check", "."]),
        ("lint", True, ["ruff", "check", "--fix", "."]),
        ("types", False, ["mypy", "--strict", "src/", "scripts/"]),
    ],
)
def test_command_gates_build_expected_commands(
    name: str, fix: bool, expected: list[str], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seen: list[list[str]] = []

    def fake_run(command: list[str], cwd: Path) -> CompletedProcess[str]:
        seen.append(command)
        return CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(gates, "run_command", fake_run)
    gate = next(g for g in gates.DEFAULT_GATES if g.name == name)
    assert gate.run(gates.Context(root=tmp_path, fix=fix))[0] == gates.PASS
    assert seen == [[sys.executable, "-m", *expected]]


def test_tests_gate_reads_coverage(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    def fake_run(command: list[str], cwd: Path) -> CompletedProcess[str]:
        target = next(a for a in command if a.startswith("--cov-report=json:"))
        Path(target.split(":", 1)[1]).write_text(
            json.dumps({"totals": {"percent_covered": 91.5}}), encoding="utf-8"
        )
        return CompletedProcess(command, 0, "....\n12 passed, 1 skipped in 0.50s\n", "")

    monkeypatch.setattr(gates, "run_command", fake_run)
    ctx = gates.Context(root=tmp_path)
    assert gates.tests_gate(ctx) == (gates.PASS, "12 passed, 1 skipped in 0.50s")
    assert ctx.coverage_percent == 91.5
    assert gates.coverage_gate(ctx)[0] == gates.PASS


def test_tests_gate_failure_leaves_no_coverage(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(
        gates, "run_command", lambda command, cwd: CompletedProcess(command, 1, "x failed", "")
    )
    ctx = gates.Context(root=tmp_path)
    status, reason = gates.tests_gate(ctx)
    assert status == gates.FAIL
    assert "x failed" in reason
    assert ctx.coverage_percent is None


def test_tool_version_returns_first_line_or_none() -> None:
    assert gates.tool_version("pytest") is not None
    assert gates.tool_version("module_that_does_not_exist_cmt") is None


def test_docker_gate_missing_result_in_ci_fails(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.delenv(gates.DOCKER_RESULT_ENV, raising=False)
    assert gates.docker_gate(gates.Context(root=tmp_path))[0] == gates.FAIL
