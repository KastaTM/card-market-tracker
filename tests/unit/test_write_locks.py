"""INC-02-03b: single writer, in process and across processes (ADR-0002, ADR-0006)."""

from __future__ import annotations

import subprocess
import sys
import threading
from pathlib import Path

import pytest

import card_market_tracker.infrastructure.db.write_lock as write_lock_module
from card_market_tracker import cli
from card_market_tracker.infrastructure.db import migrate
from card_market_tracker.infrastructure.db.engine import create_db_engine, database_path
from card_market_tracker.infrastructure.db.source_health import SqlSourceHealthStore
from card_market_tracker.infrastructure.db.write_lock import (
    StorageLockError,
    write_lock,
    writer_lock,
)
from card_market_tracker.infrastructure.logging import ErrorCategory
from card_market_tracker.infrastructure.sources.framework import category_of
from card_market_tracker.infrastructure.sources.health import HealthState

CONFIG = (
    "[sources.tcgdex.budgets.scheduled]\nmax_requests = 1\nmax_duration_seconds = 1\n"
    "[sources.tcgdex.budgets.manual]\nmax_requests = 1\nmax_duration_seconds = 1\n"
)
# Holds the writer lock in another process until stdin closes.
HOLDER = """
import sys
from pathlib import Path
from card_market_tracker.infrastructure.db.write_lock import writer_lock
with writer_lock(Path(sys.argv[1])):
    print("held", flush=True)
    sys.stdin.read()
"""


@pytest.fixture
def data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    data = tmp_path / "data"
    data.mkdir()
    monkeypatch.setenv("CMT_DATA_DIR", str(data))
    config = tmp_path / "sources.toml"
    config.write_text(CONFIG, encoding="utf-8")
    monkeypatch.setenv("CMT_SOURCES_FILE", str(config))
    engine = create_db_engine(database_path(data))
    migrate.upgrade(engine)
    engine.dispose()
    return data


def test_write_lock_timeout_is_storage_error() -> None:
    held, release = threading.Event(), threading.Event()

    def hold() -> None:
        with write_lock():
            held.set()
            release.wait(5)

    holder = threading.Thread(target=hold)
    holder.start()
    held.wait(5)
    try:
        with pytest.raises(StorageLockError) as error, write_lock(timeout=0.05):
            pass
    finally:
        release.set()
        holder.join()
    assert category_of(error.value) is ErrorCategory.STORAGE_ERROR  # never NETWORK_ERROR


def test_nested_write_lock_times_out_as_storage_error() -> None:
    """ADR-0006 `threading.Lock`: a nested write on one thread is a bug, reported, not hidden."""
    with write_lock(), pytest.raises(StorageLockError), write_lock(timeout=0.05):
        pass


def test_health_writes_take_the_write_lock(data_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A held in-process lock makes a health writer fail with STORAGE_ERROR; reads go on."""
    monkeypatch.setattr(write_lock_module, "WRITE_LOCK_TIMEOUT_SECONDS", 0.05)
    engine = create_db_engine(database_path(data_dir))
    store = SqlSourceHealthStore(engine)
    held, release = threading.Event(), threading.Event()

    def hold() -> None:
        with write_lock():
            held.set()
            release.wait(5)

    holder = threading.Thread(target=hold)
    holder.start()
    held.wait(5)
    try:
        health = store.get("tcgdex")  # reads never take the lock
        with pytest.raises(StorageLockError):
            store.save(health)
    finally:
        release.set()
        holder.join()
        engine.dispose()


def _hold_in_other_process(data_dir: Path) -> subprocess.Popen[str]:
    holder = subprocess.Popen(
        [sys.executable, "-c", HOLDER, str(data_dir)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    assert holder.stdout is not None
    assert holder.stdout.readline().strip() == "held"
    return holder


def test_writer_lock_refuses_a_second_writer(data_dir: Path) -> None:
    holder = _hold_in_other_process(data_dir)
    try:
        with pytest.raises(StorageLockError, match="stop the service first"), writer_lock(data_dir):
            pass
    finally:
        holder.communicate("")
    with writer_lock(data_dir):  # released when the holder exits
        pass


@pytest.mark.parametrize(
    "argv",
    [
        ["sources", "disable", "tcgdex"],
        ["sources", "enable", "tcgdex"],
        ["db", "upgrade"],
        ["catalog", "import", "--source", "tcgdex"],
    ],
)
def test_write_commands_refuse_while_another_writer_runs(
    data_dir: Path, argv: list[str], caplog: pytest.LogCaptureFixture
) -> None:
    holder = _hold_in_other_process(data_dir)
    try:
        assert cli.main(argv) == cli.EXIT_UNHEALTHY
    finally:
        holder.communicate("")
    failed = [r for r in caplog.records if r.levelname == "ERROR"]
    assert failed and failed[-1].__dict__["error_category"] == ErrorCategory.STORAGE_ERROR
    engine = create_db_engine(database_path(data_dir))
    assert SqlSourceHealthStore(engine).get("tcgdex").state is HealthState.HEALTHY
    engine.dispose()


def test_read_only_commands_ignore_the_writer_lock(
    data_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    holder = _hold_in_other_process(data_dir)
    try:
        assert cli.main(["sources", "status"]) == cli.EXIT_OK
        assert cli.main(["db", "current"]) == cli.EXIT_OK
    finally:
        holder.communicate("")


def test_catalog_import_reports_an_unopenable_lock_file(
    data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(*_args: object, **_kwargs: object) -> object:
        raise PermissionError("read-only data dir")

    monkeypatch.setattr(write_lock_module, "open", refuse, raising=False)
    assert cli.main(["catalog", "import", "--source", "tcgdex"]) == cli.EXIT_UNHEALTHY
