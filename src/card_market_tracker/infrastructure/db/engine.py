"""SQLAlchemy engine for the single SQLite database (ADR-0002, contract AC-04).

Every new DBAPI connection gets the ADR-0002 PRAGMAs, so no code path can open
the database without WAL, `synchronous=FULL` and foreign keys.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

from sqlalchemy import Connection, Engine, create_engine, event

DB_FILENAME = "cmt.sqlite3"
BUSY_TIMEOUT_MS = 5000
PRAGMAS = (
    "PRAGMA journal_mode=WAL",
    "PRAGMA synchronous=FULL",
    "PRAGMA foreign_keys=ON",
    f"PRAGMA busy_timeout={BUSY_TIMEOUT_MS}",
)


def database_path(data_dir: Path) -> Path:
    return data_dir / DB_FILENAME


def _apply_pragmas(dbapi_connection: sqlite3.Connection, _record: Any) -> None:
    # The driver must not manage transactions itself: SQLAlchemy emits BEGIN
    # (see `_begin`), so DDL is transactional and a failed migration rolls back.
    dbapi_connection.isolation_level = None
    cursor = dbapi_connection.cursor()
    try:
        for pragma in PRAGMAS:
            cursor.execute(pragma)
    finally:
        cursor.close()


IMMEDIATE = {"cmt_begin": "BEGIN IMMEDIATE"}


def _begin(connection: Connection) -> None:
    # A writer that reads first should take the write lock up front (`IMMEDIATE`):
    # upgrading a deferred read transaction in WAL can fail with SQLITE_BUSY at once,
    # without waiting for `busy_timeout`. Callers opt in with `execution_options(**IMMEDIATE)`.
    begin = connection.get_execution_options().get("cmt_begin", "BEGIN")
    if begin not in ("BEGIN", "BEGIN IMMEDIATE"):
        raise ValueError(f"unsupported begin statement: {begin!r}")
    connection.exec_driver_sql(begin)


def create_db_engine(path: Path) -> Engine:
    engine = create_engine(f"sqlite:///{path.as_posix()}")
    event.listen(engine, "connect", _apply_pragmas)
    event.listen(engine, "begin", _begin)
    return engine
