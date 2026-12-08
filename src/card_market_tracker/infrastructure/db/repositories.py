"""SQLAlchemy implementations of the catalog repository protocols.

Rows never leave this module: callers get domain entities. The session and its
transaction belong to the caller.
"""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

from sqlalchemy import select
from sqlalchemy.orm import Session

from card_market_tracker.catalog.entities import (
    CardSet,
    Game,
    Product,
    SealedProduct,
    Single,
    ensure_language_fits,
)
from card_market_tracker.catalog.enums import (
    Language,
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
    CardSetRepository,
    GameRepository,
    ProductRepository,
)
from card_market_tracker.infrastructure.db.models import CardSetRow, GameRow, ProductRow


def _reject_id(entity: CardSet | Product) -> None:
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
        )
        self._session.add(row)
        self._session.flush()
        return replace(card_set, id=row.id)

    def get(self, set_id: int) -> CardSet | None:
        row = self._session.get(CardSetRow, set_id)
        return None if row is None else _to_set(row)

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
        product_type=SealedProductType(row.product_type),
        region=Region(row.region),
        edition=row.edition,
        exclusivity=row.exclusivity,
        msrp=msrp,
    )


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
        return _to_single(row) if row.kind == ProductKind.SINGLE else _to_sealed(row)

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


if TYPE_CHECKING:

    def _implements_protocols(session: Session) -> None:
        """Type-check only: mypy fails here if an implementation drifts from its protocol."""
        _games: GameRepository = SqlGameRepository(session)
        _sets: CardSetRepository = SqlCardSetRepository(session)
        _products: ProductRepository = SqlProductRepository(session)
