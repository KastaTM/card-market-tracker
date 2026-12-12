"""The code's catalog authorities match what `docs/sources/` declares (ADR-0004)."""

from __future__ import annotations

import re
from pathlib import Path

from card_market_tracker.catalog.enums import Language
from card_market_tracker.infrastructure.sources.authorities import CATALOG_AUTHORITIES
from card_market_tracker.normalization.matching import AuthorityScope

SOURCES = Path(__file__).resolve().parents[2] / "docs" / "sources"


def test_tcgdex_authority_matches_its_source_file() -> None:
    text = (SOURCES / "tcgdex.md").read_text(encoding="utf-8")
    line = next(
        ln for ln in text.splitlines() if ln.startswith("- **Catalog authority (ADR-0004):**")
    )
    assert re.search(r"`SET`; `SINGLE` in `en`, `es`\.", line)
    assert CATALOG_AUTHORITIES.covers("tcgdex", AuthorityScope.SET)
    assert CATALOG_AUTHORITIES.languages(AuthorityScope.SINGLE) == {Language.EN, Language.ES}
    assert not CATALOG_AUTHORITIES.covers("tcgdex", AuthorityScope.SINGLE, Language.JA)
    assert not CATALOG_AUTHORITIES.covers("tcgdex", AuthorityScope.SEALED)


def test_curated_sealed_authority_matches_its_source_file() -> None:
    text = (SOURCES / "curated-sealed.md").read_text(encoding="utf-8")
    line = next(
        ln for ln in text.splitlines() if ln.startswith("- **Catalog authority (ADR-0004):**")
    )
    assert re.search(r"`SEALED` in `en`, `es`\.", line)
    assert CATALOG_AUTHORITIES.languages(AuthorityScope.SEALED) == {Language.EN, Language.ES}
    assert CATALOG_AUTHORITIES.covers("curated-sealed", AuthorityScope.SEALED, Language.ES)
    assert not CATALOG_AUTHORITIES.covers("curated-sealed", AuthorityScope.SEALED, Language.JA)
    assert not CATALOG_AUTHORITIES.covers("curated-sealed", AuthorityScope.SINGLE)
    assert not CATALOG_AUTHORITIES.covers("curated-sealed", AuthorityScope.SET)
