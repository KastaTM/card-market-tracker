"""INC-03-08: migration 0008 `schedule_state` and its store (ADR-0010 section 4)."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Engine, inspect, text
from sqlalchemy.exc import IntegrityError

from card_market_tracker.infrastructure.db import migrate
from card_market_tracker.infrastructure.db.engine import create_db_engine
from card_market_tracker.infrastructure.db.schedule_state import SqlScheduleStateStore

DUE = datetime(2026, 12, 19, 16, 0, tzinfo=UTC)
HOUR = timedelta(hours=1)
ROW: dict[str, Any] = {
    "job_id": "maintenance.backup",
    "period_due_at": "2026-12-19T16:00:00.000000Z",
    "attempts": 1,
    "last_attempt_at": "2026-12-19T16:03:00.000000Z",
    "closed_at": None,
}
INSERT = text(
    "INSERT INTO schedule_state VALUES "
    "(:job_id, :period_due_at, :attempts, :last_attempt_at, :closed_at)"
)


@pytest.fixture
def engine(tmp_path: Path) -> Iterator[Engine]:
    engine = create_db_engine(tmp_path / "cmt.sqlite3")
    migrate.upgrade(engine)
    yield engine
    engine.dispose()


@pytest.mark.parametrize(
    ("changes", "ok"),
    [
        ({}, True),
        ({"attempts": 5}, True),  # the limit is not in the CHECK: changing it needs no rebuild
        ({"attempts": -1}, False),
        ({"attempts": 1.5}, False),
        ({"attempts": None}, False),
        ({"period_due_at": None}, False),
        ({"last_attempt_at": None}, False),
    ],
)
def test_schedule_state_constraints(engine: Engine, changes: dict[str, Any], ok: bool) -> None:
    with engine.begin() as conn:
        if ok:
            conn.execute(INSERT, ROW | changes)
        else:
            with pytest.raises(IntegrityError):
                conn.execute(INSERT, ROW | changes)


def _schema(engine: Engine) -> dict[str, str]:
    with engine.connect() as conn:
        rows = conn.execute(text("SELECT name, sql FROM sqlite_master WHERE sql IS NOT NULL"))
        return {name: sql for name, sql in rows}


def test_migration_0008_only_creates_schedule_state(tmp_path: Path) -> None:
    engine = create_db_engine(tmp_path / "old.sqlite3")
    migrate.upgrade(engine, "0007")
    before = _schema(engine)
    migrate.upgrade(engine, "0008")
    after = _schema(engine)
    assert set(after) - set(before) == {"schedule_state"}
    assert {name: after[name] for name in before} == before  # nothing altered or rebuilt
    migrate.downgrade(engine, "0007")
    assert _schema(engine) == before
    assert "schedule_state" not in inspect(engine).get_table_names()
    engine.dispose()


def test_attempts_are_counted_per_period(engine: Engine) -> None:
    store = SqlScheduleStateStore(engine)
    assert store.get("maintenance.backup") is None
    first = store.start_attempt("maintenance.backup", DUE, DUE)
    second = store.start_attempt("maintenance.backup", DUE, DUE + HOUR)
    assert (first.attempts, second.attempts) == (1, 2)
    assert second.last_attempt_at == DUE + HOUR and second.closed_at is None
    store.close("maintenance.backup", DUE, DUE + HOUR)
    assert store.get("maintenance.backup") == second.__class__(DUE, 2, DUE + HOUR, DUE + HOUR)
    other = store.start_attempt("tcgdex", DUE, DUE)  # one row per job
    assert other.attempts == 1
    # A new period resets the count and opens the row again.
    fresh = store.start_attempt("maintenance.backup", DUE + HOUR * 24, DUE + HOUR * 24)
    assert (fresh.attempts, fresh.closed_at) == (1, None)
    store.close("maintenance.backup", DUE, DUE + HOUR * 25)  # an old period: ignored
    assert store.get("maintenance.backup") == fresh
