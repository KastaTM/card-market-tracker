"""INC-02-03a: migration 0004 `source_health` (ADR-0005 "Persisted")."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path

import pytest
from sqlalchemy import Engine, inspect, text
from sqlalchemy.exc import IntegrityError

from card_market_tracker import cli
from card_market_tracker.infrastructure.db import migrate
from card_market_tracker.infrastructure.db.engine import create_db_engine, database_path

ROW = {
    "source_id": "tcgdex",
    "state": "HEALTHY",
    "consecutive_failures": 0,
    "disabled_reason": None,
    "last_failure_category": None,
    "updated_at": "2026-12-12T04:00:00.000000Z",
}
INSERT = text(
    "INSERT INTO source_health (source_id, state, consecutive_failures, disabled_reason, "
    "last_failure_category, updated_at) VALUES (:source_id, :state, :consecutive_failures, "
    ":disabled_reason, :last_failure_category, :updated_at)"
)


@pytest.fixture
def engine(tmp_path: Path) -> Iterator[Engine]:
    engine = create_db_engine(tmp_path / "cmt.sqlite3")
    migrate.upgrade(engine)
    yield engine
    engine.dispose()


def test_valid_rows_are_accepted(engine: Engine) -> None:
    with engine.begin() as conn:
        conn.execute(INSERT, ROW)
        conn.execute(
            INSERT, {**ROW, "source_id": "x", "state": "DISABLED", "disabled_reason": "OWNER"}
        )


@pytest.mark.parametrize(
    "changes",
    [
        {"state": "BROKEN"},
        {"state": "DISABLED"},  # a DISABLED row needs its reason
        {"disabled_reason": "OWNER"},  # and only a DISABLED row has one
        {"state": "DISABLED", "disabled_reason": "BORED"},
        {"consecutive_failures": -1},
        {"consecutive_failures": 1.5},
        {"updated_at": None},
    ],
)
def test_database_rejects_invalid_health(engine: Engine, changes: dict[str, object]) -> None:
    with pytest.raises(IntegrityError), engine.begin() as conn:
        conn.execute(INSERT, {**ROW, **changes})


def test_downgrade_to_0003_drops_only_source_health(engine: Engine) -> None:
    with engine.begin() as conn:
        conn.execute(INSERT, ROW)
        games = conn.execute(text("SELECT count(*) FROM game")).scalar_one()
    migrate.downgrade(engine, "0003")
    tables = set(inspect(engine).get_table_names())
    assert "source_health" not in tables
    assert {"game", "card_set", "product", "external_id_mapping", "candidate_product"} <= tables
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM game")).scalar_one() == games
    migrate.upgrade(engine)
    assert "source_health" in set(inspect(engine).get_table_names())


def test_cli_status_reports_unknown_stored_category(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A category written by a newer version (no CHECK on it) is STORAGE_ERROR, not a crash."""
    data = tmp_path / "data"
    data.mkdir()
    monkeypatch.setenv("CMT_DATA_DIR", str(data))
    engine = create_db_engine(database_path(data))
    migrate.upgrade(engine)
    with engine.begin() as conn:
        conn.execute(
            INSERT,
            {**ROW, "state": "DEGRADED", "consecutive_failures": 1, "last_failure_category": "NEW"},
        )
    engine.dispose()
    config = tmp_path / "sources.toml"
    config.write_text(
        "[sources.tcgdex.budgets.scheduled]\nmax_requests = 1\nmax_duration_seconds = 1\n"
        "[sources.tcgdex.budgets.manual]\nmax_requests = 1\nmax_duration_seconds = 1\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("CMT_SOURCES_FILE", str(config))
    assert cli.main(["sources", "status"]) == cli.EXIT_UNHEALTHY
    assert capsys.readouterr().out == ""
    with closing(sqlite3.connect(database_path(data))) as conn:
        assert conn.execute("SELECT last_failure_category FROM source_health").fetchone() == (
            "NEW",
        )
