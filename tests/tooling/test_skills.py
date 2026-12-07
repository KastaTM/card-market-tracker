"""AC-17: every P0 project skill has frontmatter and recorded evals."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SKILLS_DIR = ROOT / ".claude" / "skills"
SKILLS = (
    "cmt-status",
    "cmt-phase-contract",
    "cmt-phase-review",
    "cmt-increment-brief",
    "cmt-gates",
    "cmt-phase-report",
    "cmt-adr",
)
RESULTS = {"PASS", "FAIL"}


def test_no_unexpected_skill_directories() -> None:
    found = {p.name for p in SKILLS_DIR.iterdir() if p.is_dir()}
    assert found == set(SKILLS), "P1+ and vendored skills are out of scope"


@pytest.mark.parametrize("name", SKILLS)
def test_skills_have_frontmatter_and_evals(name: str) -> None:
    text = (SKILLS_DIR / name / "SKILL.md").read_text(encoding="utf-8")
    block = re.match(r"^---\n(.*?)\n---\n(.+)", text, re.S)
    assert block and block.group(2).strip(), "frontmatter and a body are required"
    assert re.search(rf"^name: *[\"']?{name}[\"']? *$", block.group(1), re.M)
    assert re.search(r"^description: *\S", block.group(1), re.M)

    data = json.loads((SKILLS_DIR / name / "evals" / "evals.json").read_text(encoding="utf-8"))
    assert data["skill_name"] == name
    assert 2 <= len(data["evals"]) <= 3
    assert len({e["id"] for e in data["evals"]}) == len(data["evals"])
    for case in data["evals"]:
        assert case["prompt"].strip()
        assert case["expected_output"].strip()
        result = case["result"]
        assert result["status"] in RESULTS
        assert result["date"] and result["model"] and result["evidence"].strip()


@pytest.mark.parametrize("name", SKILLS)
def test_skill_is_registered_as_first_party(name: str) -> None:
    text = (ROOT / "docs" / "THIRD_PARTY_SKILLS.md").read_text(encoding="utf-8")
    section = text.split("## First-party skills", 1)[1]
    assert f"| `{name}` |" in section
