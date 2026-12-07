"""Quality gates for CMT: the only gate logic (context §13.9, contract AC-04).

Run it the same way everywhere:
    uv run python scripts/gates.py            # all gates
    uv run python scripts/gates.py --only tests,coverage
    uv run python scripts/gates.py --fix --only format,lint

A full run (no --only, no --fix) writes gates.json and gates.md at the repo root
(or --out-dir); partial and --fix runs only print. Exits non-zero if any gate is
FAIL. A gate that cannot be verified is a FAIL.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PASS, FAIL, NA = "PASS", "FAIL", "N/A"
COVERAGE_MIN = 80.0
MAX_REASON_CHARS = 2000

REQUIRED_DOCS = (
    "AGENTS.md",
    "CLAUDE.md",
    "README.md",
    "docs/context.md",
    "docs/STATUS.md",
    "docs/ARCHITECTURE.md",
    "docs/ROADMAP.md",
    "docs/CODING_STANDARDS.md",
    "docs/TESTING_STRATEGY.md",
    "docs/TECHNICAL_DEBT.md",
    "docs/THIRD_PARTY_SKILLS.md",
    "docs/adr/0000-template.md",
    "docs/data-contracts/README.md",
    "docs/data-contracts/TEMPLATE.md",
    "docs/sources/README.md",
    "docs/sources/TEMPLATE.md",
)


@dataclass
class Context:
    root: Path
    fix: bool = False
    coverage_percent: float | None = None


GateFn = Callable[[Context], tuple[str, str]]


@dataclass(frozen=True)
class Gate:
    name: str
    run: GateFn
    version: Callable[[], str | None]


@dataclass(frozen=True)
class GateResult:
    name: str
    status: str
    reason: str
    duration_s: float
    tool_version: str | None


def run_command(command: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        command,
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )


def _tail(text: str) -> str:
    text = text.strip()
    return text if len(text) <= MAX_REASON_CHARS else "..." + text[-MAX_REASON_CHARS:]


def command_status(command: list[str], cwd: Path) -> tuple[str, str]:
    result = run_command(command, cwd)
    if result.returncode == 0:
        return PASS, ""
    output = _tail(result.stdout + result.stderr)
    return FAIL, f"exit {result.returncode}: {output}"


def tool_version(module: str) -> str | None:
    try:
        result = run_command([sys.executable, "-m", module, "--version"], ROOT)
    except OSError:
        return None
    lines = result.stdout.strip().splitlines()
    return lines[0] if result.returncode == 0 and lines else None


def _python_module(*args: str) -> list[str]:
    return [sys.executable, "-m", *args]


def format_gate(ctx: Context) -> tuple[str, str]:
    args = ["ruff", "format", "."] if ctx.fix else ["ruff", "format", "--check", "."]
    return command_status(_python_module(*args), ctx.root)


def lint_gate(ctx: Context) -> tuple[str, str]:
    args = ["ruff", "check", "--fix", "."] if ctx.fix else ["ruff", "check", "."]
    return command_status(_python_module(*args), ctx.root)


def types_gate(ctx: Context) -> tuple[str, str]:
    return command_status(_python_module("mypy", "--strict", "src/", "scripts/"), ctx.root)


def tests_gate(ctx: Context) -> tuple[str, str]:
    ctx.coverage_percent = None
    with tempfile.TemporaryDirectory() as tmp:
        report = Path(tmp) / "coverage.json"
        command = _python_module(
            "pytest",
            "-q",
            "--cov=src",
            "--cov=scripts",
            f"--cov-report=json:{report}",
            "--cov-report=term",
        )
        status, reason = command_status(command, ctx.root)
        if status == PASS and report.is_file():
            totals = json.loads(report.read_text(encoding="utf-8"))["totals"]
            ctx.coverage_percent = float(totals["percent_covered"])
    return status, reason


def coverage_gate(ctx: Context) -> tuple[str, str]:
    percent = ctx.coverage_percent
    if percent is None:
        return FAIL, "no coverage data: the tests gate did not pass in this run"
    message = f"{percent:.1f}% (minimum {COVERAGE_MIN:.0f}%)"
    return (PASS, message) if percent >= COVERAGE_MIN else (FAIL, message)


def docs_layout_gate(ctx: Context) -> tuple[str, str]:
    missing = [p for p in REQUIRED_DOCS if not (ctx.root / p).is_file()]
    return (FAIL, "missing: " + ", ".join(missing)) if missing else (PASS, "")


def _pending(reason: str) -> GateFn:
    return lambda ctx: (NA, reason)


DEFAULT_GATES: tuple[Gate, ...] = (
    Gate("format", format_gate, lambda: tool_version("ruff")),
    Gate("lint", lint_gate, lambda: tool_version("ruff")),
    Gate("types", types_gate, lambda: tool_version("mypy")),
    Gate("tests", tests_gate, lambda: tool_version("pytest")),
    Gate("coverage", coverage_gate, lambda: tool_version("coverage")),
    Gate("docs-layout", docs_layout_gate, lambda: "builtin"),
    Gate("security", _pending("security tools arrive in INC-00-03"), lambda: None),
    Gate("docker", _pending("no Docker image until INC-00-05"), lambda: None),
)


def _run_gate(gate: Gate, ctx: Context) -> GateResult:
    start = time.perf_counter()
    try:
        status, reason = gate.run(ctx)
    except Exception as exc:  # a crash is a FAIL, never a silent skip
        status, reason = FAIL, f"gate error: {type(exc).__name__}: {exc}"
    if status not in (PASS, FAIL, NA):
        status, reason = FAIL, f"invalid status {status!r}"
    if status == NA and not reason:
        status, reason = FAIL, "N/A without a reason"
    duration = round(time.perf_counter() - start, 3)
    try:
        version = gate.version()
    except Exception:
        version = None
    return GateResult(gate.name, status, reason, duration, version)


def _git_sha(root: Path) -> str:
    try:
        result = run_command(["git", "rev-parse", "HEAD"], root)
    except OSError:
        return "unknown"
    return result.stdout.strip() if result.returncode == 0 else "unknown"


def _markdown(report: dict[str, object], results: Sequence[GateResult]) -> str:
    lines = [
        "# Gates",
        "",
        f"Commit `{report['git_sha']}` · {report['timestamp_utc']}",
        "",
        "| Gate | Status | Reason | Duration (s) | Tool |",
        "|---|---|---|---|---|",
    ]
    for r in results:
        reason = r.reason.replace("|", "\\|").replace("\n", " ")[:300]
        lines.append(f"| {r.name} | {r.status} | {reason} | {r.duration_s} | {r.tool_version} |")
    return "\n".join(lines) + "\n"


def main(
    argv: Sequence[str] | None = None,
    *,
    gates: Sequence[Gate] | None = None,
    root: Path | None = None,
    out_dir: Path | None = None,
) -> int:
    available = tuple(gates if gates is not None else DEFAULT_GATES)
    names = [g.name for g in available]
    parser = argparse.ArgumentParser(description="Run the CMT quality gates.")
    parser.add_argument("--only", help="comma-separated gate names: " + ",".join(names))
    parser.add_argument("--fix", action="store_true", help="let format/lint rewrite files")
    parser.add_argument("--out-dir", type=Path, help="where to write gates.json and gates.md")
    args = parser.parse_args(argv)

    selected = available
    if args.only is not None:
        wanted = [n.strip() for n in args.only.split(",") if n.strip()]
        unknown = sorted(set(wanted) - set(names))
        if unknown:
            parser.error("unknown gate(s): " + ", ".join(unknown))
        if not wanted:
            parser.error("--only needs at least one gate name")
        selected = tuple(g for g in available if g.name in wanted)

    base = root or ROOT
    target = out_dir or args.out_dir or base
    ctx = Context(root=base, fix=args.fix)
    results = [_run_gate(gate, ctx) for gate in selected]

    full_run = args.only is None and not args.fix
    report: dict[str, object] = {
        "git_sha": _git_sha(base),
        "timestamp_utc": datetime.now(UTC).isoformat(),
        "gates": [r.__dict__ for r in results],
    }
    if full_run:  # partial or --fix runs are never evidence: they write no report
        target.mkdir(parents=True, exist_ok=True)
        (target / "gates.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        (target / "gates.md").write_text(_markdown(report, results), encoding="utf-8")

    for r in results:
        print(f"{r.status:<4}  {r.name:<12} {r.reason.splitlines()[0] if r.reason else ''}")
    failed = [r.name for r in results if r.status == FAIL]
    print("RESULT: " + ("FAIL (" + ", ".join(failed) + ")" if failed else "PASS"))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
