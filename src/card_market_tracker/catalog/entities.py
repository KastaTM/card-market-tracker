"""Canonical catalog entities (ADR-0003).

`id` is the CMT surrogate ID: `None` until a repository stores the entity.
External IDs are never part of the canonical entities: they live only in
`ExternalIdMapping` and `CandidateProduct`.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any, ClassVar

from card_market_tracker.catalog.enums import (
    CandidateReason,
    CandidateStatus,
    EntityType,
    Language,
    MatchMethod,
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
    SOURCE_ID,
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


def _set_timestamps(entity: CardSet | _Product) -> None:
    """UTC timestamps; `updated_at` defaults to `first_seen_at` (a new row is unchanged)."""
    first_seen = _as_utc("first_seen_at", entity.first_seen_at)
    updated = first_seen if entity.updated_at is None else _as_utc("updated_at", entity.updated_at)
    object.__setattr__(entity, "first_seen_at", first_seen)
    object.__setattr__(entity, "updated_at", updated)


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
    updated_at: datetime | None = None  # None: first_seen_at
    id: int | None = None

    def __post_init__(self) -> None:
        require_pattern("code", self.code, SET_CODE)
        _require_text("name", self.name)
        _require_text("first_seen_source", self.first_seen_source)
        _set_timestamps(self)


@dataclass(frozen=True, kw_only=True)
class _Product:
    set_id: int
    language: Language
    name: str
    first_seen_at: datetime
    first_seen_source: str
    release_date: date | None = None
    lifecycle: ProductLifecycle = ProductLifecycle.UNKNOWN
    updated_at: datetime | None = None  # None: first_seen_at
    id: int | None = None

    def __post_init__(self) -> None:
        _require_text("name", self.name)
        _require_text("first_seen_source", self.first_seen_source)
        _set_timestamps(self)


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


@dataclass(frozen=True, kw_only=True)
class ExternalIdMapping:
    """`(source, external_id)` -> one canonical set or product (ADR-0003).

    `canonical_id` is a set or product surrogate ID, as `entity_type` says.
    """

    source: str
    external_id: str
    entity_type: EntityType
    canonical_id: int
    match_method: MatchMethod
    match_confidence: Decimal  # 0.000 to 1.000, three decimals (ADR-0004)
    created_at: datetime
    updated_at: datetime
    id: int | None = None

    def __post_init__(self) -> None:
        require_pattern("source", self.source, SOURCE_ID)
        _require_text("external_id", self.external_id)
        confidence = self.match_confidence
        if not isinstance(confidence, Decimal):
            raise TypeError("match_confidence must be Decimal, never float")
        if (
            not confidence.is_finite()
            or not 0 <= confidence <= 1
            or confidence != confidence.quantize(Decimal("0.001"))
        ):
            raise ValueError(f"match_confidence must be 0.000 to 1.000: {confidence}")
        object.__setattr__(self, "created_at", _as_utc("created_at", self.created_at))
        object.__setattr__(self, "updated_at", _as_utc("updated_at", self.updated_at))


@dataclass(frozen=True, kw_only=True)
class CandidateProduct:
    """A source record waiting for review. Not a product: its ID is not a product ID."""

    source: str
    external_id: str
    # The validated ingestion record as a JSON object.
    record: Mapping[str, Any] = field(hash=False)
    reason: CandidateReason
    first_seen_at: datetime
    last_seen_at: datetime
    normalized_key: str | None = None  # `None` when the natural key is incomplete
    status: CandidateStatus = CandidateStatus.OPEN
    linked_product_id: int | None = None
    id: int | None = None

    def __post_init__(self) -> None:
        require_pattern("source", self.source, SOURCE_ID)
        _require_text("external_id", self.external_id)
        if self.normalized_key is not None:
            _require_text("normalized_key", self.normalized_key)
        if (self.status is CandidateStatus.LINKED) != (self.linked_product_id is not None):
            raise ValueError("linked_product_id is set when, and only when, status is LINKED")
        if not isinstance(self.record, Mapping):
            raise TypeError("record must be a JSON object")
        # A private copy in the form a read returns (tuples become lists).
        stored = json.loads(json.dumps(dict(self.record), allow_nan=False))
        object.__setattr__(self, "record", stored)
        object.__setattr__(self, "first_seen_at", _as_utc("first_seen_at", self.first_seen_at))
        object.__setattr__(self, "last_seen_at", _as_utc("last_seen_at", self.last_seen_at))
