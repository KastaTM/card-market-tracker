"""Alembic migrations and the backup taken before every one (contract AC-05, AC-06).

The migration scripts ship inside the package, so `cmt db upgrade` works the
same from a checkout and from the Docker image.
"""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import Engine

MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"


class BackupError(Exception):
    """The pre-migration backup could not be written or verified."""


def _config(engine: Engine | None = None) -> Config:
    config = Config()
    config.set_main_option("script_location", str(MIGRATIONS_DIR))
    if engine is not None:
        config.attributes["engine"] = engine
    return config


def head_revision() -> str | None:
    return ScriptDirectory.from_config(_config()).get_current_head()


def current_revision(engine: Engine) -> str | None:
    with engine.connect() as conn:
        return MigrationContext.configure(conn).get_current_revision()


def read_revision(path: Path) -> str | None:
    """Revision of the database at `path`, opened read-only: never changes the file."""
    if not path.exists():
        return None
    conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    try:
        exists = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'alembic_version'"
        ).fetchone()
        row = conn.execute("SELECT version_num FROM alembic_version").fetchone() if exists else None
    finally:
        conn.close()
    return str(row[0]) if row else None


def upgrade(engine: Engine, revision: str = "head") -> None:
    command.upgrade(_config(engine), revision)


def downgrade(engine: Engine, revision: str) -> None:
    command.downgrade(_config(engine), revision)


def _integrity(path: Path) -> str:
    conn = sqlite3.connect(path)
    try:
        row = conn.execute("PRAGMA integrity_check").fetchone()
    finally:
        conn.close()
    return str(row[0]) if row else "no result"


def backup_database(source: Path, backups_dir: Path, now: datetime | None = None) -> Path:
    """Copy `source` with the SQLite online backup API and verify the copy.

    The copy is written as `*.tmp` and renamed only after `PRAGMA integrity_check`
    returns `ok`, so a backup file that exists is always a verified one.
    """
    stamp = (now or datetime.now(UTC)).strftime("%Y%m%dT%H%M%S%fZ")
    target = backups_dir / f"pre-migration-{stamp}.sqlite3"
    partial = target.with_name(target.name + ".tmp")
    try:
        backups_dir.mkdir(parents=True, exist_ok=True)
        src = sqlite3.connect(f"{source.resolve().as_uri()}?mode=ro", uri=True)
        try:
            dst = sqlite3.connect(partial)
            try:
                src.backup(dst)
            finally:
                dst.close()
        finally:
            src.close()
        result = _integrity(partial)
        if result != "ok":
            raise BackupError(f"integrity_check on the backup returned {result!r}")
        partial.replace(target)
    except (OSError, sqlite3.Error) as exc:
        partial.unlink(missing_ok=True)
        raise BackupError(f"{type(exc).__name__}: {exc}") from exc
    except BackupError:
        partial.unlink(missing_ok=True)
        raise
    return target
