"""SQLAlchemy implementations of the catalog repository protocols.

Rows never leave this module: callers get domain entities. The session and its
transaction belong to the caller.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING

from sqlalchemy import select
from sqlalchemy.orm import Session

from card_market_tracker.catalog.entities import (
    CandidateProduct,
    CardSet,
    ExternalIdMapping,
    Game,
    Product,
    SealedProduct,
    Single,
    ensure_language_fits,
)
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
from card_market_tracker.catalog.identity import RESERVED_SET_CODE, canonical_number
from card_market_tracker.catalog.money import Money
from card_market_tracker.catalog.repositories import (
    CandidateProductRepository,
    CardSetRepository,
    ExternalIdMappingRepository,
    GameRepository,
    ProductRepository,
    UnitStateRepository,
)
from card_market_tracker.infrastructure.db.models import (
    CandidateProductRow,
    CardSetRow,
    ExternalIdMappingRow,
    GameRow,
    ProductRow,
    SourceUnitStateRow,
)


def _reject_id(entity: CardSet | Product | ExternalIdMapping | CandidateProduct) -> None:
    if entity.id is not None:
        raise ValueError("surrogate id is assigned by the database, never by the caller")


class SqlGameRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def get_by_code(self, code: str) -> Game | None:
        row = self._session.scalars(select(GameRow).where(GameRow.code == code)).one_or_none()
        return None if row is None else Game(id=row.id, code=row.code, name=row.name)


def _to_set(row: CardSetRow) -> CardSet:
    return CardSet(
        id=row.id,
        game_id=row.game_id,
        print_line=PrintLine(row.print_line),
        code=row.code,
        name=row.name,
        release_date=row.release_date,
        first_seen_at=row.first_seen_at,
        first_seen_source=row.first_seen_source,
        updated_at=row.updated_at,
    )


class SqlCardSetRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def add(self, card_set: CardSet) -> CardSet:
        _reject_id(card_set)
        if card_set.code == RESERVED_SET_CODE:
            raise ValueError(f"the {RESERVED_SET_CODE!r} sets exist only by data migration")
        row = CardSetRow(
            game_id=card_set.game_id,
            print_line=card_set.print_line.value,
            code=card_set.code,
            name=card_set.name,
            release_date=card_set.release_date,
            first_seen_at=card_set.first_seen_at,
            first_seen_source=card_set.first_seen_source,
            updated_at=card_set.updated_at,
        )
        self._session.add(row)
        self._session.flush()
        return replace(card_set, id=row.id)

    def get(self, set_id: int) -> CardSet | None:
        row = self._session.get(CardSetRow, set_id)
        return None if row is None else _to_set(row)

    def update_attributes(self, card_set: CardSet) -> None:
        row = None if card_set.id is None else self._session.get(CardSetRow, card_set.id)
        if row is None:
            raise ValueError(f"unknown set id: {card_set.id}")
        if _to_set(row) != replace(
            card_set, name=row.name, release_date=row.release_date, updated_at=row.updated_at
        ):
            raise ValueError(f"set {row.id}: only name, release date and updated_at may change")
        row.name, row.release_date = card_set.name, card_set.release_date
        row.updated_at = card_set.updated_at
        self._session.flush()

    def find_by_key(self, game_id: int, print_line: PrintLine, code: str) -> CardSet | None:
        statement = select(CardSetRow).where(
            CardSetRow.game_id == game_id,
            CardSetRow.print_line == print_line.value,
            CardSetRow.code == code,
        )
        row = self._session.scalars(statement).one_or_none()
        return None if row is None else _to_set(row)


def _to_row(product: Product) -> ProductRow:
    row = ProductRow(
        kind=product.kind.value,
        set_id=product.set_id,
        language=product.language.value,
        name=product.name,
        release_date=product.release_date,
        lifecycle=product.lifecycle.value,
        first_seen_at=product.first_seen_at,
        first_seen_source=product.first_seen_source,
        updated_at=product.updated_at,
    )
    if isinstance(product, Single):
        row.number = product.number
        row.printed_number = product.printed_number
        row.variant = product.variant.value
        row.rarity = product.rarity
    else:
        row.product_type = product.product_type.value
        row.region = product.region.value
        row.edition = product.edition
        row.exclusivity = product.exclusivity
        if product.msrp is not None:
            row.msrp_amount_minor = product.msrp.to_minor_units()
            row.msrp_currency = product.msrp.currency
    return row


def _to_single(row: ProductRow) -> Single:
    if row.printed_number is None or row.variant is None:
        raise ValueError(f"product {row.id}: incomplete single row")
    # The entity derives its number, so a stored key from an older rule must not pass.
    if row.number != canonical_number(row.printed_number):
        raise ValueError(f"product {row.id}: stored number does not match the printed one")
    return Single(
        id=row.id,
        set_id=row.set_id,
        language=Language(row.language),
        name=row.name,
        release_date=row.release_date,
        lifecycle=ProductLifecycle(row.lifecycle),
        first_seen_at=row.first_seen_at,
        first_seen_source=row.first_seen_source,
        updated_at=row.updated_at,
        printed_number=row.printed_number,
        variant=SingleVariant(row.variant),
        rarity=row.rarity,
    )


def _to_sealed(row: ProductRow) -> SealedProduct:
    if row.product_type is None or row.region is None or row.edition is None:
        raise ValueError(f"product {row.id}: incomplete sealed row")
    msrp = None
    if row.msrp_amount_minor is not None and row.msrp_currency is not None:
        msrp = Money.from_minor_units(row.msrp_amount_minor, row.msrp_currency)
    return SealedProduct(
        id=row.id,
        set_id=row.set_id,
        language=Language(row.language),
        name=row.name,
        release_date=row.release_date,
        lifecycle=ProductLifecycle(row.lifecycle),
        first_seen_at=row.first_seen_at,
        first_seen_source=row.first_seen_source,
        updated_at=row.updated_at,
        product_type=SealedProductType(row.product_type),
        region=Region(row.region),
        edition=row.edition,
        exclusivity=row.exclusivity,
        msrp=msrp,
    )


def _to_product(row: ProductRow) -> Product:
    return _to_single(row) if row.kind == ProductKind.SINGLE else _to_sealed(row)


def _without_attributes(product: Product) -> Product:
    """`product` with the attributes an authority may change (ADR-0004) blanked out."""
    blank = replace(product, name="-", release_date=None, updated_at=product.first_seen_at)
    if isinstance(blank, Single):
        return replace(blank, rarity=None)
    return replace(blank, msrp=None)


class SqlProductRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def add(self, product: Product) -> Product:
        _reject_id(product)
        card_set = self._session.get(CardSetRow, product.set_id)
        if card_set is None:
            raise ValueError(f"unknown set id: {product.set_id}")
        ensure_language_fits(PrintLine(card_set.print_line), product.language)
        row = _to_row(product)
        self._session.add(row)
        self._session.flush()
        return replace(product, id=row.id)

    def get(self, product_id: int) -> Product | None:
        row = self._session.get(ProductRow, product_id)
        if row is None:
            return None
        return _to_product(row)

    def update_attributes(self, product: Product) -> None:
        row = None if product.id is None else self._session.get(ProductRow, product.id)
        if row is None:
            raise ValueError(f"unknown product id: {product.id}")
        stored = _to_product(row)
        if _without_attributes(stored) != _without_attributes(product):
            raise ValueError(
                f"product {row.id}: only name, rarity, release date, MSRP and updated_at may change"
            )
        row.name, row.release_date = product.name, product.release_date
        row.updated_at = product.updated_at
        if isinstance(product, Single):
            row.rarity = product.rarity
        else:
            row.msrp_amount_minor = None if product.msrp is None else product.msrp.to_minor_units()
            row.msrp_currency = None if product.msrp is None else product.msrp.currency
        self._session.flush()

    def find_single(
        self, set_id: int, number: str, language: Language, variant: SingleVariant
    ) -> Single | None:
        statement = select(ProductRow).where(
            ProductRow.kind == ProductKind.SINGLE.value,
            ProductRow.set_id == set_id,
            ProductRow.number == canonical_number(number),
            ProductRow.language == language.value,
            ProductRow.variant == variant.value,
        )
        row = self._session.scalars(statement).one_or_none()
        return None if row is None else _to_single(row)

    def find_sealed(
        self,
        set_id: int,
        product_type: SealedProductType,
        language: Language,
        region: Region,
        edition: str,
    ) -> SealedProduct | None:
        statement = select(ProductRow).where(
            ProductRow.kind == ProductKind.SEALED.value,
            ProductRow.set_id == set_id,
            ProductRow.product_type == product_type.value,
            ProductRow.language == language.value,
            ProductRow.region == region.value,
            ProductRow.edition == edition,
        )
        row = self._session.scalars(statement).one_or_none()
        return None if row is None else _to_sealed(row)


def _to_mapping(row: ExternalIdMappingRow) -> ExternalIdMapping:
    entity_type = EntityType(row.entity_type)
    canonical_id = row.set_id if entity_type is EntityType.SET else row.product_id
    if canonical_id is None:
        raise ValueError(f"mapping {row.id}: no {entity_type} reference")
    return ExternalIdMapping(
        id=row.id,
        source=row.source,
        external_id=row.external_id,
        entity_type=entity_type,
        canonical_id=canonical_id,
        match_method=MatchMethod(row.match_method),
        match_confidence=Decimal(row.match_confidence).scaleb(-3),
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


class SqlExternalIdMappingRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def add(self, mapping: ExternalIdMapping) -> ExternalIdMapping:
        _reject_id(mapping)
        is_set = mapping.entity_type is EntityType.SET
        row = ExternalIdMappingRow(
            source=mapping.source,
            external_id=mapping.external_id,
            entity_type=mapping.entity_type.value,
            set_id=mapping.canonical_id if is_set else None,
            product_id=None if is_set else mapping.canonical_id,
            match_method=mapping.match_method.value,
            match_confidence=int(mapping.match_confidence.scaleb(3)),
            created_at=mapping.created_at,
            updated_at=mapping.updated_at,
        )
        self._session.add(row)
        self._session.flush()
        return replace(mapping, id=row.id)

    def find(self, source: str, external_id: str) -> ExternalIdMapping | None:
        statement = select(ExternalIdMappingRow).where(
            ExternalIdMappingRow.source == source,
            ExternalIdMappingRow.external_id == external_id,
        )
        row = self._session.scalars(statement).one_or_none()
        return None if row is None else _to_mapping(row)


def _to_candidate(row: CandidateProductRow) -> CandidateProduct:
    return CandidateProduct(
        id=row.id,
        source=row.source,
        external_id=row.external_id,
        record=row.record,
        normalized_key=row.normalized_key,
        reason=CandidateReason(row.reason),
        status=CandidateStatus(row.status),
        linked_product_id=row.linked_product_id,
        first_seen_at=row.first_seen_at,
        last_seen_at=row.last_seen_at,
    )


def _write_state(row: CandidateProductRow, candidate: CandidateProduct) -> None:
    row.record = dict(candidate.record)
    row.normalized_key = candidate.normalized_key
    row.reason = candidate.reason.value
    row.status = candidate.status.value
    row.linked_product_id = candidate.linked_product_id
    row.last_seen_at = candidate.last_seen_at


class SqlCandidateProductRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def add(self, candidate: CandidateProduct) -> CandidateProduct:
        _reject_id(candidate)
        row = CandidateProductRow(
            source=candidate.source,
            external_id=candidate.external_id,
            first_seen_at=candidate.first_seen_at,
        )
        _write_state(row, candidate)
        self._session.add(row)
        self._session.flush()
        return replace(candidate, id=row.id)

    def get(self, candidate_id: int) -> CandidateProduct | None:
        row = self._session.get(CandidateProductRow, candidate_id)
        return None if row is None else _to_candidate(row)

    def find_open(self, source: str, external_id: str) -> CandidateProduct | None:
        statement = select(CandidateProductRow).where(
            CandidateProductRow.source == source,
            CandidateProductRow.external_id == external_id,
            CandidateProductRow.status == CandidateStatus.OPEN.value,
        )
        row = self._session.scalars(statement).one_or_none()
        return None if row is None else _to_candidate(row)

    def find_latest(self, source: str, external_id: str) -> CandidateProduct | None:
        statement = (
            select(CandidateProductRow)
            .where(
                CandidateProductRow.source == source,
                CandidateProductRow.external_id == external_id,
            )
            # IDs only grow; timestamps depend on the host clock.
            .order_by(CandidateProductRow.id.desc())
            .limit(1)
        )
        row = self._session.scalars(statement).one_or_none()
        return None if row is None else _to_candidate(row)

    def update(self, candidate: CandidateProduct) -> None:
        row = None if candidate.id is None else self._session.get(CandidateProductRow, candidate.id)
        if row is None:
            raise ValueError(f"unknown candidate id: {candidate.id}")
        stored = (row.source, row.external_id, row.first_seen_at)
        if stored != (candidate.source, candidate.external_id, candidate.first_seen_at):
            raise ValueError(f"candidate {row.id}: identity fields never change")
        _write_state(row, candidate)
        self._session.flush()


class SqlUnitStateRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def fingerprints(self, source: str) -> dict[str, str]:
        statement = select(SourceUnitStateRow.unit_key, SourceUnitStateRow.fingerprint).where(
            SourceUnitStateRow.source_id == source
        )
        return {key: fingerprint for key, fingerprint in self._session.execute(statement).all()}

    def record(self, source: str, unit_key: str, fingerprint: str, at: datetime) -> None:
        self._session.merge(
            SourceUnitStateRow(
                source_id=source, unit_key=unit_key, fingerprint=fingerprint, completed_at=at
            )
        )
        self._session.flush()


if TYPE_CHECKING:

    def _implements_protocols(session: Session) -> None:
        """Type-check only: mypy fails here if an implementation drifts from its protocol."""
        _games: GameRepository = SqlGameRepository(session)
        _sets: CardSetRepository = SqlCardSetRepository(session)
        _products: ProductRepository = SqlProductRepository(session)
        _mappings: ExternalIdMappingRepository = SqlExternalIdMappingRepository(session)
        _candidates: CandidateProductRepository = SqlCandidateProductRepository(session)
        _unit_state: UnitStateRepository = SqlUnitStateRepository(session)
