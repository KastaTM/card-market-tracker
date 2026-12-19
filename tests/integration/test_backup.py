"""P03 AC-08 (INC-03-08): verified backups, the shrink check and its reset, the lock and a
restore with the steps of docs/runbooks/backup-restore.md. Rotation rules:
tests/unit/test_backup_rotation.py; the scheduled job: tests/unit/test_maintenance_job.py."""

from __future__ import annotations

import json
import logging
import shutil
import sqlite3
import threading
import time
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from card_market_tracker import cli
from card_market_tracker.cli import run as cli_run
from card_market_tracker.infrastructure.config import Settings
from card_market_tracker.infrastructure.db import backup, migrate
from card_market_tracker.infrastructure.db.engine import create_db_engine, database_path
from card_market_tracker.infrastructure.db.write_lock import StorageLockError, writer_lock
from card_market_tracker.infrastructure.http import SourceClient
from card_market_tracker.infrastructure.logging import ErrorCategory

NOW = datetime(2026, 12, 19, 16, 3, 12, 123456, tzinfo=UTC)
DAY = timedelta(days=1)


@pytest.fixture
def data(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    data = tmp_path / "data"
    data.mkdir()
    monkeypatch.setenv("CMT_DATA_DIR", str(data))
    engine = create_db_engine(database_path(data))
    migrate.upgrade(engine)
    engine.dispose()
    add_days(data, 3)
    return data


def execute(path: Path, *statements: str) -> None:
    with closing(sqlite3.connect(path)) as conn, conn:
        for statement in statements:
            conn.execute(statement)


def add_days(data: Path, days: int) -> None:
    """One more series with one price a day (foreign keys are off on this connection)."""
    with closing(sqlite3.connect(database_path(data))) as conn, conn:
        product = conn.execute("SELECT count(*) + 1 FROM market_series").fetchone()[0]
        series = conn.execute(
            "INSERT INTO market_series (source, price_type, window_days, currency, vat, "
            "language_agnostic, product_id, created_at) VALUES ('tcgdex-market', "
            "'MARKETPLACE_TREND', 0, 'EUR', 'UNKNOWN', 1, ?, '2026-11-01T00:00:00.000000Z')",
            (product,),
        ).lastrowid
        for day in range(1, days + 1):
            stamp = f"2026-11-{day:02}T12:30:00.000000Z"
            conn.execute(
                "INSERT INTO market_snapshot (series_id, day, amount_minor, observed_at, "
                "fetched_at) VALUES (?, ?, ?, ?, ?)",
                (series, stamp[:10], 100 + day, stamp, stamp),
            )


def every_row(path: Path) -> dict[str, list[tuple[Any, ...]]]:
    with closing(sqlite3.connect(path)) as conn:
        tables = conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
        return {t: sorted(conn.execute(f"SELECT * FROM {t}"), key=repr) for (t,) in tables}


def make(data: Path, now: datetime = NOW) -> backup.BackupResult:
    return backup.create_backup(database_path(data), data / "backups", now)


def files(data: Path) -> set[str]:
    return {p.name for p in (data / "backups").iterdir()} - {backup.LOCK_FILE}


def events(caplog: pytest.LogCaptureFixture, name: str) -> list[dict[str, Any]]:
    return [vars(r) for r in caplog.records if r.getMessage() == name]


# Create and verify -----------------------------------------------------------------------


def test_backup_is_verified_before_rename(data: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    folder, real = data / "backups", migrate._integrity
    seen: list[set[str]] = []

    def integrity(path: Path) -> str:
        seen.append(files(data))
        return real(path)

    monkeypatch.setattr(migrate, "_integrity", integrity)
    result = make(data)
    assert result.path == folder / "cmt-20261219T160312123456Z.sqlite3"
    assert seen == [{result.path.name + ".tmp"}]  # not under its final name yet
    assert files(data) == {result.path.name}
    assert result.row_counts == {"market_series": 1, "market_snapshot": 3}
    assert every_row(result.path) == every_row(database_path(data))

    monkeypatch.setattr(migrate, "_integrity", lambda _path: "row 1 missing from index x")
    with pytest.raises(migrate.BackupError) as failure:
        make(data, NOW + DAY)
    assert failure.value.reason is migrate.BackupReason.INTEGRITY_CHECK
    assert files(data) == {result.path.name}


def test_backup_detects_shrunk_history(data: Path) -> None:
    first = make(data)
    execute(database_path(data), "DELETE FROM market_snapshot WHERE day = '2026-11-03'")
    with pytest.raises(migrate.BackupError, match="market_snapshot") as failure:
        make(data, NOW + DAY)
    assert failure.value.reason is migrate.BackupReason.HISTORY_SHRANK
    assert files(data) == {first.path.name}
    add_days(data, 1)  # as many rows as before: the count no longer shrinks
    assert make(data, NOW + DAY).row_counts == {"market_series": 2, "market_snapshot": 3}


def test_operational_tables_may_shrink(data: Path) -> None:
    """Only `market_series` and `market_snapshot` are history (ADR-0008, ADR-0010 section 4)."""
    execute(
        database_path(data),
        "INSERT INTO schedule_state VALUES ('maintenance.backup', '2026-12-18T16:00:00.000000Z',"
        " 1, '2026-12-18T16:00:00.000000Z', NULL)",
    )
    make(data)
    execute(database_path(data), "DELETE FROM schedule_state")
    assert make(data, NOW + DAY).path.exists()


def test_first_backup_after_restore_succeeds(data: Path, caplog: pytest.LogCaptureFixture) -> None:
    old = make(data)
    add_days(data, 5)
    richer = make(data, NOW + DAY)
    shutil.copy(old.path, database_path(data))  # the restore
    with pytest.raises(migrate.BackupError):
        make(data, NOW + DAY * 2)
    marker = data / "backups" / backup.RESET_MARKER
    marker.touch()
    same_day = NOW + DAY + timedelta(hours=1)
    result = make(data, same_day)
    assert result.row_counts == old.row_counts
    (reset,) = events(caplog, "backup.history_reset")
    assert reset["levelno"] == logging.WARNING
    assert reset["previous_row_counts"] == richer.row_counts
    assert reset["row_counts"] == old.row_counts
    # The backup that accepts fewer rows deletes nothing: the richer copy of the same day stays.
    assert result.removed == [] and richer.path.exists()
    assert not marker.exists()  # one use: the check is back
    execute(database_path(data), "DELETE FROM market_snapshot")
    with pytest.raises(migrate.BackupError):
        make(data, NOW + DAY * 3)


def test_a_failed_backup_keeps_the_reset_marker(
    data: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    make(data)
    marker = data / "backups" / backup.RESET_MARKER
    marker.touch()
    monkeypatch.setattr(migrate, "_integrity", lambda _path: "broken")
    with pytest.raises(migrate.BackupError):
        make(data, NOW + DAY)
    assert marker.exists()


def test_failed_backup_deletes_nothing(data: Path, caplog: pytest.LogCaptureFixture) -> None:
    folder = data / "backups"
    for age in range(30, 0, -1):  # more than any tier keeps, and never rotated
        shutil.copy(
            database_path(data), folder_file(folder, f"cmt-{stamp(NOW - DAY * age)}.sqlite3")
        )
        folder_file(folder, f"pre-migration-{stamp(NOW - DAY * age)}.sqlite3").touch()
    folder_file(folder, f"cmt-{stamp(NOW - DAY)}.sqlite3.tmp").touch()
    before = files(data)
    execute(database_path(data), "DELETE FROM market_snapshot")
    attempt = backup.run_backup(database_path(data), folder, NOW)
    assert attempt.result is None and not attempt.resumable
    assert files(data) == before
    (failed,) = events(caplog, "backup.failed")
    assert failed["levelno"] == logging.ERROR
    assert failed["error_category"] is ErrorCategory.STORAGE_ERROR
    assert failed["reason"] == "history_shrank"
    assert not events(caplog, "backup.rotated")


def stamp(moment: datetime) -> str:
    return moment.strftime("%Y%m%dT%H%M%S%fZ")


def folder_file(folder: Path, name: str) -> Path:
    folder.mkdir(exist_ok=True)
    return folder / name


def test_interrupted_backup_is_ignored(data: Path, caplog: pytest.LogCaptureFixture) -> None:
    """A process killed mid-copy leaves only temporary files: never a backup, never a reason
    to skip one, and removed by the next verified backup. Other files are left alone."""
    folder = data / "backups"
    orphans = {
        f"cmt-{stamp(NOW)}.sqlite3.tmp",
        f"cmt-{stamp(NOW)}.sqlite3.tmp-journal",
        f"pre-migration-{stamp(NOW)}.sqlite3.tmp",
    }
    foreign = {"notes.txt", "mine.tmp", f"cmt-{stamp(NOW)}.sqlite3.tmp.old"}
    for name in orphans | foreign:
        folder_file(folder, name).write_bytes(b"half a page")
    assert not backup.completed_since(folder, NOW - DAY, NOW)
    result = make(data, NOW + timedelta(minutes=15))
    assert files(data) == foreign | {result.path.name}
    assert set(result.removed) == orphans
    assert backup.completed_since(folder, NOW, NOW + DAY)


def test_rotation_runs_after_the_backup(data: Path, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO)
    folder = data / "backups"
    for age in range(1, 5):
        folder_file(folder, f"pre-migration-{stamp(NOW - DAY * age)}.sqlite3").touch()
    result = make(data)
    oldest = f"pre-migration-{stamp(NOW - DAY * 4)}.sqlite3"
    assert result.removed == [oldest] and oldest not in files(data)
    (created,) = events(caplog, "backup.created")
    assert created["file"] == str(result.path)
    assert created["size_bytes"] == result.path.stat().st_size
    assert created["row_counts"] == {"market_series": 1, "market_snapshot": 3}
    assert created["duration_seconds"] >= 0
    (rotated,) = events(caplog, "backup.rotated")
    assert rotated["removed"] == [oldest]


def test_a_second_backup_never_deletes_the_first_one_of_the_day(data: Path) -> None:
    """Found in a drill: damage outside the history passes the checks, and the copy that holds
    it must not replace, at once, the good one made hours before."""
    good = make(data)
    execute(database_path(data), "DELETE FROM game")
    assert make(data, NOW + timedelta(hours=2)).removed == []
    assert good.path.exists()
    assert make(data, NOW + DAY).removed == [good.path.name]


def test_a_copy_that_cannot_be_deleted_does_not_fail_the_backup(
    data: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    folder = data / "backups"
    for age in range(1, 6):
        folder_file(folder, f"pre-migration-{stamp(NOW - DAY * age)}.sqlite3").touch()
    stuck, real = f"pre-migration-{stamp(NOW - DAY * 4)}.sqlite3", Path.unlink

    def unlink(self: Path, missing_ok: bool = False) -> None:
        if self.name == stuck:
            raise PermissionError("in use")
        real(self, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", unlink)
    result = make(data)
    assert result.path.exists()
    assert result.removed == [f"pre-migration-{stamp(NOW - DAY * 5)}.sqlite3"]
    assert events(caplog, "backup.rotation_failed")[0]["file"] == stuck


def test_an_unreadable_previous_backup_falls_back_to_an_older_one(
    data: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """A truncated or empty newest copy must not turn the shrink check off."""
    make(data)
    (data / "backups" / f"cmt-{stamp(NOW + DAY)}.sqlite3").write_bytes(b"")
    (data / "backups" / f"cmt-{stamp(NOW + DAY * 2)}.sqlite3").write_bytes(b"garbage" * 999)
    execute(database_path(data), "DELETE FROM market_snapshot")
    with pytest.raises(migrate.BackupError, match="market_snapshot"):
        make(data, NOW + DAY * 3)
    assert len(events(caplog, "backup.previous_unreadable")) == 2


def test_a_damaged_copy_never_replaces_the_good_one_of_its_day(data: Path) -> None:
    good, damaged = make(data).path, make(data, NOW + timedelta(hours=6)).path
    content = bytearray(damaged.read_bytes())
    content[4096:] = b"\xff" * (len(content) - 4096)  # the header still says SQLite
    damaged.write_bytes(content)
    for day in range(1, 4):
        assert make(data, NOW + DAY * day).removed == []
    assert good.exists()
    assert damaged.name + ".damaged" in files(data)  # set aside, not deleted


def test_damage_outside_the_history_is_found_in_the_previous_copy(data: Path) -> None:
    """Its history can still be counted, so only `integrity_check` sees it."""
    good, damaged = make(data).path, make(data, NOW + timedelta(hours=6)).path
    with closing(sqlite3.connect(damaged)) as conn:
        page = conn.execute("SELECT rootpage FROM sqlite_master WHERE name = 'game'").fetchone()[0]
        size = conn.execute("PRAGMA page_size").fetchone()[0]
    with open(damaged, "r+b") as file:
        file.seek((page - 1) * size)
        file.write(b"\xff" * size)
    assert backup._inspect(damaged).row_counts == backup._inspect(good).row_counts
    assert make(data, NOW + DAY).removed == []
    assert good.exists() and damaged.name + ".damaged" in files(data)


def test_a_copy_that_is_only_busy_is_not_set_aside(
    data: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Nor does it take the place of the good copy of the same day."""
    first, real = make(data).path, migrate.open_copy
    busy = make(data, NOW + timedelta(hours=6)).path

    def open_copy(path: Path) -> sqlite3.Connection:
        if path == busy:
            raise sqlite3.OperationalError("unable to open database file")
        return real(path)

    monkeypatch.setattr(migrate, "open_copy", open_copy)
    make(data, NOW + DAY * 2)
    assert first.exists() and busy.exists()


def test_a_windows_share_is_a_valid_backup_folder(monkeypatch: pytest.MonkeyPatch) -> None:
    class Share:
        def resolve(self) -> Share:
            return self

        def as_uri(self) -> str:
            return "file://nas/backups/a%23b.sqlite3"

    assert migrate.read_only_uri(Share()) == "file:////nas/backups/a%23b.sqlite3?mode=ro"  # type: ignore[arg-type]
    assert migrate.read_only_uri(Path.cwd() / "x").startswith("file:///")


def test_nothing_is_rotated_when_no_previous_backup_can_be_read(data: Path) -> None:
    folder = data / "backups"
    for age in range(1, 30):
        folder_file(folder, f"cmt-{stamp(NOW - DAY * age)}.sqlite3").write_bytes(b"")
    assert make(data).removed == []
    assert len(files(data)) == 30


def test_a_future_stamp_never_counts_as_done(data: Path) -> None:
    """A clock that ran ahead once must not silence the backups until it is reached."""
    make(data, NOW + DAY * 365)
    assert not backup.completed_since(data / "backups", NOW - DAY, NOW)
    add_days(data, 1)
    make(data, NOW)
    execute(database_path(data), "DELETE FROM market_snapshot WHERE day = '2026-11-03'")
    with pytest.raises(migrate.BackupError):  # compared with today's copy, not the future one
        make(data, NOW + DAY)


@pytest.mark.parametrize("content", [None, b""], ids=["missing", "empty"])
def test_no_database_is_a_failure(data: Path, content: bytes | None) -> None:
    path = database_path(data)
    path.unlink()
    if content is not None:
        path.write_bytes(content)
    with pytest.raises(migrate.BackupError) as failure:
        make(data)
    assert failure.value.reason is migrate.BackupReason.IO
    assert path.exists() is (content is not None)  # never created


def test_a_damaged_database_is_an_integrity_failure(data: Path) -> None:
    good = make(data)
    database_path(data).write_bytes(b"not a database, " * 1000)
    with pytest.raises(migrate.BackupError) as failure:
        make(data, NOW + DAY)
    assert failure.value.reason is migrate.BackupReason.INTEGRITY_CHECK
    assert files(data) == {good.path.name}


def test_an_existing_backup_is_never_overwritten(data: Path) -> None:
    first = make(data)
    content = first.path.read_bytes()
    add_days(data, 1)
    with pytest.raises(migrate.BackupError, match="exists"):
        make(data)
    assert first.path.read_bytes() == content


def test_backup_while_writing_is_consistent(data: Path) -> None:
    """Each transaction adds one series and its 2 prices: a copy never holds half of one."""
    path, stop, started = database_path(data), threading.Event(), threading.Event()
    errors: list[Exception] = []

    def write() -> None:
        try:
            while not stop.is_set():
                add_days(data, 2)
                started.set()
        except Exception as error:
            errors.append(error)
            started.set()

    writer = threading.Thread(target=write)
    writer.start()
    try:
        assert started.wait(10)
        copies = [make(data, NOW + timedelta(seconds=i)) for i in range(5)]
    finally:
        stop.set()
        writer.join(10)
    assert errors == []
    assert copies[-1].row_counts["market_series"] > copies[0].row_counts["market_series"]
    for copy in copies:
        assert copy.row_counts["market_snapshot"] == 2 * copy.row_counts["market_series"] + 1
    assert every_row(path)["market_series"]


# Lock ------------------------------------------------------------------------------------


def test_the_backup_lock_refuses_a_second_holder(
    data: Path, caplog: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = data / "backups"
    with backup.backup_lock(folder):
        with pytest.raises(StorageLockError):
            make(data)
        attempt = backup.run_backup(database_path(data), folder, NOW)
        assert attempt.result is None and attempt.resumable
        assert events(caplog, "backup.failed")[0]["reason"] == "io"
        assert cli.main(["backup", "create"]) == 1
        # `cmt db upgrade` copies under the same lock: it refuses and migrates nothing.
        engine = create_db_engine(database_path(data))
        migrate.downgrade(engine, "0007")
        engine.dispose()
        assert cli.main(["db", "upgrade"]) == 1
        assert migrate.read_revision(database_path(data)) == "0007"
    assert files(data) == set()
    capsys.readouterr()
    assert cli.main(["db", "upgrade"]) == 0
    assert json.loads(capsys.readouterr().out)["backup"].startswith(str(folder))


# CLI -------------------------------------------------------------------------------------


def test_cli_backup_works_while_the_service_holds_the_writer_lock(
    data: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    with writer_lock(data):
        assert cli.main(["backup", "create"]) == 0
        created = json.loads(capsys.readouterr().out)
        assert cli.main(["backup", "verify", created["file"]]) == 0
    verified = json.loads(capsys.readouterr().out)
    assert created["status"] == verified["status"] == "ok"
    assert created["row_counts"] == verified["row_counts"]
    assert verified["row_counts"] == {"market_series": 1, "market_snapshot": 3}
    assert verified["revision"] == migrate.head_revision()
    assert verified["size_bytes"] == Path(created["file"]).stat().st_size
    assert files(data) == {Path(created["file"]).name}  # verifying leaves no -wal or -shm


def test_cli_backup_dir_setting(
    data: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("CMT_BACKUP_DIR", str(tmp_path / "elsewhere"))
    assert cli.main(["backup", "create"]) == 0
    assert Path(json.loads(capsys.readouterr().out)["file"]).parent == tmp_path / "elsewhere"
    assert not (data / "backups").exists()


def _broken(path: Path, good: Path) -> None:
    path.write_bytes(good.read_bytes()[:-8192])


def _not_cmt(path: Path, _good: Path) -> None:
    execute(path, "CREATE TABLE t (a)")


def _live(path: Path, good: Path) -> None:
    shutil.copy(good, path)
    path.with_name(path.name + "-wal").write_bytes(b"pending commits")


@pytest.mark.parametrize(
    "prepare",
    [lambda _p, _g: None, lambda p, _g: p.write_bytes(b""), _broken, _not_cmt, _live],
    ids=["missing", "empty", "truncated", "not-cmt", "has-a-wal"],
)
def test_cli_verify_refuses_a_bad_file(
    data: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str], prepare: Any
) -> None:
    path = tmp_path / "copy.sqlite3"
    prepare(path, make(data).path)
    existed = path.exists()
    assert cli.main(["backup", "verify", str(path)]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    failure = json.loads(captured.err.splitlines()[-1])
    assert failure["event"] == "backup.verify.failed"
    assert failure["error_category"] == "STORAGE_ERROR"
    assert path.exists() is existed


def test_cli_backup_failure_exits_1(data: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["backup"]) == 2
    database_path(data).unlink()
    assert cli.main(["backup", "create"]) == 1
    assert '"reason": "io"' in capsys.readouterr().err


# Scheduled job ---------------------------------------------------------------------------

SOURCES = """
[sources.tcgdex.budgets.scheduled]
max_requests = 1
max_duration_seconds = 60
[sources.tcgdex.budgets.manual]
max_requests = 1
max_duration_seconds = 60
"""
BACKUP = """
[maintenance.backup.schedule]
kind = "daily"
at = "16:00"
jitter_seconds = 900
enabled = true
"""


def serve(
    data: Path, monkeypatch: pytest.MonkeyPatch, start: datetime, hours: int, config: str
) -> None:
    """`cmt run` from `start` for `hours`, on a fake clock."""
    sources = data.parent / "sources.toml"
    sources.write_text(config, encoding="utf-8")
    monkeypatch.setenv("CMT_SOURCES_FILE", str(sources))
    now, stop = [start], threading.Event()

    def wait(seconds: float) -> bool:
        time.sleep(0.005)  # a submitted backup runs on a real thread
        now[0] += timedelta(seconds=max(seconds, 1.0))
        if now[0] >= start + timedelta(hours=hours):
            stop.set()
        return stop.is_set()

    def no_client(_source: str) -> SourceClient:
        raise AssertionError("no request expected")

    settings = Settings(data_dir=data, _env_file=None)
    assert (
        cli_run.serve(
            settings, client_factory=no_client, stop_event=stop, clock=lambda: now[0], wait=wait
        )
        == 0
    )


def test_backup_job_catches_up(
    data: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """The PC was off for 3 days: one verified backup 15 minutes after start-up, and no other
    until the next due time, even if the service restarts."""
    caplog.set_level(logging.INFO)
    old = make(data, NOW - DAY * 3).path
    add_days(data, 2)
    start = NOW.replace(hour=20, minute=0)
    serve(data, monkeypatch, start, 2, SOURCES + BACKUP)
    (made,) = files(data) - {old.name}
    stamped = datetime.strptime(made, "cmt-%Y%m%dT%H%M%S%fZ.sqlite3").replace(tzinfo=UTC)
    assert timedelta(minutes=15) <= stamped - start <= timedelta(minutes=20)
    assert backup.verify_copy(data / "backups" / made).row_counts["market_snapshot"] == 5
    (created,) = events(caplog, "backup.created")[1:]
    assert created["file"].endswith(made)
    assert events(caplog, "scheduler.ready")[0]["maintenance"] == ["maintenance.backup"]
    serve(data, monkeypatch, start + timedelta(hours=3), 2, SOURCES + BACKUP)
    assert files(data) == {old.name, made}


def test_an_attempt_that_cannot_be_counted_is_a_failed_backup(
    data: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def locked(*_args: object) -> None:
        raise StorageLockError("write lock not acquired within 30 s")

    monkeypatch.setattr(cli_run.SqlScheduleStateStore, "start_attempt", locked)
    serve(data, monkeypatch, NOW.replace(hour=20), 1, SOURCES + BACKUP)
    failed = events(caplog, "backup.failed")
    assert failed and failed[0]["reason"] == "io"
    assert "not counted" in failed[0]["error"]


def test_a_config_without_the_backup_job_says_so(
    data: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    serve(data, monkeypatch, NOW, 1, SOURCES)
    (warning,) = events(caplog, "schedule.disabled")
    assert (warning["levelno"], warning["job"]) == (logging.WARNING, "maintenance.backup")
    assert not (data / "backups").exists()


# Restore ---------------------------------------------------------------------------------


def test_restore_brings_back_every_row(data: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Steps 3 to 6 of docs/runbooks/backup-restore.md, from a backup of an older revision."""
    path, folder = database_path(data), data / "backups"
    engine = create_db_engine(path)
    migrate.downgrade(engine, "0007")
    engine.dispose()
    assert cli.main(["backup", "create"]) == 0
    copy = Path(json.loads(capsys.readouterr().out)["file"])
    before = every_row(path)
    assert cli.main(["db", "upgrade"]) == 0
    add_days(data, 9)
    execute(path, "DELETE FROM game", "DELETE FROM market_snapshot WHERE day = '2026-11-02'")
    lost = every_row(path)

    assert cli.main(["backup", "verify", str(copy)]) == 0  # 3. verify the copy
    quarantine = data / "quarantine" / "20261219T180000Z"  # 4. quarantine, never delete
    quarantine.mkdir(parents=True)
    for name in ("cmt.sqlite3", "cmt.sqlite3-wal", "cmt.sqlite3-shm"):
        if (data / name).exists():
            (data / name).rename(quarantine / name)
    shutil.copy(copy, path)  # 5. copy the backup
    (folder / backup.RESET_MARKER).touch()
    assert every_row(path) == before
    assert cli.main(["backup", "verify", str(path)]) == 0
    assert cli.main(["db", "upgrade"]) == 0  # 6. reset, migrate, back up
    assert cli.main(["backup", "create"]) == 0

    after = every_row(path)
    assert after.pop("schedule_state") == []
    assert after.pop("alembic_version") == [(migrate.head_revision(),)]
    before.pop("alembic_version")
    assert after == before
    assert every_row(quarantine / "cmt.sqlite3") == lost
    assert not (folder / backup.RESET_MARKER).exists()
