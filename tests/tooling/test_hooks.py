"""AC-16: Claude Code hooks block protected edits and secret reads (context §13.6)."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
from pathlib import Path
from subprocess import CompletedProcess
from typing import Any

import pytest
from hooks import cmt_hooks

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "hooks" / "cmt_hooks.py"


@pytest.fixture
def project(tmp_path: Path) -> Path:
    (tmp_path / "docs" / "adr").mkdir(parents=True)
    (tmp_path / "docs" / "phases" / "P00-foundation").mkdir(parents=True)
    (tmp_path / "docs" / "context.md").write_text("# context\n", encoding="utf-8")
    (tmp_path / "docs" / "STATUS.md").write_text("# STATUS — test marker\n", encoding="utf-8")
    (tmp_path / "docs" / "adr" / "0001-accepted.md").write_text(
        "# 0001 — A\n\n| Status | Accepted |\n", encoding="utf-8"
    )
    (tmp_path / "docs" / "adr" / "0002-proposed.md").write_text(
        "# 0002 — B\n\n| Status | Proposed |\n", encoding="utf-8"
    )
    return tmp_path


def _pre(project: Path, tool: str, **tool_input: Any) -> str | None:
    payload = {"hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": tool_input}
    return cmt_hooks.pre_tool_use_reason(payload, project)


# --- Before a file edit -------------------------------------------------------------


@pytest.mark.parametrize(
    "relative",
    [
        "docs/context.md",
        "docs/adr/0001-accepted.md",
        "docs/phases/P00-foundation/decision.md",
        ".env",
        ".env.local",
        "config/prod.env",
        ".envrc",
        "docs/phases/../context.md",
    ],
)
@pytest.mark.parametrize("tool", ["Edit", "Write", "MultiEdit"])
def test_protected_edit_is_blocked(project: Path, tool: str, relative: str) -> None:
    assert _pre(project, tool, file_path=str(project / relative)) is not None


def test_protected_edit_blocked_with_relative_and_backslash_paths(project: Path) -> None:
    assert _pre(project, "Edit", file_path="docs/context.md") is not None
    assert _pre(project, "Edit", file_path="docs\\context.md") is not None


def test_notebook_edit_uses_notebook_path(project: Path) -> None:
    assert _pre(project, "NotebookEdit", notebook_path=str(project / ".env")) is not None


@pytest.mark.parametrize(
    "relative",
    [
        "src/card_market_tracker/cli/__init__.py",
        "docs/adr/0002-proposed.md",
        "docs/adr/0003-new.md",
        "docs/STATUS.md",
        "docs/phases/P00-foundation/report.md",
        ".env.example",
    ],
)
def test_allowed_edit(project: Path, relative: str) -> None:
    assert _pre(project, "Edit", file_path=str(project / relative)) is None


# --- Before a read or command -------------------------------------------------------


@pytest.mark.parametrize(
    "relative", [".env", ".env.production", "deploy/id_rsa", "certs/server.pem", "keys/api.key"]
)
def test_secret_read_is_blocked(project: Path, relative: str) -> None:
    assert _pre(project, "Read", file_path=str(project / relative)) is not None


def test_grep_on_secret_is_blocked(project: Path) -> None:
    assert _pre(project, "Grep", pattern="TOKEN", path=".env") is not None
    assert _pre(project, "Grep", pattern="x", path="src", glob=".env*") is not None
    assert _pre(project, "Grep", pattern="x", path="src") is None


@pytest.mark.parametrize("relative", [".env.example", ".secrets.baseline", "docs/context.md"])
def test_allowed_read(project: Path, relative: str) -> None:
    assert _pre(project, "Read", file_path=str(project / relative)) is None


@pytest.mark.parametrize(
    ("tool", "command"),
    [
        ("Bash", "cat .env"),
        ("Bash", "grep TOKEN ./.env.local"),
        ("Bash", "source /home/pi/cmt/.env && run"),
        ("Bash", "cat config/prod.env"),
        ("Bash", "head ~/.ssh/id_ed25519"),
        ("PowerShell", "Get-Content .env"),
        ("Bash", "echo hi > docs/context.md"),
        ("Bash", "sed -i 's/a/b/' docs/context.md"),
        ("Bash", "python -c \"open('docs/phases/P00-foundation/decision.md','w')\""),
        ("Bash", "rm docs/adr/0001-accepted.md"),
        ("PowerShell", "Set-Content docs/context.md 'x'"),
    ],
)
def test_command_is_blocked(project: Path, tool: str, command: str) -> None:
    assert _pre(project, tool, command=command) is not None


@pytest.mark.parametrize(
    "command",
    [
        "ls -la",
        "cat .env.example",
        "sed -n '1,20p' docs/context.md",
        "sed -n '1,20p' docs/context.md 2>/dev/null",
        "git diff main -- docs/context.md 2>&1 | head",
        "echo x > docs/adr/0002-proposed.md",
        "uv run python scripts/gates.py",
    ],
)
def test_command_is_allowed(project: Path, command: str) -> None:
    assert _pre(project, "Bash", command=command) is None


def test_unknown_tool_is_allowed(project: Path) -> None:
    assert _pre(project, "WebSearch", query=".env leak") is None


# --- Entry point (real process, real payload) --------------------------------------


def _run_hook(event: str, payload: dict[str, Any], project: Path) -> CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), event],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        check=False,
        env={**os.environ, "CLAUDE_PROJECT_DIR": str(project)},
        timeout=30,
    )


def test_pre_tool_use_process_blocks_with_exit_2(project: Path) -> None:
    payload = {
        "hook_event_name": "PreToolUse",
        "tool_name": "Read",
        "tool_input": {"file_path": str(project / ".env")},
    }
    result = _run_hook("pre-tool-use", payload, project)
    assert result.returncode == 2
    assert ".env" in result.stderr


def test_pre_tool_use_process_allows_with_exit_0(project: Path) -> None:
    payload = {
        "hook_event_name": "PreToolUse",
        "tool_name": "Edit",
        "tool_input": {"file_path": str(project / "src" / "x.py")},
    }
    assert _run_hook("pre-tool-use", payload, project).returncode == 0


def test_malformed_payload_blocks(project: Path) -> None:
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "pre-tool-use"],
        input="not json",
        capture_output=True,
        text=True,
        check=False,
        env={**os.environ, "CLAUDE_PROJECT_DIR": str(project)},
        timeout=30,
    )
    assert result.returncode == 2  # fail closed


def test_session_start_injects_status(project: Path) -> None:
    result = _run_hook("session-start", {"hook_event_name": "SessionStart"}, project)
    assert result.returncode == 0
    output = json.loads(result.stdout)
    context = output["hookSpecificOutput"]["additionalContext"]
    assert output["hookSpecificOutput"]["hookEventName"] == "SessionStart"
    assert "# STATUS — test marker" in context


def test_session_start_without_status_still_succeeds(tmp_path: Path) -> None:
    result = _run_hook("session-start", {"hook_event_name": "SessionStart"}, tmp_path)
    assert result.returncode == 0
    assert "missing" in json.loads(result.stdout)["hookSpecificOutput"]["additionalContext"]


# --- After a file edit ---------------------------------------------------------------


def _record(monkeypatch: pytest.MonkeyPatch, code: int = 0) -> list[list[str]]:
    calls: list[list[str]] = []

    def fake(command: list[str], cwd: Path) -> CompletedProcess[str]:
        calls.append(command)
        return CompletedProcess(command, code, "out", "err")

    monkeypatch.setattr(cmt_hooks, "run", fake)
    return calls


def test_post_edit_formats_python_file(monkeypatch: pytest.MonkeyPatch, project: Path) -> None:
    calls = _record(monkeypatch)
    target = str(project / "src" / "x.py")
    payload = {"tool_name": "Edit", "tool_input": {"file_path": target}}
    assert cmt_hooks.post_edit(payload, project) == 0
    assert calls == [
        ["uv", "run", "--no-sync", "ruff", "format", target],
        ["uv", "run", "--no-sync", "ruff", "check", "--fix", "--unfixable", "F401", target],
    ]


def test_post_edit_ignores_other_files(monkeypatch: pytest.MonkeyPatch, project: Path) -> None:
    calls = _record(monkeypatch)
    payload = {"tool_name": "Write", "tool_input": {"file_path": str(project / "README.md")}}
    assert cmt_hooks.post_edit(payload, project) == 0
    assert calls == []


def test_post_edit_never_blocks(monkeypatch: pytest.MonkeyPatch, project: Path) -> None:
    _record(monkeypatch, code=1)
    payload = {"tool_name": "Edit", "tool_input": {"file_path": str(project / "a.py")}}
    assert cmt_hooks.post_edit(payload, project) == 0


# --- When the session stops ----------------------------------------------------------


def _stop_env(monkeypatch: pytest.MonkeyPatch, dirty: bool, checks_code: int) -> list[list[str]]:
    calls: list[list[str]] = []

    def fake(command: list[str], cwd: Path) -> CompletedProcess[str]:
        calls.append(command)
        if command[:2] == ["git", "status"]:
            return CompletedProcess(command, 0, " M src/x.py\n" if dirty else "", "")
        return CompletedProcess(command, checks_code, "1 failed", "")

    monkeypatch.setattr(cmt_hooks, "run", fake)
    return calls


def test_stop_red_checks_block(
    monkeypatch: pytest.MonkeyPatch, project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _stop_env(monkeypatch, dirty=True, checks_code=1)
    assert cmt_hooks.stop({"stop_hook_active": False}, project) == 2
    assert "BLOCKED" in capsys.readouterr().err


def test_stop_green_checks_pass(monkeypatch: pytest.MonkeyPatch, project: Path) -> None:
    calls = _stop_env(monkeypatch, dirty=True, checks_code=0)
    assert cmt_hooks.stop({"stop_hook_active": False}, project) == 0
    assert ["uv", "run", "--no-sync", "ruff", "check", "."] in calls
    assert any(c[:5] == ["uv", "run", "--no-sync", "pytest", "tests/unit"] for c in calls)


def test_stop_skips_clean_tree(monkeypatch: pytest.MonkeyPatch, project: Path) -> None:
    calls = _stop_env(monkeypatch, dirty=False, checks_code=1)
    assert cmt_hooks.stop({"stop_hook_active": False}, project) == 0
    assert len(calls) == 1  # only git status


def test_stop_does_not_loop(monkeypatch: pytest.MonkeyPatch, project: Path) -> None:
    calls = _stop_env(monkeypatch, dirty=True, checks_code=1)
    assert cmt_hooks.stop({"stop_hook_active": True}, project) == 0
    assert calls == []


# --- Wiring ----------------------------------------------------------------------------


def test_settings_wire_every_context_hook() -> None:
    settings = json.loads((ROOT / ".claude" / "settings.json").read_text(encoding="utf-8"))
    hooks = settings["hooks"]
    expected = {
        "PreToolUse": "pre-tool-use",
        "PostToolUse": "post-edit",
        "Stop": "stop",
        "SessionStart": "session-start",
    }
    for event, subcommand in expected.items():
        commands = [h["command"] for entry in hooks[event] for h in entry["hooks"]]
        assert any("scripts/hooks/cmt_hooks.py" in c and c.endswith(subcommand) for c in commands)
    pre_matcher = hooks["PreToolUse"][0]["matcher"]
    for tool in (
        "Edit",
        "Write",
        "MultiEdit",
        "NotebookEdit",
        "Read",
        "Grep",
        "Bash",
        "PowerShell",
    ):
        assert tool in pre_matcher.split("|"), tool
    assert set(hooks["PostToolUse"][0]["matcher"].split("|")) == {"Edit", "Write", "MultiEdit"}


# --- main() in process (coverage of the dispatcher) ------------------------------------


@pytest.mark.parametrize(
    ("event", "payload", "expected"),
    [
        ("pre-tool-use", {"tool_name": "Edit", "tool_input": {"file_path": "docs/context.md"}}, 2),
        ("pre-tool-use", {"tool_name": "Edit", "tool_input": {"file_path": "src/a.py"}}, 0),
        ("post-edit", {"tool_name": "Edit", "tool_input": {"file_path": "README.md"}}, 0),
        ("stop", {"stop_hook_active": True}, 0),
        ("session-start", {}, 0),
        ("no-such-event", {}, 1),
    ],
)
def test_main_dispatch(
    event: str,
    payload: dict[str, Any],
    expected: int,
    project: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(project))
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(payload)))
    assert cmt_hooks.main(["cmt_hooks.py", event]) == expected


def test_main_bad_payload_fails_closed_only_for_pre_tool_use(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(project))
    monkeypatch.setattr(sys, "stdin", io.StringIO("[1, 2]"))
    assert cmt_hooks.main(["cmt_hooks.py", "pre-tool-use"]) == 2
    monkeypatch.setattr(sys, "stdin", io.StringIO("not json"))
    assert cmt_hooks.main(["cmt_hooks.py", "session-start"]) == 0


def test_project_root_falls_back_to_payload_cwd(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("CLAUDE_PROJECT_DIR", raising=False)
    assert cmt_hooks.project_root({"cwd": str(project)}) == project
    assert cmt_hooks.project_root({}) == ROOT


def test_stop_reports_tool_that_cannot_run(monkeypatch: pytest.MonkeyPatch, project: Path) -> None:
    def fake(command: list[str], cwd: Path) -> CompletedProcess[str]:
        if command[:2] == ["git", "status"]:
            return CompletedProcess(command, 0, " M a.py\n", "")
        raise OSError("uv not found")

    monkeypatch.setattr(cmt_hooks, "run", fake)
    assert cmt_hooks.stop({}, project) == 2
