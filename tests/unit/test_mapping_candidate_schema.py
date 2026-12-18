"""AC-05 / AC-08 / AC-09: external-ID mapping and candidate queue (ADR-0003, ADR-0004)."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Engine, inspect, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from card_market_tracker.catalog.entities import CandidateProduct, ExternalIdMapping
from card_market_tracker.catalog.enums import (
    CandidateReason,
    CandidateStatus,
    EntityType,
    MatchMethod,
)
from card_market_tracker.catalog.repositories import (
    CandidateProductRepository,
    ExternalIdMappingRepository,
)
from card_market_tracker.infrastructure.db import engine as db_engine
from card_market_tracker.infrastructure.db import migrate
from card_market_tracker.infrastructure.db.repositories import (
    SqlCandidateProductRepository,
    SqlExternalIdMappingRepository,
)

SEEN = datetime(2026, 12, 8, 10, 30, 0, 123456, tzinfo=UTC)
LATER = SEEN + timedelta(days=1)
STAMP = "2026-12-08T00:00:00.000000Z"
QUEUE_TABLES = {"external_id_mapping", "candidate_product"}
OBSERVATION_TABLES = {"market_series", "market_snapshot"}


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


def _add_product(session: Session) -> int:
    result = session.execute(
        text(
            "INSERT INTO product (kind, set_id, language, name, first_seen_at,"
            " first_seen_source, number, printed_number, variant)"
            " VALUES ('SINGLE', 1, 'es', 'X', :at, 'test', '1', '001', 'NORMAL')"
            " RETURNING id"
        ),
        {"at": STAMP},
    )
    return int(result.scalar_one())


def _mapping(**changes: Any) -> ExternalIdMapping:
    values: dict[str, Any] = {
        "source": "tcgdex",
        "external_id": "set:INTERNATIONAL:me06",
        "entity_type": EntityType.SET,
        "canonical_id": 1,
        "match_method": MatchMethod.CREATED_FROM_SOURCE,
        "match_confidence": Decimal("1.000"),
        "created_at": SEEN,
        "updated_at": SEEN,
    }
    return ExternalIdMapping(**(values | changes))


def _candidate(**changes: Any) -> CandidateProduct:
    values: dict[str, Any] = {
        "source": "tcgdex",
        "external_id": "card:sv03.5-001:es:reverse",
        "record": {"name": "Bulbasaur", "number": "001", "variants": ["reverse"]},
        "normalized_key": "INTERNATIONAL|sv03.5|1|es|REVERSE_HOLO",
        "reason": CandidateReason.SET_NOT_FOUND,
        "first_seen_at": SEEN,
        "last_seen_at": SEEN,
    }
    return CandidateProduct(**(values | changes))


def _insert(session: Session, table: str, values: dict[str, Any]) -> None:
    columns = ", ".join(values)
    parameters = ", ".join(f":{name}" for name in values)
    session.execute(text(f"INSERT INTO {table} ({columns}) VALUES ({parameters})"), values)


# -- external-ID mapping ----------------------------------------------------------------


def test_external_id_mapping_unique_per_source(session: Session) -> None:
    mappings = SqlExternalIdMappingRepository(session)
    mappings.add(_mapping())
    mappings.add(_mapping(source="pokemontcg-io"))  # same external ID, another source
    mappings.add(_mapping(external_id="set:INTERNATIONAL:me6"))  # same entity, twice
    with pytest.raises(IntegrityError, match="UNIQUE"):
        mappings.add(_mapping(match_method=MatchMethod.MANUAL))


def test_mapping_roundtrips_for_sets_and_products(engine: Engine) -> None:
    with Session(engine) as session, session.begin():
        product_id = _add_product(session)
        mappings = SqlExternalIdMappingRepository(session)
        of_set = mappings.add(_mapping())
        of_product = mappings.add(
            _mapping(
                external_id="card:sv03.5-001:es:normal",
                entity_type=EntityType.PRODUCT,
                canonical_id=product_id,
                match_method=MatchMethod.EXACT_NATURAL_KEY,
                updated_at=LATER,
            )
        )
    with Session(engine) as session:
        reader: ExternalIdMappingRepository = SqlExternalIdMappingRepository(session)
        assert reader.find("tcgdex", of_set.external_id) == of_set
        assert reader.find("tcgdex", of_product.external_id) == of_product
        assert reader.find("tcgdex", "card:unknown") is None
        rows = session.execute(
            text(
                "SELECT set_id, product_id, match_confidence, typeof(match_confidence),"
                " created_at FROM external_id_mapping ORDER BY id"
            )
        ).all()
    stored_at = "2026-12-08T10:30:00.123456Z"
    assert [tuple(row) for row in rows] == [
        (1, None, 1000, "integer", stored_at),
        (None, product_id, 1000, "integer", stored_at),
    ]


def test_mapping_confidence_roundtrips_exactly(session: Session) -> None:
    mappings = SqlExternalIdMappingRepository(session)
    mappings.add(_mapping(match_confidence=Decimal("0.125")))
    session.expunge_all()
    found = mappings.find("tcgdex", "set:INTERNATIONAL:me06")
    assert found is not None
    assert found.match_confidence == Decimal("0.125")


def test_mapping_add_rejects_caller_chosen_id(session: Session) -> None:
    with pytest.raises(ValueError, match="id"):
        SqlExternalIdMappingRepository(session).add(_mapping(id=7))


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"match_confidence": 1.0}, "Decimal"),
        ({"match_confidence": Decimal("1.001")}, "match_confidence"),
        ({"match_confidence": Decimal("-0.001")}, "match_confidence"),
        ({"match_confidence": Decimal("0.9999")}, "match_confidence"),
        ({"match_confidence": Decimal("NaN")}, "match_confidence"),
        ({"source": "TCGdex"}, "source"),
        ({"external_id": " "}, "external_id"),
        ({"created_at": datetime(2026, 12, 8)}, "timezone"),
        ({"updated_at": datetime(2026, 12, 8)}, "timezone"),
    ],
)
def test_mapping_entity_rejects_invalid_values(changes: dict[str, Any], message: str) -> None:
    with pytest.raises((TypeError, ValueError), match=message):
        _mapping(**changes)


MAPPING_COLUMNS: dict[str, Any] = {
    "source": "tcgdex",
    "external_id": "x",
    "entity_type": "SET",
    "set_id": 1,
    "match_method": "MANUAL",
    "match_confidence": 1000,
    "created_at": STAMP,
    "updated_at": STAMP,
}


@pytest.mark.parametrize(
    ("changes", "constraint"),
    [
        ({"entity_type": "GAME"}, "ck_external_id_mapping_entity"),
        ({"set_id": None}, "ck_external_id_mapping_entity_reference"),
        ({"product_id": "PRODUCT"}, "ck_external_id_mapping_entity_reference"),
        ({"entity_type": "PRODUCT"}, "ck_external_id_mapping_entity_reference"),
        ({"match_method": "FUZZY"}, "ck_external_id_mapping_match_method"),
        ({"match_confidence": 1001}, "ck_external_id_mapping_match_confidence"),
        ({"match_confidence": -1}, "ck_external_id_mapping_match_confidence"),
        ({"match_confidence": 0.5}, "ck_external_id_mapping_match_confidence"),
        ({"set_id": 9999}, "FOREIGN KEY"),
        ({"entity_type": "PRODUCT", "set_id": None, "product_id": 9999}, "FOREIGN KEY"),
    ],
)
def test_database_rejects_invalid_mapping(
    session: Session, changes: dict[str, Any], constraint: str
) -> None:
    if changes.get("product_id") == "PRODUCT":  # a SET mapping with both references
        changes = {"product_id": _add_product(session)}
    with pytest.raises(IntegrityError, match=constraint):
        _insert(session, "external_id_mapping", MAPPING_COLUMNS | changes)


def test_external_ids_not_domain_identity(engine: Engine) -> None:
    inspector = inspect(engine)
    tables = set(inspector.get_table_names())
    catalog = tables - QUEUE_TABLES - OBSERVATION_TABLES - {"alembic_version"}
    assert {"game", "card_set", "product"} <= catalog
    for table in sorted(catalog):
        keys = set(inspector.get_pk_constraint(table)["constrained_columns"])
        for foreign_key in inspector.get_foreign_keys(table):
            assert foreign_key["referred_table"] not in QUEUE_TABLES, table
            keys.update(foreign_key["constrained_columns"])
            keys.update(foreign_key["referred_columns"])
        for unique in inspector.get_unique_constraints(table):
            keys.update(unique["column_names"])
        for index in inspector.get_indexes(table):
            keys.update(name for name in index["column_names"] if name is not None)
        columns = {column["name"] for column in inspector.get_columns(table)}
        assert not any("external" in name for name in columns), table
        assert not {"source", "first_seen_source"} & keys, table
    # The two tables that hold external IDs keep a surrogate key and point only at it.
    for table in sorted(QUEUE_TABLES):
        assert inspector.get_pk_constraint(table)["constrained_columns"] == ["id"], table
        for foreign_key in inspector.get_foreign_keys(table):
            assert foreign_key["referred_table"] in {"card_set", "product"}, table
            assert foreign_key["referred_columns"] == ["id"], table
    # Observations may name a candidate (ADR-0003), by its surrogate ID only.
    for table in sorted(OBSERVATION_TABLES):
        assert not any("external" in c["name"] for c in inspector.get_columns(table)), table
        for foreign_key in inspector.get_foreign_keys(table):
            if foreign_key["referred_table"] in QUEUE_TABLES:
                assert foreign_key["referred_table"] == "candidate_product", table
                assert foreign_key["referred_columns"] == ["id"], table


# -- candidate queue ---------------------------------------------------------------------


def test_candidate_queue_schema(engine: Engine) -> None:
    columns = {c["name"]: c for c in inspect(engine).get_columns("candidate_product")}
    assert set(columns) == {
        "id",
        "source",
        "external_id",
        "record",
        "normalized_key",
        "reason",
        "status",
        "linked_product_id",
        "first_seen_at",
        "last_seen_at",
    }
    nullable = {name for name, column in columns.items() if column["nullable"]}
    assert nullable == {"normalized_key", "linked_product_id"}
    assert [reason.value for reason in CandidateReason] == [
        "INCOMPLETE_KEY",
        "AMBIGUOUS",
        "UNSUPPORTED_VALUE",
        "SET_NOT_FOUND",
        "KEY_CONFLICT",
        "PREVIOUSLY_REJECTED",
        "NO_MATCH",
    ]
    assert [status.value for status in CandidateStatus] == ["OPEN", "LINKED", "REJECTED"]
    assert [method.value for method in MatchMethod] == [
        "CREATED_FROM_SOURCE",
        "EXACT_NATURAL_KEY",
        "MANUAL",
    ]


def test_database_accepts_every_enum_value(session: Session) -> None:
    for number, reason in enumerate(CandidateReason):
        _insert(
            session,
            "candidate_product",
            CANDIDATE_COLUMNS | {"external_id": str(number), "reason": reason.value},
        )
    for number, method in enumerate(MatchMethod):
        _insert(
            session,
            "external_id_mapping",
            MAPPING_COLUMNS | {"external_id": str(number), "match_method": method.value},
        )


def test_candidate_not_duplicated(session: Session) -> None:
    candidates = SqlCandidateProductRepository(session)
    product_id = _add_product(session)
    rejected = candidates.add(_candidate(status=CandidateStatus.REJECTED))
    candidates.add(_candidate(status=CandidateStatus.REJECTED))  # history may repeat
    candidates.add(_candidate(status=CandidateStatus.LINKED, linked_product_id=product_id))
    candidates.add(_candidate())
    candidates.add(_candidate(source="curated-sealed"))
    candidates.add(_candidate(external_id="card:sv03.5-002:es:reverse"))
    assert rejected.id is not None
    with pytest.raises(IntegrityError, match="UNIQUE"):
        candidates.add(_candidate(reason=CandidateReason.AMBIGUOUS))


def test_candidate_cannot_be_reopened_next_to_an_open_one(session: Session) -> None:
    candidates = SqlCandidateProductRepository(session)
    rejected = candidates.add(_candidate(status=CandidateStatus.REJECTED))
    candidates.add(_candidate())
    with pytest.raises(IntegrityError, match="UNIQUE"):
        candidates.update(replace(rejected, status=CandidateStatus.OPEN))


def test_candidate_roundtrips(engine: Engine) -> None:
    with Session(engine) as session, session.begin():
        candidates = SqlCandidateProductRepository(session)
        added = candidates.add(_candidate())
        incomplete = candidates.add(
            _candidate(
                external_id="card:x",
                record={"name": "Pokémon \ud800", "number": None, "tags": ("a",)},
                normalized_key=None,
                reason=CandidateReason.INCOMPLETE_KEY,
            )
        )
    assert incomplete.record["tags"] == ["a"]  # stored form: what a read returns
    with Session(engine) as session:
        reader: CandidateProductRepository = SqlCandidateProductRepository(session)
        assert added.id is not None and incomplete.id is not None
        assert reader.get(added.id) == added
        assert reader.get(incomplete.id) == incomplete
        assert reader.get(9999) is None
        assert reader.find_open("tcgdex", added.external_id) == added
        assert reader.find_latest("tcgdex", added.external_id) == added
        assert reader.find_open("tcgdex", "card:none") is None
        assert reader.find_latest("tcgdex", "card:none") is None


def test_latest_candidate_is_the_last_one_created(session: Session) -> None:
    candidates = SqlCandidateProductRepository(session)
    first = candidates.add(_candidate(status=CandidateStatus.REJECTED, last_seen_at=LATER))
    assert candidates.find_open(first.source, first.external_id) is None
    second = candidates.add(_candidate(normalized_key="other"))
    assert candidates.find_latest(first.source, first.external_id) == second


def test_candidate_update_changes_state_in_place(engine: Engine) -> None:
    with Session(engine) as session, session.begin():
        added = SqlCandidateProductRepository(session).add(_candidate())
    with Session(engine) as session, session.begin():
        product_id = _add_product(session)
        linked = replace(
            added,
            record={"name": "Bulbasaur"},
            normalized_key=None,
            reason=CandidateReason.AMBIGUOUS,
            status=CandidateStatus.LINKED,
            linked_product_id=product_id,
            last_seen_at=LATER,
        )
        SqlCandidateProductRepository(session).update(linked)
    with Session(engine) as session:
        assert added.id is not None
        assert SqlCandidateProductRepository(session).get(added.id) == linked
        count = session.execute(text("SELECT COUNT(*) FROM candidate_product")).scalar()
    assert count == 1


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"id": None}, "unknown candidate"),
        ({"id": 9999}, "unknown candidate"),
        ({"source": "curated-sealed"}, "identity"),
        ({"external_id": "card:other"}, "identity"),
        ({"first_seen_at": LATER}, "identity"),
    ],
)
def test_candidate_update_rejects_a_different_record(
    session: Session, changes: dict[str, Any], message: str
) -> None:
    candidates = SqlCandidateProductRepository(session)
    added = candidates.add(_candidate())
    with pytest.raises(ValueError, match=message):
        candidates.update(replace(added, **changes))


def test_candidate_add_rejects_caller_chosen_id(session: Session) -> None:
    with pytest.raises(ValueError, match="id"):
        SqlCandidateProductRepository(session).add(_candidate(id=7))


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"status": CandidateStatus.LINKED}, "linked_product_id"),
        ({"linked_product_id": 1}, "linked_product_id"),
        ({"record": ["not", "an", "object"]}, "record"),
        ({"record": {"price": Decimal("1.00")}}, "serializable"),
        ({"record": {"price": float("nan")}}, "JSON"),
        ({"source": ""}, "source"),
        ({"external_id": ""}, "external_id"),
        ({"normalized_key": " "}, "normalized_key"),
        ({"first_seen_at": datetime(2026, 12, 8)}, "timezone"),
        ({"last_seen_at": datetime(2026, 12, 8)}, "timezone"),
    ],
)
def test_candidate_entity_rejects_invalid_values(changes: dict[str, Any], message: str) -> None:
    with pytest.raises((TypeError, ValueError), match=message):
        _candidate(**changes)


CANDIDATE_COLUMNS: dict[str, Any] = {
    "source": "tcgdex",
    "external_id": "x",
    "record": "{}",
    "reason": "NO_MATCH",
    "status": "OPEN",
    "first_seen_at": STAMP,
    "last_seen_at": STAMP,
}


@pytest.mark.parametrize(
    ("changes", "constraint"),
    [
        ({"reason": "OTHER"}, "ck_candidate_product_reason"),
        ({"status": "CLOSED"}, "ck_candidate_product_status"),
        ({"record": "not json"}, "ck_candidate_product_record"),
        ({"record": "[1]"}, "ck_candidate_product_record"),
        ({"status": "LINKED"}, "ck_candidate_product_linked"),
        ({"linked_product_id": "PRODUCT"}, "ck_candidate_product_linked"),
        ({"status": "LINKED", "linked_product_id": 9999}, "FOREIGN KEY"),
    ],
)
def test_database_rejects_invalid_candidate(
    session: Session, changes: dict[str, Any], constraint: str
) -> None:
    if changes.get("linked_product_id") == "PRODUCT":  # an OPEN row pointing at a product
        changes = {"linked_product_id": _add_product(session)}
    with pytest.raises(IntegrityError, match=constraint):
        _insert(session, "candidate_product", CANDIDATE_COLUMNS | changes)


def test_mapped_and_linked_products_cannot_be_deleted(session: Session) -> None:
    for table, row in (
        ("external_id_mapping", MAPPING_COLUMNS | {"entity_type": "PRODUCT", "set_id": None}),
        ("candidate_product", CANDIDATE_COLUMNS | {"status": "LINKED"}),
    ):
        product_id = _add_product(session)
        column = "product_id" if table == "external_id_mapping" else "linked_product_id"
        _insert(session, table, row | {column: product_id})
        with pytest.raises(IntegrityError, match="FOREIGN KEY"):
            session.execute(text("DELETE FROM product WHERE id = :id"), {"id": product_id})
        session.rollback()


# -- migration ---------------------------------------------------------------------------


def _schema_of(engine: Engine, *tables: str) -> list[tuple[str, str, int]]:
    """SQL and root page of tables and their indexes: a rebuild changes the root page."""
    listed = ", ".join(f"'{table}'" for table in tables)
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT name, sql, rootpage FROM sqlite_master"
                f" WHERE tbl_name IN ({listed}) ORDER BY name"
            )
        ).all()
    return [(str(name), str(sql), int(page)) for name, sql, page in rows]


def test_migration_0003_leaves_catalog_tables_and_data_untouched(tmp_path: Path) -> None:
    engine = db_engine.create_db_engine(tmp_path / "old.sqlite3")
    migrate.upgrade(engine, "0002")
    with Session(engine) as session, session.begin():
        product_id = _add_product(session)
    before = _schema_of(engine, "game", "card_set", "product")
    migrate.upgrade(engine, "0003")  # 0005 adds `updated_at` to card_set and product
    assert _schema_of(engine, "game", "card_set", "product") == before
    with Session(engine) as session, session.begin():
        SqlExternalIdMappingRepository(session).add(_mapping())
        SqlCandidateProductRepository(session).add(
            _candidate(status=CandidateStatus.LINKED, linked_product_id=product_id)
        )
    migrate.downgrade(engine, "0002")
    assert _schema_of(engine, "game", "card_set", "product") == before
    assert not QUEUE_TABLES & set(inspect(engine).get_table_names())
    with engine.connect() as conn:
        assert conn.execute(text("SELECT id FROM product")).scalar() == product_id
    engine.dispose()
