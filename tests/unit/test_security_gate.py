"""AC-06: security gate (dependency audit + secret scan) and secrets hygiene."""

from __future__ import annotations

import json
import shutil
import subprocess
from datetime import date
from pathlib import Path
from subprocess import CompletedProcess

import gates
import pytest

ROOT = gates.ROOT
TODAY = date(2026, 12, 7)


def _audit_output(*vulns: tuple[str, list[str]]) -> str:
    return json.dumps(
        {
            "dependencies": [
                {
                    "name": "example-lib",
                    "version": "1.0.0",
                    "vulns": [
                        {"id": vid, "aliases": aliases, "fix_versions": ["1.0.1"]}
                        for vid, aliases in vulns
                    ],
                },
                {"name": "clean-lib", "version": "2.0.0", "vulns": []},
            ],
            "fixes": [],
        }
    )


def _stub_audit(monkeypatch: pytest.MonkeyPatch, stdout: str, code: int) -> None:
    def fake_run(command: list[str], cwd: Path) -> CompletedProcess[str]:
        assert "pip_audit" in command
        return CompletedProcess(command, code, stdout, "")

    monkeypatch.setattr(gates, "run_command", fake_run)
    monkeypatch.setattr(gates, "locked_requirements", lambda root: PINS)


PINS = ["clean-lib==2.0.0", "example-lib==1.0.0"]


def _root_with_ignores(tmp_path: Path, body: str) -> Path:
    shutil.copy(ROOT / "uv.lock", tmp_path / "uv.lock")
    (tmp_path / gates.AUDIT_IGNORE_FILE).write_text(body, encoding="utf-8")
    return tmp_path


def _ctx(root: Path) -> gates.Context:
    return gates.Context(root=root, today=TODAY)


def test_audit_gate_reports_fail_on_high(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _stub_audit(monkeypatch, _audit_output(("GHSA-high-0001", ["CVE-2026-0001"])), 1)
    status, reason = gates.audit_check(_ctx(_root_with_ignores(tmp_path, "ignore = []\n")))
    assert status == gates.FAIL
    assert "example-lib 1.0.0 GHSA-high-0001" in reason


def test_audit_gate_passes_without_vulnerabilities(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _stub_audit(monkeypatch, _audit_output(), 0)
    assert gates.audit_check(_ctx(_root_with_ignores(tmp_path, "ignore = []\n")))[0] == gates.PASS


@pytest.mark.parametrize("ignored_id", ["GHSA-high-0001", "CVE-2026-0001"])
def test_active_ignore_with_reason_suppresses(
    ignored_id: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _stub_audit(monkeypatch, _audit_output(("GHSA-high-0001", ["CVE-2026-0001"])), 1)
    body = f'[[ignore]]\nid = "{ignored_id}"\nreason = "no fix yet"\nexpires = 2027-01-31\n'
    status, reason = gates.audit_check(_ctx(_root_with_ignores(tmp_path, body)))
    assert status == gates.PASS
    assert "1 ignored" in reason


def test_expired_ignore_does_not_suppress(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _stub_audit(monkeypatch, _audit_output(("GHSA-high-0001", [])), 1)
    body = '[[ignore]]\nid = "GHSA-high-0001"\nreason = "old"\nexpires = 2026-12-01\n'
    status, reason = gates.audit_check(_ctx(_root_with_ignores(tmp_path, body)))
    assert status == gates.FAIL
    assert "expired" in reason


@pytest.mark.parametrize(
    "body",
    [
        '[[ignore]]\nid = "GHSA-x"\nexpires = 2027-01-31\n',
        '[[ignore]]\nid = "GHSA-x"\nreason = "r"\n',
        '[[ignore]]\nid = "GHSA-x"\nreason = "r"\nexpires = "soon"\n',
        "not toml [",
        'ignore = "GHSA-x"\n',
        '[[ignore]]\nid = "GHSA-x"\nreason = "r"\nexpires = 2027-01-31T10:00:00\n',
    ],
)
def test_invalid_ignore_file_is_fail(body: str, tmp_path: Path) -> None:
    status, reason = gates.audit_check(_ctx(_root_with_ignores(tmp_path, body)))
    assert status == gates.FAIL
    assert gates.AUDIT_IGNORE_FILE in reason


def test_unparseable_audit_output_is_fail(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _stub_audit(monkeypatch, "network error", 1)
    assert gates.audit_check(_ctx(_root_with_ignores(tmp_path, "ignore = []\n")))[0] == gates.FAIL


def test_locked_requirements_pin_every_dependency_but_the_project() -> None:
    requirements = gates.locked_requirements(ROOT)
    assert any(r.startswith("pytest==") for r in requirements)
    assert any(r.startswith("pip-audit==") for r in requirements)
    assert not any(r.startswith("card-market-tracker") for r in requirements)
    assert all("==" in r for r in requirements)


def _git_repo_with_baseline(tmp_path: Path) -> Path:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    shutil.copy(ROOT / gates.SECRETS_BASELINE, tmp_path / gates.SECRETS_BASELINE)
    return tmp_path


def test_secret_gate_detects_planted_token(tmp_path: Path) -> None:
    root = _git_repo_with_baseline(tmp_path)
    fake_key = "AKIA" + "Q7RZ3LMW8XK2PJ5N"  # built at runtime so this file stays clean
    (root / "settings.py").write_text(f'aws_access_key_id = "{fake_key}"\n', encoding="utf-8")
    status, reason = gates.secrets_check(_ctx(root))
    assert status == gates.FAIL
    assert "settings.py" in reason


def test_secret_gate_passes_on_clean_tree(tmp_path: Path) -> None:
    root = _git_repo_with_baseline(tmp_path)
    (root / "notes.md").write_text("nothing secret here\n", encoding="utf-8")
    assert gates.secrets_check(_ctx(root))[0] == gates.PASS


def test_secret_gate_without_baseline_fails(tmp_path: Path) -> None:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    status, reason = gates.secrets_check(_ctx(tmp_path))
    assert status == gates.FAIL
    assert gates.SECRETS_BASELINE in reason


@pytest.mark.parametrize(
    ("audit", "secrets", "expected"),
    [("PASS", "PASS", "PASS"), ("FAIL", "PASS", "FAIL"), ("PASS", "FAIL", "FAIL")],
)
def test_security_gate_needs_both_checks(
    audit: str, secrets: str, expected: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(gates, "audit_check", lambda ctx: (audit, "a"))
    monkeypatch.setattr(gates, "secrets_check", lambda ctx: (secrets, "s"))
    assert gates.security_gate(_ctx(tmp_path)) == (expected, "audit: a; secrets: s")


@pytest.mark.parametrize(
    ("path", "ignored"),
    [
        (".env", True),
        (".env.local", True),
        (".env.production", True),
        ("prod.env", True),
        (".envrc", True),
        (".env.example", False),
    ],
)
def test_env_files_ignored_except_example(path: str, ignored: bool) -> None:
    result = subprocess.run(
        ["git", "check-ignore", "--no-index", "-q", path], cwd=ROOT, check=False
    )
    assert (result.returncode == 0) is ignored


def test_env_example_holds_placeholders_only() -> None:
    for line in (ROOT / ".env.example").read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        key, _, value = line.partition("=")
        assert key.startswith("CMT_"), line
        assert value == "" or (value.startswith("<") and value.endswith(">")), line


def test_audit_with_no_locked_packages_fails(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _stub_audit(monkeypatch, _audit_output(), 0)
    monkeypatch.setattr(gates, "locked_requirements", lambda root: [])
    assert gates.audit_check(_ctx(_root_with_ignores(tmp_path, "ignore = []\n")))[0] == gates.FAIL


def test_audit_nonzero_exit_without_findings_fails(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _stub_audit(monkeypatch, _audit_output(), 1)
    assert gates.audit_check(_ctx(_root_with_ignores(tmp_path, "ignore = []\n")))[0] == gates.FAIL


def test_audit_missing_packages_in_report_fails(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _stub_audit(monkeypatch, _audit_output(), 0)
    monkeypatch.setattr(gates, "locked_requirements", lambda root: [*PINS, "other==1.0"])
    status, reason = gates.audit_check(_ctx(_root_with_ignores(tmp_path, "ignore = []\n")))
    assert status == gates.FAIL
    assert "2 of 3" in reason


def test_secret_gate_with_no_files_fails(tmp_path: Path) -> None:
    status, reason = gates.secrets_check(_ctx(_git_repo_with_baseline(tmp_path)))
    assert status == gates.FAIL
    assert "no files" in reason


def test_baseline_has_no_exclusion_filters() -> None:
    baseline = json.loads((ROOT / gates.SECRETS_BASELINE).read_text(encoding="utf-8"))
    filters = {f["path"] for f in baseline["filters_used"]}
    assert not {f for f in filters if f.startswith("detect_secrets.filters.regex.")}
