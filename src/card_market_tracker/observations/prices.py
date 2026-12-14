"""Price vocabulary of the market domain (context §5.5).

Every price records its type, because a listed price is not the market value. The
list grows only through the data contracts.
"""

from __future__ import annotations

from enum import StrEnum


class PriceType(StrEnum):
    RETAIL_LISTING = "RETAIL_LISTING"
    MARKETPLACE_LOWEST = "MARKETPLACE_LOWEST"
    MARKETPLACE_TREND = "MARKETPLACE_TREND"
    MARKETPLACE_AVG_SOLD = "MARKETPLACE_AVG_SOLD"
    MSRP = "MSRP"


class VatBasis(StrEnum):
    """Whether a price includes VAT, as the source states it; `UNKNOWN` when it does not."""

    INCLUDED = "INCLUDED"
    EXCLUDED = "EXCLUDED"
    UNKNOWN = "UNKNOWN"
