"""Claude Code hooks for CMT (context §13.6, contract AC-16).

Usage (wired in .claude/settings.json; the payload arrives as JSON on stdin):
    python scripts/hooks/cmt_hooks.py pre-tool-use   # block protected edits and secret reads
    python scripts/hooks/cmt_hooks.py post-edit      # ruff format + fix on the edited .py file
    python scripts/hooks/cmt_hooks.py stop           # lint + unit tests; red blocks "done"
    python scripts/hooks/cmt_hooks.py session-start  # inject docs/STATUS.md

Standard library only, so it runs with any Python 3.10+ on PATH. Exit code 2
blocks the tool call (or the stop) and shows stderr to the agent.

pre-tool-use fails closed: an empty or unreadable payload, an unexpected shape
or any internal error blocks the call (settings.json adds `|| exit 2` for a
missing interpreter). File-tool checks use resolved paths; shell-command checks
are heuristics that catch honest mistakes, not a determined adversary
(TECHNICAL_DEBT TD-007).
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

_ENV_NAME = re.compile(r"^(\.env(\..+)?|.+\.env|\.envrc)$", re.IGNORECASE)
_KEY_NAME = re.compile(
    r"^(id_(rsa|dsa|ecdsa|ed25519)(\..*)?|.+\.(pem|key|p12|pfx)|\.netrc|\.pgpass"
    r"|credentials\.json)$",
    re.IGNORECASE,
)
_ACCEPTED_ADR = re.compile(r"^\|\s*Status\s*\|\s*\**\s*Accepted\b", re.MULTILINE | re.IGNORECASE)
_PROTECTED_REL = (
    (
        re.compile(r"(^|/)docs/context\.md$"),
        "the context file changes only through an Owner-approved Lane A diff",
    ),
    (
        re.compile(r"(^|/)docs/phases/[^/]+/decision\.md$"),
        "decision.md is written by the Orchestrator only",
    ),
)
_ADR_REL = re.compile(r"(^|/)docs/adr/\d{4}-[^/]+\.md$")

# --- shell heuristics -----------------------------------------------------------------
# A dot name starts here. A backslash before it is a Windows path separator, except where a
# search pattern opens ('\., "^\., (a|\.): there it is a regex escape. Anywhere else it is
# read as a path, so 'a\.env' is blocked even when it was meant as a pattern.
_DOT_START = r"(?<![\w.-])(?<![\s=(]['\"]\\)(?<!['\"]\^\\)(?<![(|]\\)"
_SHELL_SECRET = re.compile(
    _DOT_START + r"\.env(?!\.example\b)(?:\.[\w-]+)*(?![\w.-])"  # .env, .env.local (not .example)
    r"|" + _DOT_START + r"\.e(?:nv?)?[*?]"  # globs such as .e* or .env*
    r"|[\w-]+\.env(?![\w.-])"  # prod.env
    r"|\.envrc\b|\.netrc\b|\.pgpass\b|\bcredentials\.json\b"
    r"|\bid_(?:rsa|dsa|ecdsa|ed25519)\b"
    r"|[\w-]+\.(?:pem|p12|pfx)\b",
    re.IGNORECASE,
)
_SHELL_SECRET_OK = re.compile(r"^\s*git\s+check-ignore\b")  # mentions, never reads
# >, >>, >|, >&; whatever precedes the > (a descriptor, & or <) needs no match of its own.
# -> and => are read as arrows, not redirects.
_REDIRECT_TARGET = re.compile(r"(?<![-=>])>>?[|&]?\s*(['\"]?)([^\s;&|<>()'\"`]+)\1")
# A $(pwd)/, `pwd`/ or $PWD/ prefix, quoted or not, is read as the project root.
_ROOT_PREFIX = re.compile(r"(['\"]?)(?:\$\([^()>]*\)|`[^`>]*`|\$\{?\w+\}?)\1[/\\]+")
_SHELL_WRITE_VERB = re.compile(
    r"\bsed\s+(-\w*i|--in-place)|\bperl\s+-\w*i|\btee\b|\bmv\b|\bcp\b|\brm\b|\bln\b"
    r"|\btruncate\b|\bdd\b|\bgit\s+(checkout|restore|rm|mv)\b"
    r"|Set-Content|Add-Content|Out-File|Remove-Item|Move-Item|Copy-Item|Clear-Content"
    r"|New-Item|write_text|write_bytes|open\([^)]*['\"][wax+]",
    re.IGNORECASE,
)
_SHELL_PROTECTED = re.compile(
    r"[\w./\\:-]*docs[/\\]+(?:context\.md|phases[/\\]+[^\s'\"/\\]+[/\\]+decision\.md"
    r"|adr[/\\]+[^\s'\"]+)",
    re.IGNORECASE,
)


def project_root(payload: dict[str, Any] | None = None) -> Path:
    env = os.environ.get("CLAUDE_PROJECT_DIR")
    if env:
        return Path(env)
    if payload and isinstance(payload.get("cwd"), str):
        return Path(payload["cwd"])
    return Path(__file__).resolve().parents[2]


def _clean(raw: str) -> str:
    """Normalise Windows quirks: \\\\?\\ prefixes, Git Bash drives, ADS suffixes, dots."""
    text = raw.strip().strip("'\"").replace("\\", "/")
    for prefix in ("//?/", "//./"):
        if text.startswith(prefix):
            text = text[len(prefix) :]
    if os.name == "nt":
        drive = re.match(r"^/([a-zA-Z])(/|$)", text)
        if drive:
            text = f"{drive.group(1)}:/{text[3:]}"
    head, _, name = text.rpartition("/")
    name = name.split(":", 1)[0] if not re.fullmatch(r"[a-zA-Z]:", name) else name
    name = name.rstrip(". ") or name
    return f"{head}/{name}" if head or text.startswith("/") else name


def _name(raw: str) -> str:
    return PurePosixPath(_clean(raw)).name


def _relative(raw: str, root: Path) -> PurePosixPath | None:
    """Path relative to the project root (symlinks resolved), or None if outside it."""
    path = Path(_clean(raw))
    if not path.is_absolute():
        path = root / path
    resolved = Path(os.path.realpath(path))
    try:
        rel = resolved.relative_to(Path(os.path.realpath(root)))
    except ValueError:
        return None
    return PurePosixPath(rel.as_posix())


def is_secret_name(name: str) -> bool:
    if name.lower() == ".env.example":
        return False
    return bool(_ENV_NAME.match(name) or _KEY_NAME.match(name))


def _accepted_adr(target: Path) -> bool:
    try:
        return bool(_ACCEPTED_ADR.search(target.read_text(encoding="utf-8")))
    except FileNotFoundError:
        return False  # a new ADR does not exist yet
    except (OSError, UnicodeDecodeError):
        return True  # cannot tell: protect it


def protected_edit_reason(raw: str, root: Path) -> str | None:
    name = _name(raw)
    if is_secret_name(name):
        return f"editing secret files ({name}) is blocked; only .env.example is versioned"
    rel = _relative(raw, root)
    if rel is None:
        return None
    text = rel.as_posix().lower()
    for pattern, reason in _PROTECTED_REL:
        if pattern.search(text):
            return reason
    if _ADR_REL.search(text) and _accepted_adr(root / Path(*rel.parts)):
        return f"{rel} is an Accepted ADR: supersede it with a new ADR instead"
    return None


def secret_read_reason(raw: str) -> str | None:
    name = _name(raw)
    if is_secret_name(name):
        return f"reading {name} is blocked: agents never read secrets (use .env.example)"
    return None


def _protected_shell_target(token: str, root: Path) -> str | None:
    if "*" in token or "?" in token:
        if re.search(r"docs[/\\]+(adr|phases)|context\.md", token, re.IGNORECASE):
            return f"a glob ({token}) may match protected files"
        return None
    return protected_edit_reason(token, root)


def shell_reason(command: str, root: Path) -> str | None:
    if _SHELL_SECRET.search(command) and not _SHELL_SECRET_OK.match(command):
        return "this command references a secret file (.env, keys); agents never read secrets"
    for match in _REDIRECT_TARGET.finditer(_ROOT_PREFIX.sub("", command)):
        reason = _protected_shell_target(match.group(2), root)
        if reason:
            return f"this command redirects into a protected file: {reason}"
    if _SHELL_WRITE_VERB.search(command):
        for match in _SHELL_PROTECTED.finditer(command):
            reason = _protected_shell_target(match.group(0), root)
            if reason:
                return f"this command may write a protected file: {reason}"
    return None


def pre_tool_use_reason(payload: dict[str, Any], root: Path) -> str | None:
    tool = payload.get("tool_name")
    data = payload.get("tool_input")
    if not isinstance(tool, str):
        return "hook payload has no tool_name; blocking to be safe"
    if data is None:
        data = {}
    if not isinstance(data, dict):
        return f"unexpected tool_input for {tool}; blocking to be safe"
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
    command = data.get("command")
    if isinstance(command, str):  # Bash, PowerShell, Monitor, terminal MCP tools
        return shell_reason(command, root)
    return None


def run(command: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        command, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace"
    )


def post_edit(payload: dict[str, Any], root: Path) -> int:
    target = str((payload.get("tool_input") or {}).get("file_path") or "")
    if not target.endswith(".py") or _relative(target, root) is None:
        return 0  # only project Python files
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


def _tree_is_clean(root: Path) -> bool:
    try:
        status = run(["git", "status", "--porcelain"], root)
    except OSError:
        return False  # cannot tell: run the checks
    return status.returncode == 0 and not status.stdout.strip()


def stop(payload: dict[str, Any], root: Path) -> int:
    if payload.get("stop_hook_active"):
        return 0  # already continuing because of this hook: never loop
    if _tree_is_clean(root):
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


def _pre_tool_use(raw: str) -> int:
    try:
        payload = json.loads(raw)
        if not isinstance(payload, dict):
            raise ValueError("payload is not an object")
        reason = pre_tool_use_reason(payload, project_root(payload))
    except Exception as exc:  # fail closed on anything unexpected
        print(f"CMT hook error ({type(exc).__name__}: {exc}); blocking to be safe", file=sys.stderr)
        return BLOCK
    if reason:
        print(f"Blocked by CMT hook: {reason}", file=sys.stderr)
        return BLOCK
    return 0


def main(argv: list[str]) -> int:
    event = argv[1] if len(argv) > 1 else ""
    raw = sys.stdin.read()
    if event == "pre-tool-use":
        return _pre_tool_use(raw)
    try:
        payload = json.loads(raw) if raw.strip() else {}
        if not isinstance(payload, dict):
            payload = {}
    except ValueError:
        payload = {}
    root = project_root(payload)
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
