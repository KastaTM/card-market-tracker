"""P03 AC-04: the observation tables on raw SQL (ADR-0008 §1), migration 0007 and TD-008."""

from __future__ import annotations

from collections.abc import Iterator
from enum import StrEnum
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Connection, Engine, inspect, text
from sqlalchemy.exc import IntegrityError

from card_market_tracker.infrastructure.db import engine as db_engine
from card_market_tracker.infrastructure.db import migrate
from card_market_tracker.observations.prices import PriceType
from card_market_tracker.observations.store import AnomalyReason

STAMP = "2026-11-10T04:00:00.000000Z"
PRODUCT, OTHER_PRODUCT, CANDIDATE, OTHER_CANDIDATE, SERIES = 101, 102, 201, 202, 301
UNKNOWN = 9999

NEW_TABLES = {"price_type", "anomaly_reason", "market_series", "market_snapshot"}
TD_008_INDEXES = {
    ("product", "set_id"),
    ("product", "variant"),
    ("product", "product_type"),
    ("external_id_mapping", "set_id"),
    ("external_id_mapping", "product_id"),
    ("candidate_product", "linked_product_id"),
}

SERIES_ROW: dict[str, Any] = {
    "source": "tcgdex-market",
    "price_type": "MARKETPLACE_AVG_SOLD",
    "window_days": 7,
    "currency": "EUR",
    "vat": "UNKNOWN",
    "language_agnostic": 1,
    "product_id": PRODUCT,
    "candidate_id": None,
    "created_at": STAMP,
}
SNAPSHOT_ROW: dict[str, Any] = {
    "series_id": SERIES,
    "day": "2026-11-10",
    "amount_minor": 1234,
    "observed_at": "2026-11-10T12:30:00.000000Z",
    "fetched_at": "2026-11-11T07:05:00.000000Z",  # the morning after: another day
    "anomaly_reason": None,
    "check_reference_minor": None,
    "lasting_move": 0,
}


def _insert(conn: Connection, table: str, row: dict[str, Any]) -> None:
    columns = ", ".join(row)
    parameters = ", ".join(f":{name}" for name in row)
    conn.execute(text(f"INSERT INTO {table} ({columns}) VALUES ({parameters})"), row)


def _count(conn: Connection, table: str) -> int:
    return int(conn.execute(text(f"SELECT COUNT(*) FROM {table}")).scalar_one())


def _add_catalog(conn: Connection) -> None:
    """A set, its card in two languages, a mapping and two candidates, one of them linked."""
    game_id = conn.execute(text("SELECT id FROM game")).scalar_one()
    seen = {"first_seen_at": STAMP, "first_seen_source": "test", "updated_at": STAMP}
    _insert(
        conn,
        "card_set",
        {"id": 50, "game_id": game_id, "print_line": "INTERNATIONAL", "code": "sv03.5"}
        | {"name": "151"}
        | seen,
    )
    card = {"kind": "SINGLE", "set_id": 50, "name": "Bulbasaur", "number": "1"}
    card |= {"printed_number": "001/165", "variant": "NORMAL"}
    for product_id, language in ((PRODUCT, "en"), (OTHER_PRODUCT, "es")):
        _insert(conn, "product", {"id": product_id, "language": language} | card | seen)
    _insert(
        conn,
        "external_id_mapping",
        {"source": "tcgdex", "external_id": "card:sv03.5-001:en:normal", "entity_type": "PRODUCT"}
        | {"product_id": PRODUCT, "match_method": "MANUAL", "match_confidence": 1000}
        | {"created_at": STAMP, "updated_at": STAMP},
    )
    for candidate_id, status, linked in (
        (CANDIDATE, "OPEN", None),
        (OTHER_CANDIDATE, "LINKED", OTHER_PRODUCT),
    ):
        _insert(
            conn,
            "candidate_product",
            {"id": candidate_id, "source": "tcgdex-market", "external_id": f"card:{candidate_id}"}
            | {"record": "{}", "reason": "NO_MATCH", "status": status}
            | {"linked_product_id": linked, "first_seen_at": STAMP, "last_seen_at": STAMP},
        )


@pytest.fixture
def engine(tmp_path: Path) -> Iterator[Engine]:
    engine = db_engine.create_db_engine(tmp_path / "cmt.sqlite3")
    migrate.upgrade(engine)
    with engine.begin() as conn:
        _add_catalog(conn)
    yield engine
    engine.dispose()


@pytest.fixture
def conn(engine: Engine) -> Iterator[Connection]:
    """One open transaction: SQLite undoes a refused statement, not the ones before it."""
    with engine.connect() as conn:
        yield conn


@pytest.fixture
def with_series(conn: Connection) -> Connection:
    _insert(conn, "market_series", SERIES_ROW | {"id": SERIES})
    return conn


# -- keys --------------------------------------------------------------------------------


def test_snapshot_key_is_unique(with_series: Connection) -> None:
    conn = with_series
    _insert(conn, "market_series", SERIES_ROW | {"id": 302, "window_days": 30})
    _insert(conn, "market_snapshot", SNAPSHOT_ROW)
    same_day = {"amount_minor": 999, "observed_at": "2026-11-10T18:00:00.000000Z"}
    with pytest.raises(IntegrityError, match=r"UNIQUE.*market_snapshot\.series_id.*\.day"):
        _insert(conn, "market_snapshot", SNAPSHOT_ROW | same_day)
    next_day = {"day": "2026-11-11", "observed_at": "2026-11-11T12:30:00.000000Z"}
    _insert(conn, "market_snapshot", SNAPSHOT_ROW | next_day)
    _insert(conn, "market_snapshot", SNAPSHOT_ROW | {"series_id": 302})
    assert _count(conn, "market_snapshot") == 3


@pytest.mark.parametrize("window_days", [0, 7], ids=["no-window", "7-days"])
@pytest.mark.parametrize(
    ("column", "owner", "other_owner"),
    [("product_id", PRODUCT, OTHER_PRODUCT), ("candidate_id", CANDIDATE, OTHER_CANDIDATE)],
)
def test_series_key_is_unique_per_owner(
    conn: Connection, column: str, owner: int, other_owner: int, window_days: int
) -> None:
    row = SERIES_ROW | {"product_id": None, "window_days": window_days} | {column: owner}
    _insert(conn, "market_series", row)
    key = rf"UNIQUE.*\.{column}, .*\.source, .*\.price_type, .*\.window_days"
    with pytest.raises(IntegrityError, match=key):
        _insert(conn, "market_series", row)
    # Currency, VAT and language scope belong to the series, not to its key.
    other_attributes = {"currency": "USD", "vat": "INCLUDED", "language_agnostic": 0}
    with pytest.raises(IntegrityError, match=key):
        _insert(conn, "market_series", row | other_attributes)
    for change in (
        {column: other_owner},
        {"source": "other-market"},
        {"price_type": "MARKETPLACE_TREND"},
        {"window_days": 1},
    ):
        _insert(conn, "market_series", row | change)
    assert _count(conn, "market_series") == 5


def test_a_product_and_a_candidate_may_hold_the_same_key(conn: Connection) -> None:
    _insert(conn, "market_series", SERIES_ROW)
    _insert(conn, "market_series", SERIES_ROW | {"product_id": None, "candidate_id": CANDIDATE})
    assert _count(conn, "market_series") == 2


# -- rejected and accepted rows -----------------------------------------------------------

ABOVE, BELOW = "ABOVE_REFERENCE", "BELOW_REFERENCE"


@pytest.mark.parametrize(
    ("table", "changes", "error"),
    [
        ("market_snapshot", {"amount_minor": 12.5}, "ck_market_snapshot_amount_minor"),
        ("market_snapshot", {"amount_minor": 0}, "ck_market_snapshot_amount_minor"),
        ("market_snapshot", {"amount_minor": -1}, "ck_market_snapshot_amount_minor"),
        ("market_snapshot", {"amount_minor": "n/a"}, "ck_market_snapshot_amount_minor"),
        ("market_snapshot", {"amount_minor": None}, "NOT NULL"),
        # The day after, which is also the day of `fetched_at`.
        ("market_snapshot", {"day": "2026-11-11"}, "ck_market_snapshot_day"),
        ("market_snapshot", {"day": "2026-11-10T12:30"}, "ck_market_snapshot_day"),
        ("market_snapshot", {"observed_at": None}, "NOT NULL"),
        ("market_snapshot", {"fetched_at": None}, "NOT NULL"),
        # Flagged, or a lasting move, without the reference it was compared against.
        ("market_snapshot", {"anomaly_reason": ABOVE}, "ck_market_snapshot_verdict"),
        ("market_snapshot", {"lasting_move": 1}, "ck_market_snapshot_verdict"),
        # Flagged and accepted at once, with and without a reference.
        (
            "market_snapshot",
            {"anomaly_reason": BELOW, "lasting_move": 1, "check_reference_minor": 8010},
            "ck_market_snapshot_verdict",
        ),
        (
            "market_snapshot",
            {"anomaly_reason": BELOW, "lasting_move": 1},
            "ck_market_snapshot_verdict",
        ),
        (
            "market_snapshot",
            {"lasting_move": 2, "check_reference_minor": 8010},
            "ck_market_snapshot_lasting_move",
        ),
        ("market_snapshot", {"lasting_move": None}, "NOT NULL"),
        (
            "market_snapshot",
            {"check_reference_minor": 0},
            "ck_market_snapshot_check_reference_minor",
        ),
        (
            "market_snapshot",
            {"check_reference_minor": -1},
            "ck_market_snapshot_check_reference_minor",
        ),
        (
            "market_snapshot",
            {"check_reference_minor": 80.5},
            "ck_market_snapshot_check_reference_minor",
        ),
        (
            "market_snapshot",
            {"anomaly_reason": "ODD", "check_reference_minor": 8010},
            "FOREIGN KEY",
        ),
        ("market_snapshot", {"series_id": UNKNOWN}, "FOREIGN KEY"),
        ("market_series", {"currency": None}, "NOT NULL"),
        ("market_series", {"currency": "eur"}, "ck_market_series_currency"),
        ("market_series", {"currency": "EU"}, "ck_market_series_currency"),
        ("market_series", {"currency": "EURO"}, "ck_market_series_currency"),
        ("market_series", {"vat": "NET"}, "ck_market_series_vat"),
        ("market_series", {"vat": None}, "NOT NULL"),
        ("market_series", {"candidate_id": CANDIDATE}, "ck_market_series_owner"),
        ("market_series", {"product_id": None}, "ck_market_series_owner"),
        ("market_series", {"price_type": "GUESS"}, "FOREIGN KEY"),
        ("market_series", {"product_id": UNKNOWN}, "FOREIGN KEY"),
        ("market_series", {"product_id": None, "candidate_id": UNKNOWN}, "FOREIGN KEY"),
        ("market_series", {"window_days": -1}, "ck_market_series_window_days"),
        ("market_series", {"window_days": 366}, "ck_market_series_window_days"),
        ("market_series", {"window_days": 7.5}, "ck_market_series_window_days"),
        ("market_series", {"window_days": None}, "NOT NULL"),
        ("market_series", {"language_agnostic": 2}, "ck_market_series_language_agnostic"),
        ("market_series", {"language_agnostic": None}, "NOT NULL"),
        ("market_series", {"source": None}, "NOT NULL"),
        ("market_series", {"created_at": None}, "NOT NULL"),
    ],
)
def test_snapshot_rejects_invalid_rows(
    conn: Connection, table: str, changes: dict[str, Any], error: str
) -> None:
    valid = SERIES_ROW
    if table == "market_snapshot":
        _insert(conn, "market_series", SERIES_ROW | {"id": SERIES})
        valid = SNAPSHOT_ROW
    with pytest.raises(IntegrityError, match=rf"{error}\b"):
        _insert(conn, table, valid | changes)
    _insert(conn, table, valid)  # the same row without the broken value
    assert _count(conn, table) == 1


@pytest.mark.parametrize(
    "verdict",
    [
        {},  # not checked: no history
        {"check_reference_minor": 8010},  # checked, normal
        {"check_reference_minor": 8010, "anomaly_reason": ABOVE},
        {"check_reference_minor": 8010, "anomaly_reason": BELOW},
        {"check_reference_minor": 8010, "lasting_move": 1},
        {"check_reference_minor": 1, "amount_minor": 1},  # the smallest amounts
    ],
)
def test_allowed_verdicts_are_accepted(with_series: Connection, verdict: dict[str, Any]) -> None:
    row = SNAPSHOT_ROW | verdict
    _insert(with_series, "market_snapshot", row)
    stored = with_series.execute(text("SELECT * FROM market_snapshot")).mappings().one()
    assert dict(stored) == row


def test_lasting_move_defaults_to_zero(with_series: Connection) -> None:
    row = {name: value for name, value in SNAPSHOT_ROW.items() if name != "lasting_move"}
    _insert(with_series, "market_snapshot", row)
    stored = with_series.execute(text("SELECT lasting_move FROM market_snapshot")).scalar_one()
    assert stored == 0


@pytest.mark.parametrize(
    "changes",
    [
        {"window_days": 0},
        {"window_days": 365},
        {"language_agnostic": 0},
        {"currency": "USD"},
        {"vat": "INCLUDED"},
        {"vat": "EXCLUDED"},
        {"product_id": None, "candidate_id": CANDIDATE},
        *({"price_type": value.value} for value in PriceType),
    ],
)
def test_allowed_series_are_accepted(conn: Connection, changes: dict[str, Any]) -> None:
    row = SERIES_ROW | changes
    _insert(conn, "market_series", row)
    stored = conn.execute(text("SELECT * FROM market_series")).mappings().one()
    assert {name: stored[name] for name in row} == row


@pytest.mark.parametrize(
    ("table", "enum"), [("price_type", PriceType), ("anomaly_reason", AnomalyReason)]
)
def test_lookup_table_matches_domain_enum(
    conn: Connection, table: str, enum: type[StrEnum]
) -> None:
    codes = conn.execute(text(f"SELECT code FROM {table}")).scalars().all()
    assert sorted(codes) == sorted(value.value for value in enum)


# -- storage form and deletes -------------------------------------------------------------


def test_tables_have_the_specified_form(engine: Engine) -> None:
    inspector = inspect(engine)
    assert {u["name"] for u in inspector.get_unique_constraints("market_series")} == {
        "uq_market_series_product_id_source_price_type_window_days",
        "uq_market_series_candidate_id_source_price_type_window_days",
    }
    key = inspector.get_pk_constraint("market_snapshot")
    assert (key["name"], key["constrained_columns"]) == ("pk_market_snapshot", ["series_id", "day"])
    foreign_keys = {
        (table, *fk["constrained_columns"], fk["referred_table"], fk["options"].get("ondelete"))
        for table in ("market_series", "market_snapshot")
        for fk in inspector.get_foreign_keys(table)
    }
    assert foreign_keys == {
        ("market_series", "price_type", "price_type", "RESTRICT"),
        ("market_series", "product_id", "product", "RESTRICT"),
        ("market_series", "candidate_id", "candidate_product", "RESTRICT"),
        ("market_snapshot", "series_id", "market_series", "RESTRICT"),
        ("market_snapshot", "anomaly_reason", "anomaly_reason", "RESTRICT"),
    }
    with engine.connect() as conn:
        rows = conn.execute(text("SELECT name, sql FROM sqlite_master WHERE type = 'table'"))
        sql = {row.name: row.sql for row in rows}
    assert "AUTOINCREMENT" in sql["market_series"]
    assert "WITHOUT ROWID" in sql["market_snapshot"]


def test_rows_with_history_cannot_be_deleted(with_series: Connection) -> None:
    conn = with_series
    candidate_owned = {"id": 302, "product_id": None, "candidate_id": CANDIDATE}
    _insert(conn, "market_series", SERIES_ROW | candidate_owned)
    flagged = {"anomaly_reason": ABOVE, "check_reference_minor": 300}
    _insert(conn, "market_snapshot", SNAPSHOT_ROW | flagged)
    conn.execute(text("DELETE FROM external_id_mapping"))  # so only the series holds PRODUCT
    for table, column, value in (
        ("product", "id", PRODUCT),
        ("candidate_product", "id", CANDIDATE),
        ("market_series", "id", SERIES),
        ("price_type", "code", SERIES_ROW["price_type"]),
        ("anomaly_reason", "code", ABOVE),
    ):
        delete = text(f"DELETE FROM {table} WHERE {column} = :value")
        with pytest.raises(IntegrityError, match="FOREIGN KEY"):
            conn.execute(delete, {"value": value})
    # The refusals come from the history: without it the same deletes pass.
    conn.execute(text("DELETE FROM market_snapshot"))
    conn.execute(text("DELETE FROM market_series"))
    conn.execute(text("DELETE FROM candidate_product WHERE id = :id"), {"id": CANDIDATE})
    conn.execute(text("DELETE FROM product WHERE id = :id"), {"id": PRODUCT})


# -- migration ---------------------------------------------------------------------------

Schema = dict[tuple[str, str], tuple[str, str, int]]


def _schema(engine: Engine) -> Schema:
    """(type, name) -> table, SQL and root page: a rebuilt table has another root page."""
    with engine.connect() as conn:
        rows = conn.execute(text("SELECT type, name, tbl_name, sql, rootpage FROM sqlite_master"))
        return {(r.type, r.name): (r.tbl_name, str(r.sql), r.rootpage) for r in rows}


def _rows(engine: Engine, tables: set[str]) -> dict[str, list[tuple[Any, ...]]]:
    with engine.connect() as conn:
        return {
            table: [tuple(row) for row in conn.execute(text(f"SELECT * FROM {table} ORDER BY 1"))]
            for table in sorted(tables)
        }


def _tables(schema: Schema) -> set[str]:
    return {name for kind, name in schema if kind == "table" and not name.startswith("sqlite_")}


def test_migration_0007_only_adds_and_its_downgrade_only_drops_that(tmp_path: Path) -> None:
    engine = db_engine.create_db_engine(tmp_path / "old.sqlite3")
    migrate.upgrade(engine, "0006")
    with engine.begin() as conn:
        _add_catalog(conn)
    before = _schema(engine)
    old_tables = _tables(before) - {"alembic_version"}
    data = _rows(engine, old_tables)
    assert len(data["product"]) == len(data["candidate_product"]) == 2

    migrate.upgrade(engine, "0007")
    after = _schema(engine)
    assert {key: after.get(key) for key in before} == before  # nothing altered or rebuilt
    assert _rows(engine, old_tables) == data
    assert _tables(after) - _tables(before) == NEW_TABLES
    added = {
        name
        for kind, name in set(after) - set(before)
        if kind != "table" and not name.startswith("sqlite_autoindex_")
    }
    indexes = {
        index["name"]: (table, *index["column_names"])
        for table in old_tables
        for index in inspect(engine).get_indexes(table)
        if index["name"] in added
    }
    assert set(indexes.values()) == TD_008_INDEXES
    assert len(added) == len(TD_008_INDEXES)
    for name in added:  # full, plain indexes: a partial one cannot serve a foreign-key check
        sql = after["index", name][1].upper()
        assert " WHERE " not in sql and "UNIQUE" not in sql, name

    with engine.begin() as conn:
        _insert(conn, "market_series", SERIES_ROW | {"id": SERIES})
        _insert(conn, "market_snapshot", SNAPSHOT_ROW)
    migrate.downgrade(engine, "0006")
    assert _schema(engine) == before
    assert _rows(engine, old_tables) == data
    with engine.connect() as conn:
        assert conn.execute(text("PRAGMA foreign_key_check")).all() == []

    migrate.upgrade(engine, "0007")  # and forward again, with empty history tables
    assert _rows(engine, {"market_series", "market_snapshot"}) == {
        "market_series": [],
        "market_snapshot": [],
    }
    engine.dispose()
