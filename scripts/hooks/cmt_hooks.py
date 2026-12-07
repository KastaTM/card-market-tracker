"""Claude Code hooks for CMT (context §13.6, contract AC-16).

Usage (wired in .claude/settings.json; the payload arrives as JSON on stdin):
    python scripts/hooks/cmt_hooks.py pre-tool-use   # block protected edits and secret reads
    python scripts/hooks/cmt_hooks.py post-edit      # ruff format + fix on the edited .py file
    python scripts/hooks/cmt_hooks.py stop           # lint + unit tests; red blocks "done"
    python scripts/hooks/cmt_hooks.py session-start  # inject docs/STATUS.md

Standard library only, so it runs with any Python 3.10+ on PATH. Exit code 2
blocks the tool call (or the stop) and shows stderr to the agent. The
pre-tool-use check fails closed: an unreadable payload is blocked.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path, PurePosixPath
from typing import Any

BLOCK = 2
EDIT_TOOLS = frozenset({"Edit", "Write", "MultiEdit", "NotebookEdit"})
READ_TOOLS = frozenset({"Read", "NotebookRead"})
SHELL_TOOLS = frozenset({"Bash", "PowerShell"})

_ENV_NAME = re.compile(r"^(\.env(\..+)?|.+\.env|\.envrc)$", re.IGNORECASE)
_KEY_NAME = re.compile(
    r"^(id_(rsa|dsa|ecdsa|ed25519)(\..*)?|.+\.(pem|key|p12|pfx))$", re.IGNORECASE
)
_ACCEPTED_ADR = re.compile(r"^\|\s*Status\s*\|\s*Accepted\s*\|", re.MULTILINE)

# Shell heuristics. They catch honest mistakes, not a determined adversary.
_SHELL_SECRET = re.compile(
    r"(?<![\w.-])\.env(?!\.example\b)(?:\.[\w-]+)*(?![\w.-])"  # .env, .env.local (not .example)
    r"|[\w-]+\.env(?![\w.-])"  # prod.env
    r"|\.envrc\b"
    r"|\bid_(?:rsa|dsa|ecdsa|ed25519)\b"
    r"|[\w-]+\.(?:pem|key|p12|pfx)\b",
    re.IGNORECASE,
)
_SHELL_WRITE = re.compile(
    r">|\bsed\s+-i|\btee\b|\bmv\b|\bcp\b|\brm\b|\btruncate\b|\bdd\b"
    r"|Set-Content|Add-Content|Out-File|Remove-Item|Move-Item|Copy-Item|Clear-Content"
    r"|write_text|write_bytes|open\([^)]*['\"][wax+]",
    re.IGNORECASE,
)
_HARMLESS_REDIRECT = re.compile(r"\d?>&\d|\d?>\s*/dev/null|\d?>\s*\$null", re.IGNORECASE)
_SHELL_PROTECTED = re.compile(
    r"docs[/\\]+context\.md|docs[/\\]+phases[/\\]+[^\s'\"/\\]+[/\\]+decision\.md"
    r"|docs[/\\]+adr[/\\]+\d{4}-[\w.-]+\.md",
    re.IGNORECASE,
)


def project_root(payload: dict[str, Any] | None = None) -> Path:
    env = os.environ.get("CLAUDE_PROJECT_DIR")
    if env:
        return Path(env)
    if payload and isinstance(payload.get("cwd"), str):
        return Path(payload["cwd"])
    return Path(__file__).resolve().parents[2]


def _relative(raw: str, root: Path) -> PurePosixPath | None:
    """Normalised path relative to the project root, or None if outside it."""
    path = Path(raw.replace("\\", "/"))
    if not path.is_absolute():
        path = root / path
    resolved = Path(os.path.normpath(os.path.abspath(path)))
    try:
        rel = resolved.relative_to(Path(os.path.normpath(os.path.abspath(root))))
    except ValueError:
        return None
    return PurePosixPath(rel.as_posix())


def is_secret_name(name: str) -> bool:
    if name.lower() == ".env.example":
        return False
    return bool(_ENV_NAME.match(name) or _KEY_NAME.match(name))


def _accepted_adr(root: Path, rel: PurePosixPath) -> bool:
    target = root / Path(*rel.parts)
    try:
        return bool(_ACCEPTED_ADR.search(target.read_text(encoding="utf-8")))
    except OSError:
        return False  # a new ADR does not exist yet


def protected_edit_reason(raw: str, root: Path) -> str | None:
    name = PurePosixPath(raw.replace("\\", "/")).name
    if is_secret_name(name):
        return f"editing secret files ({name}) is blocked; only .env.example is versioned"
    rel = _relative(raw, root)
    if rel is None:
        return None
    text = rel.as_posix().lower()
    if text == "docs/context.md":
        return "docs/context.md changes only through an Owner-approved Lane A diff"
    if re.fullmatch(r"docs/phases/[^/]+/decision\.md", text):
        return "decision.md is written by the Orchestrator only"
    if re.fullmatch(r"docs/adr/\d{4}-[^/]+\.md", text) and _accepted_adr(root, rel):
        return f"{rel} is an Accepted ADR: supersede it with a new ADR instead"
    return None


def secret_read_reason(raw: str) -> str | None:
    name = PurePosixPath(raw.replace("\\", "/")).name
    if is_secret_name(name):
        return f"reading {name} is blocked: agents never read secrets (use .env.example)"
    return None


def shell_reason(command: str, root: Path) -> str | None:
    if _SHELL_SECRET.search(command):
        return "this command references a secret file (.env, keys); agents never read secrets"
    writes = _SHELL_WRITE.search(_HARMLESS_REDIRECT.sub(" ", command))
    if writes:
        for match in _SHELL_PROTECTED.finditer(command):
            reason = protected_edit_reason(match.group(0), root)
            if reason:
                return f"this command may write a protected file: {reason}"
    return None


def pre_tool_use_reason(payload: dict[str, Any], root: Path) -> str | None:
    tool = payload.get("tool_name")
    data = payload.get("tool_input") or {}
    if tool in EDIT_TOOLS:
        target = data.get("file_path") or data.get("notebook_path") or ""
        return protected_edit_reason(str(target), root)
    if tool in READ_TOOLS:
        return secret_read_reason(str(data.get("file_path") or data.get("notebook_path") or ""))
    if tool == "Grep":
        for key in ("path", "glob"):
            value = data.get(key)
            if value and (secret_read_reason(str(value)) or _SHELL_SECRET.search(str(value))):
                return f"Grep over secret files ({value}) is blocked"
        return None
    if tool in SHELL_TOOLS:
        return shell_reason(str(data.get("command") or ""), root)
    return None


def run(command: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        command, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace"
    )


def post_edit(payload: dict[str, Any], root: Path) -> int:
    target = str((payload.get("tool_input") or {}).get("file_path") or "")
    if not target.endswith(".py"):
        return 0
    for command in (
        ["uv", "run", "--no-sync", "ruff", "format", target],
        # F401 stays unfixable: an import added before its first use must survive.
        ["uv", "run", "--no-sync", "ruff", "check", "--fix", "--unfixable", "F401", target],
    ):
        try:
            run(command, root)
        except OSError:
            break  # formatting is a convenience; the gates enforce it
    return 0


def stop(payload: dict[str, Any], root: Path) -> int:
    if payload.get("stop_hook_active"):
        return 0  # already continuing because of this hook: never loop
    status = run(["git", "status", "--porcelain"], root)
    if status.returncode == 0 and not status.stdout.strip():
        return 0  # nothing changed: nothing to verify
    failures: list[str] = []
    for label, command in (
        ("lint", ["uv", "run", "--no-sync", "ruff", "check", "."]),
        (
            "unit tests",
            [
                "uv",
                "run",
                "--no-sync",
                "pytest",
                "tests/unit",
                "-q",
                "-x",
                "-p",
                "no:cacheprovider",
            ],
        ),
    ):
        try:
            result = run(command, root)
        except OSError as exc:
            failures.append(f"{label}: cannot run ({exc})")
            continue
        if result.returncode != 0:
            tail = (result.stdout + result.stderr).strip().splitlines()[-15:]
            failures.append(f"{label} failed:\n" + "\n".join(tail))
    if failures:
        print(
            "BLOCKED: fast checks are red, so this work cannot be reported as done. "
            "Fix them, or report the increment as BLOCKED with this output.\n\n"
            + "\n\n".join(failures),
            file=sys.stderr,
        )
        return BLOCK
    return 0


def session_start(root: Path) -> int:
    status = root / "docs" / "STATUS.md"
    try:
        text = status.read_text(encoding="utf-8")
    except OSError:
        text = "docs/STATUS.md is missing: read AGENTS.md (starting point)."
    output = {
        "hookSpecificOutput": {
            "hookEventName": "SessionStart",
            "additionalContext": "Current docs/STATUS.md (injected by the SessionStart hook):\n\n"
            + text,
        }
    }
    print(json.dumps(output))
    return 0


def main(argv: list[str]) -> int:
    event = argv[1] if len(argv) > 1 else ""
    raw = sys.stdin.read()
    try:
        payload = json.loads(raw) if raw.strip() else {}
        if not isinstance(payload, dict):
            raise ValueError("payload is not an object")
    except ValueError as exc:
        if event == "pre-tool-use":
            print(f"hook could not read its payload ({exc}); blocking to be safe", file=sys.stderr)
            return BLOCK
        payload = {}
    root = project_root(payload)
    if event == "pre-tool-use":
        reason = pre_tool_use_reason(payload, root)
        if reason:
            print(f"Blocked by CMT hook: {reason}", file=sys.stderr)
            return BLOCK
        return 0
    if event == "post-edit":
        return post_edit(payload, root)
    if event == "stop":
        return stop(payload, root)
    if event == "session-start":
        return session_start(root)
    print(f"unknown hook event {event!r}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
