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
import math
import os
import re
import subprocess
import sys
import tempfile
import time
import tomllib
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
PASS, FAIL, NA = "PASS", "FAIL", "N/A"
COVERAGE_MIN = 80.0
# P02 AC-13 (closes TD-002): per-package minimum and a committed no-regression baseline.
PACKAGE_COVERAGE_MIN = 90.0
COVERAGE_PACKAGES = ("catalog", "normalization", "observations")
COVERAGE_PACKAGE_ROOT = "src/card_market_tracker"
COVERAGE_BASELINE = "coverage-baseline.json"
MAX_REASON_CHARS = 2000
AUDIT_IGNORE_FILE = "audit-ignore.toml"
SECRETS_BASELINE = ".secrets.baseline"
DOCKER_RESULT_ENV = "GATES_DOCKER_RESULT"
SECRET_SCAN_EXCLUDE = frozenset({"uv.lock", SECRETS_BASELINE})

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
    coverage: dict[str, Any] | None = None  # the coverage.py JSON report of this run
    today: date = field(default_factory=lambda: datetime.now(UTC).date())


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
    ctx.coverage = None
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
        result = run_command(command, ctx.root)
        if result.returncode != 0:
            return FAIL, f"exit {result.returncode}: {_tail(result.stdout + result.stderr)}"
        if report.is_file():
            ctx.coverage = json.loads(report.read_text(encoding="utf-8"))
    summaries = re.findall(r"^\d+ passed.*$", result.stdout, flags=re.MULTILINE)
    return PASS, summaries[-1] if summaries else ""


def docker_gate(ctx: Context) -> tuple[str, str]:
    """The image is built and smoke-tested by the CI `docker` job; this reads its result."""
    result = os.environ.get(DOCKER_RESULT_ENV)
    if result is None:
        if os.environ.get("GITHUB_ACTIONS"):
            return FAIL, f"{DOCKER_RESULT_ENV} not set in CI: docker job result unknown"
        return NA, "Docker builds run in the CI docker job (amd64 + arm64), not locally"
    if result == "success":
        return PASS, "CI docker job: success"
    return FAIL, f"CI docker job: {result}"


def read_coverage_baseline(root: Path) -> float:
    """The committed overall-coverage floor; it only moves up, by editing the file in a PR."""
    path = root / COVERAGE_BASELINE
    try:
        value = json.loads(path.read_text(encoding="utf-8"))["overall_percent"]
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise ValueError(f"{COVERAGE_BASELINE}: unreadable ({exc.__class__.__name__})") from exc
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise ValueError(f"{COVERAGE_BASELINE}: overall_percent must be a number")
    if not 0.0 <= value <= 100.0 or round(value, 2) != value:
        raise ValueError(f"{COVERAGE_BASELINE}: overall_percent must be 0-100, two decimals")
    return float(value)


def package_coverage(root: Path, files: dict[str, Any], package: str) -> float | None:
    """Percent covered (lines + branches, as coverage.py counts) of one package.

    None means the package has no measured code: coverage.py reported its files with zero
    statements. A package missing on disk, or with files on disk that the report does not
    contain (omitted, moved, a changed path format), is an error, never a skip.
    """
    directory = root / COVERAGE_PACKAGE_ROOT / package
    if not any(directory.rglob("*.py")):
        raise ValueError(f"{package}: no Python files under {COVERAGE_PACKAGE_ROOT}/{package}/")
    prefix = f"/{COVERAGE_PACKAGE_ROOT}/{package}/"
    measured = covered = total = 0
    for name, data in files.items():
        if prefix not in "/" + name.replace("\\", "/"):
            continue
        measured += 1
        summary = data["summary"]
        covered += summary["covered_lines"] + summary.get("covered_branches", 0)
        total += summary["num_statements"] + summary.get("num_branches", 0)
    if not measured:
        raise ValueError(f"{package}: files on disk but none in the coverage report")
    return 100.0 * covered / total if total else None


def coverage_gate(ctx: Context) -> tuple[str, str]:
    if ctx.coverage is None:
        return FAIL, "no coverage data: the tests gate did not pass in this run"
    try:
        baseline = read_coverage_baseline(ctx.root)
        overall = ctx.coverage["totals"]["percent_covered"]
        if isinstance(overall, bool) or not isinstance(overall, int | float):
            raise TypeError("totals.percent_covered is not a number")
        if not math.isfinite(overall):
            raise TypeError("totals.percent_covered is not finite")
        files = ctx.coverage["files"]
        if not isinstance(files, dict):
            raise TypeError("files is not an object")
        packages = {name: package_coverage(ctx.root, files, name) for name in COVERAGE_PACKAGES}
    except ValueError as exc:
        return FAIL, str(exc)
    except (KeyError, TypeError, AttributeError) as exc:
        return FAIL, f"malformed coverage data ({exc.__class__.__name__}: {exc})"
    # Everything is compared at the two decimals the reason prints.
    ok = overall >= COVERAGE_MIN and round(overall, 2) >= baseline
    parts = [f"overall {overall:.2f}% (minimum {COVERAGE_MIN:.0f}%, baseline {baseline:.2f}%)"]
    for name, percent in packages.items():
        if percent is None:
            parts.append(f"{name} skipped (no measured code)")
            continue
        ok = ok and round(percent, 2) >= PACKAGE_COVERAGE_MIN
        parts.append(f"{name} {percent:.2f}% (minimum {PACKAGE_COVERAGE_MIN:.0f}%)")
    return (PASS if ok else FAIL), "; ".join(parts)


def docs_layout_gate(ctx: Context) -> tuple[str, str]:
    missing = [p for p in REQUIRED_DOCS if not (ctx.root / p).is_file()]
    return (FAIL, "missing: " + ", ".join(missing)) if missing else (PASS, "")


def locked_requirements(root: Path) -> list[str]:
    """Every third-party package pinned in uv.lock, as `name==version` lines."""
    lock = tomllib.loads((root / "uv.lock").read_text(encoding="utf-8"))
    return sorted(
        f"{pkg['name']}=={pkg['version']}"
        for pkg in lock.get("package", [])
        if "version" in pkg and not {"virtual", "editable"} & set(pkg.get("source", {}))
    )


def _audit_ignores(root: Path, today: date) -> tuple[dict[str, str], set[str]]:
    """(active ignores id -> reason, expired ids) from the ignore file."""
    path = root / AUDIT_IGNORE_FILE
    if not path.is_file():
        return {}, set()
    try:
        entries = tomllib.loads(path.read_text(encoding="utf-8")).get("ignore", [])
    except tomllib.TOMLDecodeError as exc:
        raise ValueError(f"{AUDIT_IGNORE_FILE}: {exc}") from exc
    if not isinstance(entries, list) or not all(isinstance(e, dict) for e in entries):
        raise ValueError(f"{AUDIT_IGNORE_FILE}: `ignore` must be a list of tables")
    active: dict[str, str] = {}
    expired: set[str] = set()
    for entry in entries:
        vuln_id, reason, expires = entry.get("id"), entry.get("reason"), entry.get("expires")
        if not (isinstance(vuln_id, str) and isinstance(reason, str) and reason.strip()):
            raise ValueError(f"{AUDIT_IGNORE_FILE}: every entry needs `id` and a `reason`")
        if not isinstance(expires, date) or isinstance(expires, datetime):
            raise ValueError(f"{AUDIT_IGNORE_FILE}: {vuln_id} needs `expires = YYYY-MM-DD`")
        if expires >= today:
            active[vuln_id] = reason
        else:
            expired.add(vuln_id)
    return active, expired


def audit_check(ctx: Context) -> tuple[str, str]:
    """pip-audit over uv.lock. Any known vulnerability fails unless actively ignored.

    pip-audit does not report severity, so this is stricter than "high/critical".
    """
    try:
        ignores, expired = _audit_ignores(ctx.root, ctx.today)
    except ValueError as exc:
        return FAIL, str(exc)
    pins = locked_requirements(ctx.root)
    if not pins:
        return FAIL, "no packages found in uv.lock: nothing would be audited"
    with tempfile.TemporaryDirectory() as tmp:
        requirements = Path(tmp) / "requirements.txt"
        requirements.write_text("\n".join(pins) + "\n", encoding="utf-8")
        command = _python_module(
            "pip_audit",
            "--requirement",
            str(requirements),
            "--no-deps",
            "--disable-pip",
            "--strict",
            "--format",
            "json",
            "--progress-spinner",
            "off",
        )
        result = run_command(command, ctx.root)
    try:
        report = json.loads(result.stdout)
        dependencies = report["dependencies"]
    except (json.JSONDecodeError, KeyError, TypeError):
        return FAIL, f"pip-audit exit {result.returncode}: {_tail(result.stdout + result.stderr)}"
    found: list[str] = []
    expired_hit = False
    ignored = 0
    for dep in dependencies:
        for vuln in dep.get("vulns", []):
            ids = {vuln.get("id"), *vuln.get("aliases", [])}
            if ids & ignores.keys():
                ignored += 1
            else:
                expired_hit = expired_hit or bool(ids & expired)
                found.append(f"{dep['name']} {dep['version']} {vuln.get('id')}")
    if found:
        hint = f" (an expired {AUDIT_IGNORE_FILE} entry no longer applies)" if expired_hit else ""
        return FAIL, "vulnerable: " + ", ".join(found) + hint
    if len(dependencies) != len(pins):
        return FAIL, f"pip-audit reported {len(dependencies)} of {len(pins)} locked packages"
    if result.returncode != 0 and ignored == 0:  # exit 1 is expected only for found vulns
        return FAIL, f"pip-audit exit {result.returncode}: {_tail(result.stderr)}"
    return PASS, f"{len(dependencies)} packages, 0 vulnerabilities ({ignored} ignored)"


def _scan_targets(root: Path) -> list[str] | None:
    result = run_command(["git", "ls-files", "-co", "--exclude-standard"], root)
    if result.returncode != 0:
        return None
    return [p for p in result.stdout.splitlines() if p and p not in SECRET_SCAN_EXCLUDE]


def secrets_check(ctx: Context) -> tuple[str, str]:
    """detect-secrets over tracked and untracked (not ignored) files vs the baseline."""
    if not (ctx.root / SECRETS_BASELINE).is_file():
        return FAIL, f"missing {SECRETS_BASELINE}"
    targets = _scan_targets(ctx.root)
    if targets is None:
        return FAIL, "cannot list files with git"
    if not targets:
        return FAIL, "no files to scan: nothing would be checked"
    command = _python_module(
        "detect_secrets.pre_commit_hook", "--baseline", SECRETS_BASELINE, *targets
    )
    status, reason = command_status(command, ctx.root)
    return status, reason or f"{len(targets)} files clean"


def security_gate(ctx: Context) -> tuple[str, str]:
    audit_status, audit_reason = audit_check(ctx)
    secrets_status, secrets_reason = secrets_check(ctx)
    status = PASS if audit_status == secrets_status == PASS else FAIL
    return status, f"audit: {audit_reason}; secrets: {secrets_reason}"


def _security_versions() -> str | None:
    audit, secrets = tool_version("pip_audit"), tool_version("detect_secrets")
    return f"{audit}; detect-secrets {secrets}" if audit and secrets else None


DEFAULT_GATES: tuple[Gate, ...] = (
    Gate("format", format_gate, lambda: tool_version("ruff")),
    Gate("lint", lint_gate, lambda: tool_version("ruff")),
    Gate("types", types_gate, lambda: tool_version("mypy")),
    Gate("tests", tests_gate, lambda: tool_version("pytest")),
    Gate("coverage", coverage_gate, lambda: tool_version("coverage")),
    Gate("docs-layout", docs_layout_gate, lambda: "builtin"),
    Gate("security", security_gate, _security_versions),
    Gate("docker", docker_gate, lambda: None),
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
