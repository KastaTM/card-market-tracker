"""Verified, rotated backups of the database (P03 AC-08, ADR-0010 section 5).

`create_backup` copies the database with the online backup API, checks the copy
(`integrity_check`, and history tables that did not shrink), and only then gives it its
final name and rotates the old ones. A failure deletes nothing but its own temporary
file. Nothing here writes the database, so it all works while the service runs.
"""

from __future__ import annotations

import logging
import re
import sqlite3
import time
from collections.abc import Iterable, Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from card_market_tracker.infrastructure.db import migrate
from card_market_tracker.infrastructure.db.migrate import BackupError, BackupReason
from card_market_tracker.infrastructure.db.write_lock import StorageLockError, file_lock
from card_market_tracker.infrastructure.logging import ErrorCategory

log = logging.getLogger(__name__)

HISTORY_TABLES = ("market_series", "market_snapshot")  # append-only (ADR-0008)
LOCK_FILE = "cmt.backup.lock"
# Created by hand when a backup is restored (runbook): the next backup may hold fewer rows.
RESET_MARKER = "history-reset"
KEEP_DAILY, KEEP_WEEKLY, KEEP_MONTHLY, KEEP_PRE_MIGRATION = 7, 4, 6, 3

_COPY = re.compile(r"(cmt|pre-migration)-([0-9]{8}T[0-9]{12}Z)\.sqlite3")
_TEMPORARY = re.compile(_COPY.pattern + r"\.tmp(-journal|-wal|-shm)?")


@dataclass(frozen=True)
class CopyInfo:
    revision: str
    size_bytes: int
    row_counts: dict[str, int]


@dataclass(frozen=True)
class BackupResult:
    path: Path
    size_bytes: int
    row_counts: dict[str, int]
    duration_seconds: float
    removed: list[str]


@dataclass(frozen=True)
class BackupAttempt:
    result: BackupResult | None
    resumable: bool = False  # only I/O trouble is worth another try (ADR-0010 section 5)


@contextmanager
def backup_lock(folder: Path) -> Iterator[None]:
    """Held by every command and job that adds or deletes files in the backup folder."""
    folder.mkdir(parents=True, exist_ok=True)
    with file_lock(folder / LOCK_FILE, "another CMT backup is running"):
        yield


# Rotation --------------------------------------------------------------------------------


def _parse(name: str) -> tuple[str, datetime] | None:
    """(kind, stamp) of a final copy; None for any other name."""
    match = _COPY.fullmatch(name)
    if match is None:
        return None
    try:
        stamp = datetime.strptime(match[2], "%Y%m%dT%H%M%S%fZ").replace(tzinfo=UTC)
    except ValueError:
        return None
    return match[1], stamp


def copies_to_delete(names: Iterable[str], now: datetime) -> list[str]:
    """The copies no tier keeps: 7 daily, 4 weekly, 6 monthly and 3 pre-migration.

    Tiers count copies, not age, so time without backups deletes nothing. A UTC day counts
    through its newest copy; a finished week through its last day with a copy (Sunday, if
    there is one); a month through its first. Every copy of today is kept until the day is
    over, so a backup never deletes one made hours before. Unknown names are never returned,
    and a copy stamped after `now` (a clock that ran ahead) is kept and takes no slot.
    """
    stamps: dict[str, dict[datetime, str]] = {"cmt": {}, "pre-migration": {}}
    for name in names:
        parsed = _parse(name)
        if parsed is not None and parsed[1] <= now:
            stamps[parsed[0]][parsed[1]] = name
    today = now.astimezone(UTC).date()
    days: dict[date, str] = {}
    weeks: dict[date, str] = {}
    months: dict[tuple[int, int], str] = {}
    for stamp, name in sorted(stamps["cmt"].items()):
        days[stamp.date()] = name
    for day, name in sorted(days.items()):
        sunday = day + timedelta(days=6 - day.weekday())
        if sunday <= today:
            weeks[sunday] = name
        months.setdefault((day.year, day.month), name)
    migrations = stamps["pre-migration"]
    kept = {
        *(name for stamp, name in stamps["cmt"].items() if stamp.date() == today),
        *(days[key] for key in sorted(days)[-KEEP_DAILY:]),
        *(weeks[key] for key in sorted(weeks)[-KEEP_WEEKLY:]),
        *(months[key] for key in sorted(months)[-KEEP_MONTHLY:]),
        *(migrations[key] for key in sorted(migrations)[-KEEP_PRE_MIGRATION:]),
    }
    return sorted({name for kind in stamps.values() for name in kind.values()} - kept)


def _files(folder: Path) -> list[str]:
    return [p.name for p in folder.iterdir() if p.is_file() and not p.is_symlink()]


def _rotate(folder: Path, created: Path, now: datetime, unreadable: set[str]) -> list[str]:
    """Delete rotated copies and orphan temporary files, under the backup lock. Copies that
    could not be read are neither counted nor deleted."""
    names = [name for name in _files(folder) if name not in unreadable]
    orphans = [name for name in names if _TEMPORARY.fullmatch(name)]
    removed = []
    for name in sorted({*copies_to_delete(names, now), *orphans} - {created.name}):
        try:
            (folder / name).unlink()
        except OSError as exc:  # in use on Windows: the next backup tries again
            log.warning("backup.rotation_failed", extra={"file": name, "error": str(exc)})
        else:
            removed.append(name)
    if removed:
        log.info("backup.rotated", extra={"removed": removed})
    return removed


# Checks ----------------------------------------------------------------------------------


def _inspect(path: Path) -> CopyInfo:
    """Revision and history row counts; a file that is not a CMT database is a `BackupError`."""
    with closing(migrate.open_copy(path)) as conn:
        tables = {
            name for (name,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        }
        row = (
            conn.execute("SELECT version_num FROM alembic_version").fetchone()
            if "alembic_version" in tables
            else None
        )
        if row is None:
            raise BackupError(f"{path.name} is not a CMT database", BackupReason.INTEGRITY_CHECK)
        counts = {  # 0 before migration 0007, which creates both
            table: int(conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0])
            if table in tables
            else 0
            for table in HISTORY_TABLES
        }
    return CopyInfo(str(row[0]), path.stat().st_size, counts)


def verify_copy(path: Path) -> CopyInfo:
    """Check a finished copy without changing it or its folder."""
    if not path.is_file():
        raise BackupError(f"no file at {path}")
    wal = path.with_name(path.name + "-wal")
    if wal.exists() and wal.stat().st_size > 0:  # its last commits are not in the file itself
        raise BackupError(
            f"{path.name} has a -wal file: a live database, not a backup",
            BackupReason.INTEGRITY_CHECK,
        )
    migrate.check_integrity(path)
    return _inspect(path)


def _daily_copies(folder: Path) -> list[tuple[datetime, Path]]:
    found = []
    for name in _files(folder):
        parsed = _parse(name)
        if parsed is not None and parsed[0] == "cmt":
            found.append((parsed[1], folder / name))
    return sorted(found)


def completed_since(folder: Path, moment: datetime, now: datetime) -> bool:
    """A daily backup is stamped between `moment` and `now`. A later stamp comes from a clock
    that ran ahead: counting it would stop the backups until that date."""
    try:
        return any(
            moment <= stamp <= now and path.stat().st_size > 0
            for stamp, path in _daily_copies(folder)
        )
    except OSError:  # no folder yet, or not reachable: the attempt reports it
        return False


def _previous(
    copies: list[tuple[datetime, Path]], now: datetime
) -> tuple[CopyInfo | None, dict[Path, bool]]:
    """The newest copy that is still good, and the newer ones that are not (True: damaged,
    False: not readable now). Copies stamped after `now` come last."""
    bad: dict[Path, bool] = {}
    for _, path in sorted(copies, key=lambda copy: (copy[0] <= now, copy[0]), reverse=True):
        try:
            migrate.check_integrity(path)
            return _inspect(path), bad
        except (BackupError, sqlite3.Error, OSError) as exc:
            log.warning("backup.previous_unreadable", extra={"file": path.name, "error": str(exc)})
            bad[path] = migrate.is_damage(exc)
    return None, bad


def _set_aside(path: Path) -> None:
    """Rename a damaged copy, so that it never again counts as that day's good one."""
    try:
        path.rename(path.with_name(path.name + ".damaged"))
    except OSError as exc:
        log.warning("backup.rotation_failed", extra={"file": path.name, "error": str(exc)})


# Create ----------------------------------------------------------------------------------


def create_backup(database: Path, folder: Path, now: datetime) -> BackupResult:
    """One verified backup, then rotation. Raises `BackupError`, `StorageLockError` or `OSError`."""
    started = time.monotonic()
    if not database.is_file() or database.stat().st_size == 0:
        raise BackupError(f"no database at {database}")
    with backup_lock(folder):
        marker = folder / RESET_MARKER
        reset = marker.is_file()
        copies = _daily_copies(folder)
        previous, bad = _previous(copies, now)
        checked: list[CopyInfo] = []

        def check(copy: Path) -> None:
            info = _inspect(copy)
            if previous is not None and not reset:
                for table, before in previous.row_counts.items():
                    if info.row_counts[table] < before:
                        raise BackupError(
                            f"{table} has {info.row_counts[table]} rows, {before} in the "
                            "previous backup",
                            BackupReason.HISTORY_SHRANK,
                        )
            checked.append(info)

        path = migrate.backup_database(database, folder, now, prefix="cmt", check=check)
        (info,) = checked
        duration = round(time.monotonic() - started, 3)
        log.info(
            "backup.created",
            extra={
                "file": str(path),
                "size_bytes": info.size_bytes,
                "duration_seconds": duration,
                "row_counts": info.row_counts,
            },
        )
        if reset:
            _finish_reset(marker, previous, info)
        for copy, damaged in bad.items():
            if damaged:
                _set_aside(copy)
        # Delete nothing when older copies may hold rows that this one does not: right after
        # a restore, or when none of them could be compared.
        removed: list[str] = []
        if not reset and (previous is not None or not copies):
            removed = _rotate(folder, path, now, {copy.name for copy in bad})
    return BackupResult(path, info.size_bytes, info.row_counts, duration, removed)


def _finish_reset(marker: Path, previous: CopyInfo | None, info: CopyInfo) -> None:
    log.warning(
        "backup.history_reset",
        extra={
            "previous_row_counts": None if previous is None else previous.row_counts,
            "row_counts": info.row_counts,
        },
    )
    try:
        marker.unlink()
    except OSError as exc:  # it would turn the check off for the next backup too
        log.error(
            "backup.reset_marker_not_removed",
            extra={
                "error_category": ErrorCategory.STORAGE_ERROR,
                "file": str(marker),
                "error": str(exc),
            },
        )


def run_backup(database: Path, folder: Path, now: datetime) -> BackupAttempt:
    """`create_backup` for the job and the CLI: a failure is logged as `backup.failed`."""
    category, reason = ErrorCategory.STORAGE_ERROR, BackupReason.IO.value
    try:
        return BackupAttempt(create_backup(database, folder, now))
    except BackupError as exc:
        error, reason = str(exc), exc.reason.value
    except (StorageLockError, sqlite3.Error, OSError) as exc:
        error = f"{type(exc).__name__}: {exc}"
    except Exception as exc:
        category, reason = ErrorCategory.INTERNAL_ERROR, "internal"
        error = f"{type(exc).__name__}: {exc}"
    log_failure(error, reason, category)
    return BackupAttempt(None, resumable=reason == BackupReason.IO)


def log_failure(
    error: str,
    reason: str = BackupReason.IO.value,
    category: ErrorCategory = ErrorCategory.STORAGE_ERROR,
) -> None:
    log.error("backup.failed", extra={"error_category": category, "reason": reason, "error": error})
