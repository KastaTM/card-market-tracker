"""Single writer (ADR-0002, ADR-0006).

- In process: one write lock around every write transaction, unit and health writes
  alike, taken with a 30 s timeout. Fetching and validation stay outside it.
- Across processes: an exclusive OS lock on `<data_dir>/cmt.writer.lock`, held by
  `cmt run` for its life and by every CLI command that writes. The OS releases it
  when the process dies, power loss included.
"""

from __future__ import annotations

import sys
import threading
from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager
from pathlib import Path

from card_market_tracker.infrastructure.logging import ErrorCategory

WRITE_LOCK_TIMEOUT_SECONDS = 30.0
WRITER_LOCK_FILE = "cmt.writer.lock"
# ADR-0006: a plain `threading.Lock`. Nesting a write transaction on one thread is a bug;
# it times out as STORAGE_ERROR instead of hiding a second `BEGIN IMMEDIATE`.
_WRITE_LOCK = threading.Lock()


class StorageLockError(Exception):
    """The write lock could not be taken: `STORAGE_ERROR`, never a bare `TimeoutError`."""

    category = ErrorCategory.STORAGE_ERROR


@contextmanager
def write_lock(timeout: float | None = None) -> Iterator[None]:
    timeout = WRITE_LOCK_TIMEOUT_SECONDS if timeout is None else timeout
    if not _WRITE_LOCK.acquire(timeout=timeout):
        raise StorageLockError(f"write lock not acquired within {timeout:.0f} s")
    try:
        yield
    finally:
        _WRITE_LOCK.release()


if sys.platform == "win32":
    import msvcrt

    def _try_lock(fd: int) -> bool:
        try:
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        except OSError:
            return False
        return True

    def _unlock(fd: int) -> None:
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)

else:
    import fcntl

    def _try_lock(fd: int) -> bool:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return False
        return True

    def _unlock(fd: int) -> None:
        fcntl.flock(fd, fcntl.LOCK_UN)


def writer_lock(data_dir: Path) -> AbstractContextManager[None]:
    """Hold the cross-process writer lock, or raise `StorageLockError` at once."""
    return file_lock(
        data_dir / WRITER_LOCK_FILE, "another CMT writer is running; stop the service first"
    )


@contextmanager
def file_lock(path: Path, held: str) -> Iterator[None]:
    """Hold an exclusive OS lock on `path`, or raise `StorageLockError(held)` at once."""
    with open(path, "a+b") as handle:
        handle.seek(0)
        fd = handle.fileno()
        if not _try_lock(fd):
            raise StorageLockError(held)
        try:
            yield
        finally:
            handle.seek(0)
            _unlock(fd)
