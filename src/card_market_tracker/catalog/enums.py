"""Closed value sets of the catalog (ADR-0003, context §5.3 and §5.4).

Changing a value here needs a migration: a `CHECK` rebuild for the stable enums,
or an `INSERT` into the lookup table for `SingleVariant` and `SealedProductType`.
"""

from __future__ import annotations

from enum import StrEnum


class ProductKind(StrEnum):
    SINGLE = "SINGLE"
    SEALED = "SEALED"


class PrintLine(StrEnum):
    """Printing families with their own sets and numbering."""

    INTERNATIONAL = "INTERNATIONAL"
    JAPAN = "JAPAN"


class Language(StrEnum):
    """ISO 639-1. P01 loads `en` and `es` (OD-01)."""

    EN = "en"
    ES = "es"
    JA = "ja"


class Region(StrEnum):
    """Market a sealed SKU is made for."""

    GLOBAL = "GLOBAL"
    EU = "EU"
    NA = "NA"
    JP = "JP"


class ProductLifecycle(StrEnum):
    ANNOUNCED = "ANNOUNCED"
    RELEASED = "RELEASED"
    DISCONTINUED = "DISCONTINUED"
    UNKNOWN = "UNKNOWN"


class SingleVariant(StrEnum):
    NORMAL = "NORMAL"
    HOLO = "HOLO"
    REVERSE_HOLO = "REVERSE_HOLO"
    FIRST_EDITION = "FIRST_EDITION"
    PROMO_STAMP = "PROMO_STAMP"


class SealedProductType(StrEnum):
    BOOSTER_PACK = "BOOSTER_PACK"
    BOOSTER_BUNDLE = "BOOSTER_BUNDLE"
    BOOSTER_BOX = "BOOSTER_BOX"
    ELITE_TRAINER_BOX = "ELITE_TRAINER_BOX"
    ULTRA_PREMIUM_COLLECTION = "ULTRA_PREMIUM_COLLECTION"
    COLLECTION_BOX = "COLLECTION_BOX"
    TIN = "TIN"
    BLISTER = "BLISTER"
    SPECIAL_COLLECTION = "SPECIAL_COLLECTION"
    PROMO = "PROMO"
    RETAILER_REGIONAL_EXCLUSIVE = "RETAILER_REGIONAL_EXCLUSIVE"
