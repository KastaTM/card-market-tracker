"""AC-16: subagents match context §13.1 and REVIEW.md exists."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
AGENTS = ("arq", "qa", "sec", "reviewer", "sre")
WRITE_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}


def _context_roster() -> dict[str, tuple[str, str]]:
    text = (ROOT / "docs" / "context.md").read_text(encoding="utf-8")
    roster: dict[str, tuple[str, str]] = {}
    for match in re.finditer(r"^\| `(\w+)` \| [^|]+ \| ([^|]+) \| (\w+) \|$", text, re.M):
        roster[match.group(1)] = (match.group(2).strip(), match.group(3).strip().lower())
    return roster


def _frontmatter(name: str) -> dict[str, str]:
    text = (ROOT / ".claude" / "agents" / f"{name}.md").read_text(encoding="utf-8")
    block = re.match(r"^---\n(.*?)\n---\n(.+)", text, re.S)
    assert block and block.group(2).strip(), name
    return dict(line.split(": ", 1) for line in block.group(1).splitlines())


@pytest.mark.parametrize("name", AGENTS)
def test_agent_matches_context_roster(name: str) -> None:
    tools_rule, model = _context_roster()[name]
    meta = _frontmatter(name)
    assert meta["name"] == name
    assert meta["description"]
    assert meta["model"] == model
    tools = {t.strip() for t in meta.get("tools", "").split(",") if t.strip()}
    if tools_rule == "full":
        assert "tools" not in meta, "full tool access means no tools allow-list"
    elif tools_rule.startswith("read-only + docs"):
        assert {"Read", "Grep", "Glob"} <= tools
    else:  # read-only (optionally + scanners): no write tools at all
        assert {"Read", "Grep", "Glob"} <= tools
        assert not tools & WRITE_TOOLS, tools & WRITE_TOOLS


def test_roster_covers_every_p0_agent() -> None:
    assert set(AGENTS) <= set(_context_roster())


def test_fe_agent_not_created_before_p10() -> None:
    assert not (ROOT / ".claude" / "agents" / "fe.md").exists()


def test_review_md_has_inputs_checks_and_output() -> None:
    text = (ROOT / "REVIEW.md").read_text(encoding="utf-8")
    for section in ("## Inputs", "## Check", "## Output", "Verdict:"):
        assert section in text, section
    assert "does not fix anything" in text
