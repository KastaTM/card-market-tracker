"""Catalog authorities (ADR-0004), as each source file in `docs/sources/` declares them.

`tests/unit/test_authorities.py` checks that this table and the docs agree.
"""

from __future__ import annotations

from card_market_tracker.catalog.enums import Language
from card_market_tracker.normalization.matching import Authorities, Authority, AuthorityScope

CATALOG_AUTHORITIES = Authorities(
    [
        Authority("tcgdex", AuthorityScope.SET),
        Authority("tcgdex", AuthorityScope.SINGLE, frozenset({Language.EN, Language.ES})),
        Authority("curated-sealed", AuthorityScope.SEALED, frozenset({Language.EN, Language.ES})),
    ]
)
