"""Alembic migrations and the verified online copy (contract AC-05, AC-06), taken before
every migration and, by `backup.py`, every day.

The migration scripts ship inside the package, so `cmt db upgrade` works the
same from a checkout and from the Docker image.
"""

from __future__ import annotations

import contextlib
import sqlite3
from collections.abc import Callable
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import Engine

MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"


class BackupReason(StrEnum):
    """The `reason` of `backup.failed` (ADR-0010 section 5). Only `io` is worth a retry."""

    IO = "io"
    INTEGRITY_CHECK = "integrity_check"
    HISTORY_SHRANK = "history_shrank"


class BackupError(Exception):
    """A backup could not be written or verified: `STORAGE_ERROR`."""

    def __init__(self, message: str, reason: BackupReason = BackupReason.IO) -> None:
        super().__init__(message)
        self.reason = reason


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
    conn = sqlite3.connect(read_only_uri(path), uri=True)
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


def is_damage(error: Exception) -> bool:
    """The file itself is bad ("malformed", "not a database"), not the access to it."""
    if isinstance(error, BackupError):
        return error.reason is BackupReason.INTEGRITY_CHECK
    return isinstance(error, sqlite3.DatabaseError) and not isinstance(
        error, sqlite3.OperationalError
    )


def read_only_uri(path: Path) -> str:
    """SQLite takes a Windows share (`//nas/x`) only with an empty authority: `file:////nas/x`."""
    uri = path.resolve().as_uri()
    if not uri.startswith("file:///"):
        uri = "file:////" + uri.removeprefix("file://")
    return uri + "?mode=ro"


def open_copy(path: Path) -> sqlite3.Connection:
    """A finished copy, read-only. `immutable`: a WAL-mode copy is read without creating
    `-wal` or `-shm` files beside it, so it also works on a read-only folder."""
    return sqlite3.connect(read_only_uri(path) + "&immutable=1", uri=True)


def _integrity(path: Path) -> str:
    with contextlib.closing(open_copy(path)) as conn:
        try:
            row = conn.execute("PRAGMA integrity_check").fetchone()
        except sqlite3.DatabaseError as exc:
            if not is_damage(exc):
                raise
            return str(exc)
    return str(row[0]) if row else "no result"


def check_integrity(path: Path) -> None:
    result = _integrity(path)
    if result != "ok":
        raise BackupError(f"integrity_check returned {result!r}", BackupReason.INTEGRITY_CHECK)


def backup_database(
    source: Path,
    backups_dir: Path,
    now: datetime | None = None,
    *,
    prefix: str = "pre-migration",
    check: Callable[[Path], None] | None = None,
) -> Path:
    """Copy `source` with the SQLite online backup API and verify the copy.

    The copy is written as `*.tmp` and renamed only after `PRAGMA integrity_check`
    returns `ok` and `check` accepts it, so a backup file that exists is always a
    verified one. An existing file is never replaced.
    """
    stamp = (now or datetime.now(UTC)).astimezone(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    target = backups_dir / f"{prefix}-{stamp}.sqlite3"
    partial = target.with_name(target.name + ".tmp")
    try:
        backups_dir.mkdir(parents=True, exist_ok=True)
        if target.exists():
            raise BackupError(f"{target.name} already exists")
        src = sqlite3.connect(read_only_uri(source), uri=True)
        try:
            dst = sqlite3.connect(partial)
            try:
                src.backup(dst)
            finally:
                dst.close()
        finally:
            src.close()
        check_integrity(partial)
        if check is not None:
            check(partial)
        partial.replace(target)
    except (OSError, sqlite3.Error) as exc:
        reason = BackupReason.INTEGRITY_CHECK if is_damage(exc) else BackupReason.IO
        raise BackupError(f"{type(exc).__name__}: {exc}", reason) from exc
    finally:
        with contextlib.suppress(OSError):  # an orphan is removed by the next daily backup
            partial.unlink(missing_ok=True)
    return target
