"""AC-05 / AC-07: catalog tables, constraints, seed data, drift and repositories (ADR-0003)."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import closing
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Engine, select, text
from sqlalchemy.exc import IntegrityError, StatementError
from sqlalchemy.orm import Session

from card_market_tracker.catalog.entities import CardSet, SealedProduct, Single
from card_market_tracker.catalog.enums import (
    Language,
    PrintLine,
    ProductLifecycle,
    Region,
    SealedProductType,
    SingleVariant,
)
from card_market_tracker.catalog.money import Money
from card_market_tracker.catalog.repositories import (
    CardSetRepository,
    GameRepository,
    ProductRepository,
)
from card_market_tracker.infrastructure.db import engine as db_engine
from card_market_tracker.infrastructure.db import migrate
from card_market_tracker.infrastructure.db.models import Base, CardSetRow
from card_market_tracker.infrastructure.db.repositories import (
    SqlCardSetRepository,
    SqlGameRepository,
    SqlProductRepository,
)

SEEN = datetime(2026, 12, 8, 10, 30, 0, 123456, tzinfo=UTC)


@pytest.fixture
def engine(tmp_path: Path) -> Iterator[Engine]:
    engine = db_engine.create_db_engine(tmp_path / "cmt.sqlite3")
    migrate.upgrade(engine)
    yield engine
    engine.dispose()


@pytest.fixture
def session(engine: Engine) -> Iterator[Session]:
    with Session(engine) as session:
        yield session


def _add_set(session: Session, code: str = "sv03.5", **changes: Any) -> CardSet:
    game = SqlGameRepository(session).get_by_code("pokemon")
    assert game is not None and game.id is not None
    values: dict[str, Any] = {
        "game_id": game.id,
        "print_line": PrintLine.INTERNATIONAL,
        "code": code,
        "name": "151",
        "first_seen_at": SEEN,
        "first_seen_source": "tcgdex",
    }
    return SqlCardSetRepository(session).add(CardSet(**(values | changes)))


def _single(set_id: int, **changes: Any) -> Single:
    values: dict[str, Any] = {
        "set_id": set_id,
        "language": Language.ES,
        "name": "Bulbasaur",
        "first_seen_at": SEEN,
        "first_seen_source": "tcgdex",
        "printed_number": "001/165",
        "variant": SingleVariant.NORMAL,
    }
    return Single(**(values | changes))


def _sealed(set_id: int, **changes: Any) -> SealedProduct:
    values: dict[str, Any] = {
        "set_id": set_id,
        "language": Language.ES,
        "name": "Elite Trainer Box",
        "first_seen_at": SEEN,
        "first_seen_source": "curated-sealed",
        "product_type": SealedProductType.ELITE_TRAINER_BOX,
    }
    return SealedProduct(**(values | changes))


def _id(entity: CardSet | Single | SealedProduct) -> int:
    assert entity.id is not None
    return entity.id


# -- seed data -------------------------------------------------------------------------


def test_data_migration_creates_pokemon_and_misc_sets(session: Session) -> None:
    game = SqlGameRepository(session).get_by_code("pokemon")
    assert game is not None and game.id is not None
    rows = session.execute(text("SELECT code FROM game")).scalars().all()
    assert rows == ["pokemon"]
    sets = SqlCardSetRepository(session)
    for print_line in PrintLine:
        misc = sets.find_by_key(game.id, print_line, "misc")
        assert misc is not None
        assert misc.first_seen_source == "cmt-migration"
    assert session.execute(text("SELECT COUNT(*) FROM card_set")).scalar() == len(PrintLine)


@pytest.mark.parametrize(
    ("table", "enum"),
    [("single_variant", SingleVariant), ("sealed_product_type", SealedProductType)],
)
def test_lookup_table_matches_domain_enum(
    session: Session, table: str, enum: type[SingleVariant] | type[SealedProductType]
) -> None:
    codes = session.execute(text(f"SELECT code FROM {table}")).scalars().all()
    assert sorted(codes) == sorted(v.value for v in enum)


# -- natural keys ----------------------------------------------------------------------


def test_single_natural_key_unique(session: Session) -> None:
    set_id = _id(_add_set(session))
    products = SqlProductRepository(session)
    products.add(_single(set_id))
    products.add(_single(set_id, language=Language.EN))
    products.add(_single(set_id, variant=SingleVariant.REVERSE_HOLO))
    products.add(_single(set_id, printed_number="002/165"))
    with pytest.raises(IntegrityError, match="UNIQUE"):
        products.add(_single(set_id, printed_number="1", name="Same key, other print"))


def test_sealed_natural_key_includes_language(session: Session) -> None:
    set_id = _id(_add_set(session))
    products = SqlProductRepository(session)
    spanish = products.add(_sealed(set_id))
    english = products.add(_sealed(set_id, language=Language.EN))
    assert spanish.id != english.id
    products.add(_sealed(set_id, region=Region.EU))
    products.add(_sealed(set_id, edition="pokemon-center"))
    products.add(_sealed(set_id, product_type=SealedProductType.BOOSTER_BOX))
    with pytest.raises(IntegrityError, match="UNIQUE"):
        products.add(_sealed(set_id, name="Same key twice"))


def test_set_natural_key_unique_per_print_line(session: Session) -> None:
    _add_set(session)
    _add_set(session, print_line=PrintLine.JAPAN)
    with pytest.raises(IntegrityError, match="UNIQUE"):
        _add_set(session, name="Same code again")


def test_reserved_misc_code_cannot_be_added(session: Session) -> None:
    with pytest.raises(ValueError, match="misc"):
        _add_set(session, code="misc")


# -- repositories ------------------------------------------------------------------------


def test_set_roundtrips(engine: Engine) -> None:
    with Session(engine) as session, session.begin():
        added = _add_set(session, release_date=date(2023, 9, 22))
    with Session(engine) as session:
        sets = SqlCardSetRepository(session)
        assert sets.get(_id(added)) == added
        assert sets.find_by_key(added.game_id, added.print_line, added.code) == added
        assert sets.get(9999) is None
        assert sets.find_by_key(added.game_id, PrintLine.JAPAN, added.code) is None


def test_single_roundtrips(engine: Engine) -> None:
    with Session(engine) as session, session.begin():
        set_id = _id(_add_set(session))
        added = SqlProductRepository(session).add(
            _single(
                set_id,
                rarity="Common",
                release_date=date(2023, 9, 22),
                lifecycle=ProductLifecycle.RELEASED,
            )
        )
    with Session(engine) as session:
        products = SqlProductRepository(session)
        assert products.get(_id(added)) == added
        assert products.find_single(set_id, "001", Language.ES, SingleVariant.NORMAL) == added
        assert products.find_single(set_id, "1", Language.EN, SingleVariant.NORMAL) is None
        assert products.get(9999) is None


def test_msrp_roundtrips_as_decimal(engine: Engine) -> None:
    with Session(engine) as session, session.begin():
        set_id = _id(_add_set(session))
        added = SqlProductRepository(session).add(
            _sealed(set_id, msrp=Money(Decimal("59.99"), "EUR"), exclusivity="retailer")
        )
    with Session(engine) as session:
        products = SqlProductRepository(session)
        loaded = products.find_sealed(
            set_id,
            SealedProductType.ELITE_TRAINER_BOX,
            Language.ES,
            Region.GLOBAL,
            "standard",
        )
        assert loaded == added == products.get(_id(added))
        assert isinstance(loaded, SealedProduct) and loaded.msrp is not None
        assert isinstance(loaded.msrp.amount, Decimal)
        assert (loaded.msrp.amount, loaded.msrp.currency) == (Decimal("59.99"), "EUR")
        stored = session.execute(
            text("SELECT msrp_amount_minor, typeof(msrp_amount_minor) FROM product")
        ).one()
        assert tuple(stored) == (5999, "integer")


def test_add_rejects_language_outside_print_line(session: Session) -> None:
    set_id = _id(_add_set(session))
    with pytest.raises(ValueError, match="print line"):
        SqlProductRepository(session).add(_single(set_id, language=Language.JA))


def test_add_rejects_unknown_set(session: Session) -> None:
    with pytest.raises(ValueError, match="set"):
        SqlProductRepository(session).add(_single(9999))


def test_add_rejects_caller_chosen_id(session: Session) -> None:
    set_id = _id(_add_set(session))
    with pytest.raises(ValueError, match="id"):
        SqlProductRepository(session).add(replace(_single(set_id), id=500))
    with pytest.raises(ValueError, match="id"):
        _add_set(session, code="me06", id=500)


def test_sql_repositories_work_through_the_protocols(session: Session) -> None:
    games: GameRepository = SqlGameRepository(session)
    sets: CardSetRepository = SqlCardSetRepository(session)
    products: ProductRepository = SqlProductRepository(session)
    game = games.get_by_code("pokemon")
    assert game is not None and game.id is not None
    misc = sets.find_by_key(game.id, PrintLine.INTERNATIONAL, "misc")
    assert misc is not None
    added = products.add(_sealed(_id(misc)))
    assert products.get(_id(added)) == added


def test_reading_a_stale_number_key_fails(session: Session) -> None:
    set_id = _id(_add_set(session))
    products = SqlProductRepository(session)
    added = products.add(_single(set_id))
    session.execute(text("UPDATE product SET number = '001' WHERE id = :id"), {"id": added.id})
    session.expunge_all()
    with pytest.raises(ValueError, match="stored number"):
        products.get(_id(added))


# -- storage forms ---------------------------------------------------------------------


def test_timestamps_are_stored_as_fixed_utc_text(session: Session) -> None:
    madrid = timezone(timedelta(hours=1))
    added = _add_set(
        session,
        first_seen_at=datetime(2026, 12, 8, 11, 30, tzinfo=madrid),
        release_date=date(2023, 9, 22),
    )
    stored = session.execute(
        text("SELECT first_seen_at, release_date FROM card_set WHERE id = :id"),
        {"id": added.id},
    ).one()
    assert tuple(stored) == ("2026-12-08T10:30:00.000000Z", "2023-09-22")


def test_timestamp_type_rejects_naive_datetime(session: Session) -> None:
    row = CardSetRow(
        game_id=1,
        print_line="INTERNATIONAL",
        code="naive",
        name="Naive",
        first_seen_at=datetime(2026, 12, 8),
        first_seen_source="tcgdex",
    )
    session.add(row)
    with pytest.raises(StatementError, match="naive"):
        session.flush()


def test_timestamp_reads_back_aware(session: Session) -> None:
    row = session.execute(select(CardSetRow)).scalars().first()
    assert row is not None
    assert row.first_seen_at.utcoffset() == timedelta(0)


# -- constraints enforced by the database itself ---------------------------------------


BASE_COLUMNS: dict[str, Any] = {
    "set_id": 1,
    "language": "es",
    "name": "X",
    "first_seen_at": "2026-12-08T00:00:00.000000Z",
    "first_seen_source": "test",
}
SINGLE_COLUMNS = BASE_COLUMNS | {
    "kind": "SINGLE",
    "number": "1",
    "printed_number": "001",
    "variant": "NORMAL",
}
SEALED_COLUMNS = BASE_COLUMNS | {
    "kind": "SEALED",
    "product_type": "TIN",
    "region": "GLOBAL",
    "edition": "standard",
}


def _insert(session: Session, table: str, values: dict[str, Any]) -> None:
    columns = ", ".join(values)
    parameters = ", ".join(f":{name}" for name in values)
    session.execute(text(f"INSERT INTO {table} ({columns}) VALUES ({parameters})"), values)


@pytest.mark.parametrize("values", [SINGLE_COLUMNS, SEALED_COLUMNS])
def test_valid_raw_rows_are_accepted(session: Session, values: dict[str, Any]) -> None:
    _insert(session, "product", values)
    lifecycle = session.execute(text("SELECT lifecycle FROM product")).scalar()
    assert lifecycle == "UNKNOWN"


@pytest.mark.parametrize(
    ("values", "constraint"),
    [
        (SINGLE_COLUMNS | {"number": None}, "ck_product_single_columns"),
        (SINGLE_COLUMNS | {"printed_number": None}, "ck_product_single_columns"),
        (SINGLE_COLUMNS | {"variant": None}, "ck_product_single_columns"),
        (SINGLE_COLUMNS | {"region": "EU"}, "ck_product_single_columns"),
        (SINGLE_COLUMNS | {"edition": "standard"}, "ck_product_single_columns"),
        (SINGLE_COLUMNS | {"product_type": "TIN"}, "ck_product_single_columns"),
        (SINGLE_COLUMNS | {"exclusivity": "promo"}, "ck_product_single_columns"),
        (
            SINGLE_COLUMNS | {"msrp_amount_minor": 1, "msrp_currency": "EUR"},
            "ck_product_single_columns",
        ),
        (SEALED_COLUMNS | {"product_type": None}, "ck_product_sealed_columns"),
        (SEALED_COLUMNS | {"region": None}, "ck_product_sealed_columns"),
        (SEALED_COLUMNS | {"edition": None}, "ck_product_sealed_columns"),
        (SEALED_COLUMNS | {"number": "1"}, "ck_product_sealed_columns"),
        (SEALED_COLUMNS | {"printed_number": "1"}, "ck_product_sealed_columns"),
        (SEALED_COLUMNS | {"variant": "NORMAL"}, "ck_product_sealed_columns"),
        (SEALED_COLUMNS | {"rarity": "Rare"}, "ck_product_sealed_columns"),
        (SEALED_COLUMNS | {"msrp_amount_minor": 100}, "ck_product_msrp_pair"),
        (SEALED_COLUMNS | {"msrp_currency": "EUR"}, "ck_product_msrp_pair"),
        (
            SEALED_COLUMNS | {"msrp_amount_minor": -1, "msrp_currency": "EUR"},
            "ck_product_msrp_amount",
        ),
        (
            SEALED_COLUMNS | {"msrp_amount_minor": 59.99, "msrp_currency": "EUR"},
            "ck_product_msrp_amount",
        ),
        (
            SEALED_COLUMNS | {"msrp_amount_minor": 1, "msrp_currency": "EU"},
            "ck_product_msrp_currency",
        ),
        (BASE_COLUMNS | {"kind": "GRADED"}, "ck_product_kind"),
        (SINGLE_COLUMNS | {"language": "fr"}, "ck_product_language"),
        (SINGLE_COLUMNS | {"lifecycle": "SOLD"}, "ck_product_lifecycle"),
        (SEALED_COLUMNS | {"region": "UK"}, "ck_product_region"),
        (SINGLE_COLUMNS | {"variant": "GOLD"}, "FOREIGN KEY"),
        (SEALED_COLUMNS | {"product_type": "CRATE"}, "FOREIGN KEY"),
        (SINGLE_COLUMNS | {"set_id": 9999}, "FOREIGN KEY"),
        (SINGLE_COLUMNS | {"name": None}, "NOT NULL"),
    ],
)
def test_database_rejects_invalid_product(
    session: Session, values: dict[str, Any], constraint: str
) -> None:
    with pytest.raises(IntegrityError, match=constraint):
        _insert(session, "product", values)


def test_database_rejects_unknown_print_line(session: Session) -> None:
    values = {
        "game_id": 1,
        "print_line": "KOREA",
        "code": "x",
        "name": "X",
        "first_seen_at": "2026-12-08T00:00:00.000000Z",
        "first_seen_source": "test",
    }
    with pytest.raises(IntegrityError, match="ck_card_set_print_line"):
        _insert(session, "card_set", values)


@pytest.mark.parametrize(
    "statement",
    [
        "DELETE FROM game",
        "DELETE FROM card_set WHERE id = 1",
        "DELETE FROM single_variant WHERE code = 'NORMAL'",
        "DELETE FROM sealed_product_type WHERE code = 'TIN'",
    ],
)
def test_referenced_rows_cannot_be_deleted(session: Session, statement: str) -> None:
    _insert(session, "product", SINGLE_COLUMNS)
    _insert(session, "product", SEALED_COLUMNS)
    with pytest.raises(IntegrityError, match="FOREIGN KEY"):
        session.execute(text(statement))


def test_every_foreign_key_restricts_delete() -> None:
    keys = [fk for table in Base.metadata.sorted_tables for fk in table.foreign_keys]
    assert keys
    assert {fk.ondelete for fk in keys} == {"RESTRICT"}


def test_deleted_ids_are_never_reused(session: Session) -> None:
    first = _add_set(session)
    session.execute(text("DELETE FROM card_set WHERE id = :id"), {"id": first.id})
    session.expunge_all()
    second = _add_set(session, code="me06")
    assert _id(second) > _id(first)


# -- migrations vs models --------------------------------------------------------------


def _objects(path: Path) -> dict[str, str]:
    with closing(sqlite3.connect(path)) as conn:
        rows = conn.execute(
            "SELECT name, sql FROM sqlite_master "
            "WHERE sql IS NOT NULL AND name NOT IN ('alembic_version', 'sqlite_sequence')"
        ).fetchall()
    return {str(name): " ".join(str(sql).split()) for name, sql in rows}


def test_migrated_schema_sql_matches_models(engine: Engine, tmp_path: Path) -> None:
    """Autogenerate ignores CHECKs, partial WHERE and AUTOINCREMENT (ADR-0003)."""
    from_models = tmp_path / "models.sqlite3"
    models_engine = db_engine.create_db_engine(from_models)
    Base.metadata.create_all(models_engine)
    models_engine.dispose()
    migrated = _objects(tmp_path / "cmt.sqlite3")
    assert migrated == _objects(from_models)
    for table in ("game", "card_set", "product", "external_id_mapping", "candidate_product"):
        assert "AUTOINCREMENT" in migrated[table]
    assert "WHERE status = 'OPEN'" in migrated["uq_candidate_product_open"]
    assert "WHERE kind = 'SINGLE'" in migrated["uq_product_single_key"]
    assert "WHERE kind = 'SEALED'" in migrated["uq_product_sealed_key"]


def test_downgrade_works_with_catalog_data(engine: Engine) -> None:
    with Session(engine) as session, session.begin():
        set_id = _id(_add_set(session))
        SqlProductRepository(session).add(_single(set_id))
        SqlProductRepository(session).add(_sealed(set_id))
        session.execute(
            text(
                "INSERT INTO external_id_mapping (source, external_id, entity_type, set_id,"
                " match_method, match_confidence, created_at, updated_at) VALUES"
                " ('tcgdex', 'x', 'SET', :set_id, 'MANUAL', 1000, :at, :at)"
            ),
            {"set_id": set_id, "at": "2026-12-08T00:00:00.000000Z"},
        )
    migrate.downgrade(engine, "base")
    with engine.connect() as conn:
        tables = conn.execute(text("SELECT name FROM sqlite_master WHERE type='table'"))
        assert set(tables.scalars()) <= {"alembic_version", "sqlite_sequence"}
