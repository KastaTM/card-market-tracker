"""Repository protocols of the catalog. Implementations live in `infrastructure.db`.

The caller owns the transaction: repositories write but never commit. `add`
returns the stored entity with its new surrogate ID and rejects one that already
has an ID. Games are created by data migrations, so they are read-only here.

A duplicate natural key is not an expected outcome: look it up with `find_*`
first. `add` then raises the storage layer's error, which is fatal to the
transaction and must be left to roll it back.
"""

from __future__ import annotations

from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from card_market_tracker.catalog.entities import (
    CandidateProduct,
    CardSet,
    ExternalIdMapping,
    Game,
    Product,
    SealedProduct,
    Single,
)
from card_market_tracker.catalog.enums import (
    Language,
    PrintLine,
    Region,
    SealedProductType,
    SingleVariant,
)


class GameRepository(Protocol):
    def get_by_code(self, code: str) -> Game | None: ...


class CardSetRepository(Protocol):
    def add(self, card_set: CardSet) -> CardSet: ...

    def get(self, set_id: int) -> CardSet | None: ...

    def find_by_key(self, game_id: int, print_line: PrintLine, code: str) -> CardSet | None: ...

    def update_attributes(self, card_set: CardSet) -> None:
        """Store `name`, `release_date` and `updated_at` of a stored set; nothing else may
        differ from the stored row (ADR-0004: automation never edits a natural key)."""
        ...


class ProductRepository(Protocol):
    def add(self, product: Product) -> Product: ...

    def get(self, product_id: int) -> Product | None: ...

    def find_single(
        self, set_id: int, number: str, language: Language, variant: SingleVariant
    ) -> Single | None: ...

    def find_sealed(
        self,
        set_id: int,
        product_type: SealedProductType,
        language: Language,
        region: Region,
        edition: str,
    ) -> SealedProduct | None: ...

    def update_attributes(self, product: Product) -> None:
        """Store `name`, `release_date`, `updated_at` and the single's `rarity` or the sealed
        product's `msrp`; nothing else may differ from the stored row (ADR-0004)."""
        ...


class ExternalIdMappingRepository(Protocol):
    """Automation never re-points a mapping (ADR-0004), so there is no update."""

    def add(self, mapping: ExternalIdMapping) -> ExternalIdMapping: ...

    def find(self, source: str, external_id: str) -> ExternalIdMapping | None: ...


class CandidateProductRepository(Protocol):
    def add(self, candidate: CandidateProduct) -> CandidateProduct: ...

    def get(self, candidate_id: int) -> CandidateProduct | None: ...

    def find_open(self, source: str, external_id: str) -> CandidateProduct | None:
        """The only `OPEN` candidate of this source record, if any."""
        ...

    def find_latest(self, source: str, external_id: str) -> CandidateProduct | None:
        """The candidate created last, whatever its status."""
        ...

    def update(self, candidate: CandidateProduct) -> None:
        """Store a new state; `source`, `external_id` and `first_seen_at` never change."""
        ...


class UnitStateRepository(Protocol):
    """What a source last stored per unit, for its skip rule (ADR-0005, TD-015)."""

    def fingerprints(self, source: str) -> dict[str, str]:
        """Unit key -> fingerprint, for every unit of `source` stored so far."""
        ...

    def record(self, source: str, unit_key: str, fingerprint: str, at: datetime) -> None:
        """Insert or replace the unit's fingerprint, in the caller's transaction."""
        ...


@dataclass(frozen=True)
class CatalogRepositories:
    """Every catalog repository, bound to one transaction."""

    games: GameRepository
    sets: CardSetRepository
    products: ProductRepository
    mappings: ExternalIdMappingRepository
    candidates: CandidateProductRepository
    unit_state: UnitStateRepository


class UnitOfWork(Protocol):
    def transaction(self) -> AbstractContextManager[CatalogRepositories]:
        """Repositories in one transaction: commit when the block ends, roll back on error."""
        ...
