"""AC-02: the docs skeleton exists and follows the context fields."""

from __future__ import annotations

from pathlib import Path

import gates
import pytest

ROOT = Path(__file__).resolve().parents[2]

AC02_FILES = (
    "README.md",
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


def _read(relative: str) -> str:
    return (ROOT / relative).read_text(encoding="utf-8")


@pytest.mark.parametrize("relative", AC02_FILES)
def test_ac02_file_exists(relative: str) -> None:
    assert (ROOT / relative).is_file(), relative


def test_docs_layout_gate_checks_every_ac02_file() -> None:
    assert set(AC02_FILES) <= set(gates.REQUIRED_DOCS)


def test_adr_template_has_context_fields() -> None:
    text = _read("docs/adr/0000-template.md")
    for field in ("Status", "Date", "## Context", "## Decision", "## Alternatives"):
        assert field in text, field
    for field in ("## Consequences", "## Revisit conditions"):
        assert field in text, field


def test_technical_debt_table_has_context_columns() -> None:
    header = "| ID | Title | Phase | Reason | Impact | Module | Exit condition | Revisit horizon |"
    assert header in _read("docs/TECHNICAL_DEBT.md")


def test_source_template_has_context_fields() -> None:
    text = _read("docs/sources/TEMPLATE.md")
    for field in (
        "| Type |",
        "| Access method |",
        "| Terms of service notes |",
        "| robots.txt status |",
        "| Rate limit |",
        "| Polling interval |",
        "| Owner module |",
    ):
        assert field in text, field


def test_roadmap_links_context_instead_of_copying() -> None:
    text = _read("docs/ROADMAP.md")
    assert "context.md#12-roadmap" in text
    assert "| P1" not in text
