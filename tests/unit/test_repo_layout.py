"""AC-02: the docs skeleton exists and follows the context fields."""

from __future__ import annotations

import re
from pathlib import Path

import gates
import pytest

from card_market_tracker.infrastructure.db.backup import RESET_MARKER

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


INC0006_FILES = (
    "docs/threat-model/THREAT_MODEL.md",
    "docs/runbooks/backup-restore.md",
    "docs/adr/0001-packaging-with-uv.md",
    "docs/adr/0002-sqlite-wal-for-mvp.md",
)
ADR_STATUS = re.compile(r"^\| Status \| (Proposed|Accepted|Rejected|Superseded by \d{4}) \|$", re.M)
ADR_DATE = re.compile(r"^\| Date \| \d{4}-\d{2}-\d{2} \|$", re.M)
ADR_SECTIONS = ("Context", "Decision", "Alternatives", "Consequences", "Revisit conditions")


@pytest.mark.parametrize("relative", INC0006_FILES)
def test_inc0006_file_exists(relative: str) -> None:
    assert (ROOT / relative).is_file(), relative


def _adrs() -> list[Path]:
    return sorted(
        p
        for p in (ROOT / "docs" / "adr").glob("[0-9][0-9][0-9][0-9]-*.md")
        if p.name != "0000-template.md"
    )


def test_adr_fields() -> None:
    adrs = _adrs()
    assert [p.name[:4] for p in adrs] == [f"{n:04d}" for n in range(1, len(adrs) + 1)]
    for path in adrs:
        text = path.read_text(encoding="utf-8")
        assert re.match(rf"# {path.name[:4]} — \S", text), path.name
        assert ADR_STATUS.search(text), path.name
        assert ADR_DATE.search(text), path.name
        for section in ADR_SECTIONS:
            body = re.search(rf"^## {section}\n+(.+?)(?=^## |\Z)", text, re.M | re.S)
            assert body and body.group(1).strip(), (path.name, section)
            assert "<" not in body.group(1).split("\n")[0], (path.name, section)


def _context_section_9_assets() -> list[str]:
    text = _read("docs/context.md")
    section = text.split("## 9. Security baseline", 1)[1].split("\n## ", 1)[0]
    rows = [ln for ln in section.splitlines() if ln.startswith("| ") and "---" not in ln]
    return [row.split("|")[1].strip() for row in rows[1:]]


def test_threat_model_covers_every_context_asset() -> None:
    assets = _context_section_9_assets()
    assert len(assets) == 7
    text = _read("docs/threat-model/THREAT_MODEL.md")
    for asset in assets:
        assert f"### {asset}" in text, asset


def test_threat_model_links_resolve() -> None:
    model = ROOT / "docs" / "threat-model" / "THREAT_MODEL.md"
    links = re.findall(r"\]\(([^)#]+)(?:#[^)]*)?\)", model.read_text(encoding="utf-8"))
    assert links
    for link in links:
        assert (model.parent / link).resolve().exists(), link


def test_backup_runbook_is_complete() -> None:
    text = _read("docs/runbooks/backup-restore.md")
    assert "PI-1 pending" in text.split("\n## ")[0] and "DRAFT" not in text
    for needle in ("online backup", "WAL", "SSD", "Rotation", "Restore", "PRAGMA integrity_check"):
        assert needle in text, needle
    # P03 AC-08 and ADR-0010 section 4: real commands, the reset and the restore rule.
    for needle in ("cmt backup create", "cmt backup verify", "cmt sources status", "48 hours"):
        assert needle in text, needle
    for needle in ("quarantine", RESET_MARKER, "cmt sources disable tcgdex-market"):
        assert needle in text, needle
    assert "- [ ]" in text  # drill checklist


def _threat_model_sections() -> dict[str, str]:
    text = _read("docs/threat-model/THREAT_MODEL.md")
    parts = re.split(r"^### ", text, flags=re.M)[1:]
    return {part.split("\n", 1)[0].strip(): part for part in parts}


def test_threat_model_sections_are_complete() -> None:
    sections = _threat_model_sections()
    for asset in _context_section_9_assets():
        body = sections[asset]
        assert "**Threats:**" in body, asset
        assert "| Control | Status | Evidence |" in body, asset
        assert "**Residual risk" in body, asset


def test_threat_model_cited_tests_exist() -> None:
    cited = set(re.findall(r"`(test_[a-z0-9_]+)`", _read("docs/threat-model/THREAT_MODEL.md")))
    assert cited
    defined = {
        name
        for path in (ROOT / "tests").rglob("test_*.py")
        for name in re.findall(r"^def (test_[a-z0-9_]+)", path.read_text(encoding="utf-8"), re.M)
    }
    assert cited <= defined, sorted(cited - defined)


# P02 AC-04 / AC-05: the two P2 ADRs exist and fix every point the contract lists.
P2_ADR_POINTS = {
    "0005-adapter-architecture.md": (
        "Adapter interface",
        "Run lifecycle",
        "ErrorCategory",
        "HEALTHY",
        "DEGRADED",
        "FAILED",
        "DISABLED",
        "Retry-After",
        "jitter",
        "Budgets",
        "BUDGET_EXCEEDED",
        "EMPTY_RESULT",
        "Isolation",
        "Persisted",
        "Not persisted",
    ),
    "0006-scheduling.md": (
        "APScheduler",
        "cron",
        "plain in-process loop",
        "Single writer",
        "jitter",
        "Global concurrency limit",
        "Missed runs",
        "Graceful shutdown",
        "dependency",
    ),
}


@pytest.mark.parametrize(("name", "points"), sorted(P2_ADR_POINTS.items()))
def test_p2_adrs_cover_contract_points(name: str, points: tuple[str, ...]) -> None:
    text = _read(f"docs/adr/{name}")
    missing = [point for point in points if point not in text]
    assert not missing, (name, missing)


# P03 AC-02 / AC-03: the P3 ADRs exist and fix every point the contract lists.
P3_ADR_POINTS = {
    "0008-observation-storage.md": (
        "window_days",
        "language_agnostic",
        "observed_at",
        "fetched_at",
        "LINKED",
        "REJECTED",
        "Money",
        "minor units",
        "ANOMALOUS_INPUT",
        "Raw payload",
        "ADR-0007",
        "option C",
        "backup",
    ),
    "0009-catalog-attribute-updates.md": (
        "ADR-0003",
        "ADR-0004",
        "updated_at",
        "rarity",
        "release date",
        "MSRP",
        "first language",
        "never clears",
    ),
    "0010-runtime-amendments.md": (
        "ADR-0005",
        "ADR-0006",
        "host",
        "Retry-After",
        "once a day",
        "catch-up",
        "--set",
        "resume",
        "backup",
        "curated-sealed",
        "next_allowed_at",
        "without a table rebuild",
    ),
}


@pytest.mark.parametrize(("name", "points"), sorted(P3_ADR_POINTS.items()))
def test_p3_adrs_cover_contract_points(name: str, points: tuple[str, ...]) -> None:
    text = _read(f"docs/adr/{name}")
    missing = [point for point in points if point not in text]
    assert not missing, (name, missing)
