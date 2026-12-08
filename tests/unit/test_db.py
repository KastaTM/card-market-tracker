"""AC-04 / AC-05 / AC-06: engine PRAGMAs, reversible migrations, backup before migrate."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest
from alembic.autogenerate import compare_metadata
from alembic.runtime.migration import MigrationContext
from sqlalchemy import text

from card_market_tracker import cli
from card_market_tracker.infrastructure.db import engine as db_engine
from card_market_tracker.infrastructure.db import migrate
from card_market_tracker.infrastructure.db.models import Base


def _schema(path: Path) -> list[tuple[str, str]]:
    with sqlite3.connect(path) as conn:
        rows = conn.execute(
            "SELECT name, sql FROM sqlite_master WHERE sql IS NOT NULL ORDER BY name"
        ).fetchall()
    return [(str(name), str(sql)) for name, sql in rows]


def test_sqlite_pragmas_applied(tmp_path: Path) -> None:
    engine = db_engine.create_db_engine(tmp_path / "cmt.sqlite3")
    with engine.connect() as conn:
        assert conn.execute(text("PRAGMA journal_mode")).scalar() == "wal"
        assert conn.execute(text("PRAGMA synchronous")).scalar() == 2  # FULL
        assert conn.execute(text("PRAGMA foreign_keys")).scalar() == 1
        assert (conn.execute(text("PRAGMA busy_timeout")).scalar() or 0) > 0
    engine.dispose()


def test_ddl_rolls_back_on_failure(tmp_path: Path) -> None:
    path = tmp_path / "cmt.sqlite3"
    engine = db_engine.create_db_engine(path)
    with pytest.raises(RuntimeError), engine.begin() as conn:
        conn.execute(text("CREATE TABLE half_done (id INTEGER)"))
        raise RuntimeError("second migration step failed")
    engine.dispose()
    assert "half_done" not in {name for name, _ in _schema(path)}


def test_migrations_roundtrip(tmp_path: Path) -> None:
    path = tmp_path / "cmt.sqlite3"
    engine = db_engine.create_db_engine(path)
    head = migrate.head_revision()
    migrate.upgrade(engine)
    assert migrate.current_revision(engine) == head
    first = _schema(path)
    migrate.downgrade(engine, "base")
    assert migrate.current_revision(engine) is None
    migrate.upgrade(engine)
    assert _schema(path) == first
    engine.dispose()


def test_models_match_migrations(tmp_path: Path) -> None:
    engine = db_engine.create_db_engine(tmp_path / "cmt.sqlite3")
    migrate.upgrade(engine)
    with engine.connect() as conn:
        diff = compare_metadata(MigrationContext.configure(conn), Base.metadata)
    assert diff == []
    engine.dispose()


def _run(argv: list[str], data_dir: Path, monkeypatch: pytest.MonkeyPatch) -> int:
    monkeypatch.setenv("CMT_DATA_DIR", str(data_dir))
    return cli.main(argv)


def test_db_upgrade_fresh_makes_no_backup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _run(["db", "upgrade"], tmp_path, monkeypatch) == 0
    out = json.loads(capsys.readouterr().out)
    assert out == {"status": "ok", "revision": migrate.head_revision(), "backup": None}
    assert not (tmp_path / "backups").exists()


def test_upgrade_backs_up_existing_db(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    with sqlite3.connect(tmp_path / "cmt.sqlite3") as conn:
        conn.execute("CREATE TABLE keep (v INTEGER)")
        conn.execute("INSERT INTO keep VALUES (42)")
    assert _run(["db", "upgrade"], tmp_path, monkeypatch) == 0
    out = json.loads(capsys.readouterr().out)
    backups = list((tmp_path / "backups").glob("pre-migration-*.sqlite3"))
    assert len(backups) == 1
    assert out["backup"] == str(backups[0])
    with sqlite3.connect(backups[0]) as conn:
        assert conn.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert conn.execute("SELECT v FROM keep").fetchall() == [(42,)]
    assert not list((tmp_path / "backups").glob("*.tmp"))


def test_upgrade_aborts_when_backup_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "cmt.sqlite3").write_bytes(b"")
    with sqlite3.connect(tmp_path / "cmt.sqlite3") as conn:
        conn.execute("CREATE TABLE keep (v INTEGER)")

    def broken(*args: object, **kwargs: object) -> Path:
        raise migrate.BackupError("disk full")

    monkeypatch.setattr(migrate, "backup_database", broken)
    assert _run(["db", "upgrade"], tmp_path, monkeypatch) != 0
    logs = [json.loads(line) for line in capsys.readouterr().err.splitlines()]
    assert any(r.get("error_category") == "STORAGE_ERROR" for r in logs)
    with sqlite3.connect(tmp_path / "cmt.sqlite3") as conn:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master")}
    assert "alembic_version" not in tables  # no migration ran


def test_backup_rejects_failed_integrity_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "cmt.sqlite3"
    with sqlite3.connect(source) as conn:
        conn.execute("CREATE TABLE keep (v INTEGER)")
    monkeypatch.setattr(migrate, "_integrity", lambda path: "database disk image is malformed")
    with pytest.raises(migrate.BackupError, match="integrity"):
        migrate.backup_database(source, tmp_path / "backups")
    assert not list((tmp_path / "backups").iterdir())


def test_db_current_without_database(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _run(["db", "current"], tmp_path, monkeypatch) == 0
    assert json.loads(capsys.readouterr().out) == {"revision": None}
    assert not (tmp_path / "cmt.sqlite3").exists()  # reading never creates the database


def test_db_current_after_upgrade(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _run(["db", "upgrade"], tmp_path, monkeypatch) == 0
    capsys.readouterr()
    assert _run(["db", "current"], tmp_path, monkeypatch) == 0
    assert json.loads(capsys.readouterr().out) == {"revision": migrate.head_revision()}


def test_db_upgrade_storage_error_on_missing_data_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _run(["db", "upgrade"], tmp_path / "missing", monkeypatch) != 0
    logs = [json.loads(line) for line in capsys.readouterr().err.splitlines()]
    assert any(r.get("error_category") == "STORAGE_ERROR" for r in logs)


def test_db_without_subcommand_is_usage_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert _run(["db"], tmp_path, monkeypatch) == 2


def test_backup_cleans_partial_on_os_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    with sqlite3.connect(tmp_path / "cmt.sqlite3") as conn:
        conn.execute("CREATE TABLE keep (v INTEGER)")
    (tmp_path / "backups").write_text("not a directory", encoding="utf-8")
    assert _run(["db", "upgrade"], tmp_path, monkeypatch) == 1
    logs = [json.loads(line) for line in capsys.readouterr().err.splitlines()]
    assert any(r.get("error_category") == "STORAGE_ERROR" for r in logs)
    assert not list(tmp_path.glob("**/*.tmp"))
    assert migrate.read_revision(tmp_path / "cmt.sqlite3") is None  # no migration ran


def test_db_current_never_modifies_database(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "cmt.sqlite3"
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE keep (v INTEGER)")
    before = path.read_bytes()
    assert _run(["db", "current"], tmp_path, monkeypatch) == 0
    assert json.loads(capsys.readouterr().out) == {"revision": None}
    assert path.read_bytes() == before  # still rollback-journal mode, untouched
