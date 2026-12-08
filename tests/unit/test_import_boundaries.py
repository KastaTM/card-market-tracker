"""Domain modules never import `infrastructure` or `cli` (context §6.2, AGENTS.md)."""

from __future__ import annotations

import ast
import importlib
from pathlib import Path

import pytest

PACKAGE_ROOT = Path(__file__).resolve().parents[2] / "src" / "card_market_tracker"
OUTER_PACKAGES = ("infrastructure", "cli")
ALL_PACKAGES = (
    "catalog",
    "discovery",
    "market",
    "retail",
    "normalization",
    "observations",
    "watchlist",
    "opportunities",
    "alerts",
    "analytics",
    "portfolio",
    "infrastructure",
    "cli",
)
DOMAIN_PACKAGES = tuple(p for p in ALL_PACKAGES if p not in OUTER_PACKAGES)


def _imported_modules(path: Path, root: Path) -> list[str]:
    """Absolute module names imported by `path`, with relative imports resolved."""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    package_parts = ["card_market_tracker", *path.parent.relative_to(root).parts]
    found: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                base = package_parts[: len(package_parts) - (node.level - 1)]
                prefix = ".".join(base)
                module = f"{prefix}.{node.module}" if node.module else prefix
            else:
                module = node.module or ""
            found.append(module)
            found.extend(f"{module}.{alias.name}" for alias in node.names)
    return found


def _violations(root: Path) -> list[str]:
    forbidden = tuple(f"card_market_tracker.{p}" for p in OUTER_PACKAGES)
    problems: list[str] = []
    for package in DOMAIN_PACKAGES:
        for path in sorted((root / package).rglob("*.py")):
            for module in _imported_modules(path, root):
                if module in forbidden or module.startswith(tuple(f + "." for f in forbidden)):
                    problems.append(f"{path.relative_to(root)} imports {module}")
    return problems


def test_domain_does_not_import_infrastructure() -> None:
    assert _violations(PACKAGE_ROOT) == []


@pytest.mark.parametrize(
    "source",
    [
        "import card_market_tracker.infrastructure\n",
        "from card_market_tracker.cli import main\n",
        "from ..infrastructure import config\n",
        "from .. import cli\n",
    ],
)
def test_scanner_detects_forbidden_import(source: str, tmp_path: Path) -> None:
    (tmp_path / "catalog").mkdir()
    (tmp_path / "catalog" / "bad.py").write_text(source, encoding="utf-8")
    assert _violations(tmp_path) != []


def test_scanner_allows_domain_to_domain_import(tmp_path: Path) -> None:
    (tmp_path / "catalog").mkdir()
    (tmp_path / "catalog" / "ok.py").write_text(
        "from card_market_tracker.normalization import x\nfrom . import sibling\n",
        encoding="utf-8",
    )
    assert _violations(tmp_path) == []


@pytest.mark.parametrize("package", ALL_PACKAGES)
def test_module_package_imports(package: str) -> None:
    importlib.import_module(f"card_market_tracker.{package}")


def test_catalog_does_not_import_normalization() -> None:
    """Dependencies point inward (context §6.2): `normalization` -> `catalog`, never back."""
    root = PACKAGE_ROOT
    for path in sorted((root / "catalog").rglob("*.py")):
        for module in _imported_modules(path, root):
            assert not module.startswith("card_market_tracker.normalization"), (path.name, module)
