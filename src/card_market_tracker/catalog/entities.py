"""Canonical catalog entities (ADR-0003).

`id` is the CMT surrogate ID: `None` until a repository stores the entity.
External IDs are never part of these entities.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import ClassVar

from card_market_tracker.catalog.enums import (
    Language,
    PrintLine,
    ProductKind,
    ProductLifecycle,
    Region,
    SealedProductType,
    SingleVariant,
)
from card_market_tracker.catalog.identity import (
    EDITION,
    GAME_CODE,
    SET_CODE,
    canonical_number,
    require_pattern,
)
from card_market_tracker.catalog.money import Money


def ensure_language_fits(print_line: PrintLine, language: Language) -> None:
    """`ja` only in `JAPAN` sets, every other language only in `INTERNATIONAL` sets.

    The database cannot check this (a `CHECK` cannot reach the set's row).
    """
    if (language is Language.JA) != (print_line is PrintLine.JAPAN):
        raise ValueError(f"language {language} does not belong to print line {print_line}")


def _require_text(field: str, value: str) -> None:
    if not value.strip():
        raise ValueError(f"{field} must not be blank")


def _as_utc(field: str, value: datetime) -> datetime:
    if value.utcoffset() is None:
        raise ValueError(f"{field} needs a timezone")
    return value.astimezone(UTC)


@dataclass(frozen=True, kw_only=True)
class Game:
    code: str
    name: str
    id: int | None = None

    def __post_init__(self) -> None:
        require_pattern("code", self.code, GAME_CODE)
        _require_text("name", self.name)


@dataclass(frozen=True, kw_only=True)
class CardSet:
    game_id: int
    print_line: PrintLine
    code: str
    name: str
    first_seen_at: datetime
    first_seen_source: str
    release_date: date | None = None
    id: int | None = None

    def __post_init__(self) -> None:
        require_pattern("code", self.code, SET_CODE)
        _require_text("name", self.name)
        _require_text("first_seen_source", self.first_seen_source)
        object.__setattr__(self, "first_seen_at", _as_utc("first_seen_at", self.first_seen_at))


@dataclass(frozen=True, kw_only=True)
class _Product:
    set_id: int
    language: Language
    name: str
    first_seen_at: datetime
    first_seen_source: str
    release_date: date | None = None
    lifecycle: ProductLifecycle = ProductLifecycle.UNKNOWN
    id: int | None = None

    def __post_init__(self) -> None:
        _require_text("name", self.name)
        _require_text("first_seen_source", self.first_seen_source)
        object.__setattr__(self, "first_seen_at", _as_utc("first_seen_at", self.first_seen_at))


@dataclass(frozen=True, kw_only=True)
class Single(_Product):
    kind: ClassVar[ProductKind] = ProductKind.SINGLE
    printed_number: str
    variant: SingleVariant
    rarity: str | None = None

    def __post_init__(self) -> None:
        super().__post_init__()
        canonical_number(self.printed_number)

    @property
    def number(self) -> str:
        """Natural-key number, always derived from the printed one."""
        return canonical_number(self.printed_number)


@dataclass(frozen=True, kw_only=True)
class SealedProduct(_Product):
    kind: ClassVar[ProductKind] = ProductKind.SEALED
    product_type: SealedProductType
    region: Region = Region.GLOBAL
    edition: str = "standard"
    exclusivity: str | None = None
    msrp: Money | None = None

    def __post_init__(self) -> None:
        super().__post_init__()
        require_pattern("edition", self.edition, EDITION)
        if self.msrp is not None and self.msrp.amount < 0:
            raise ValueError("msrp must not be negative")


Product = Single | SealedProduct
