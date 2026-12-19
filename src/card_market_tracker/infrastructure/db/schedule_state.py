"""SQLite store for `schedule_state` (ADR-0010 section 4). Each call is its own transaction."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime

from sqlalchemy import Engine
from sqlalchemy.orm import Session

from card_market_tracker.infrastructure.db.engine import IMMEDIATE
from card_market_tracker.infrastructure.db.models import ScheduleStateRow
from card_market_tracker.infrastructure.db.write_lock import write_lock
from card_market_tracker.infrastructure.sources.scheduler import ScheduleState


def _to_state(row: ScheduleStateRow) -> ScheduleState:
    return ScheduleState(row.period_due_at, row.attempts, row.last_attempt_at, row.closed_at)


class SqlScheduleStateStore:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    @contextmanager
    def _writing(self) -> Iterator[Session]:
        with (
            write_lock(),
            Session(self._engine.execution_options(**IMMEDIATE)) as session,
            session.begin(),
        ):
            yield session

    def get(self, job_id: str) -> ScheduleState | None:
        with Session(self._engine) as session:
            row = session.get(ScheduleStateRow, job_id)
            return None if row is None else _to_state(row)

    def start_attempt(self, job_id: str, due: datetime, now: datetime) -> ScheduleState:
        """Count an attempt; the first one of a new period resets the row."""
        with self._writing() as session:
            row = session.get(ScheduleStateRow, job_id) or ScheduleStateRow(job_id=job_id)
            row.attempts = row.attempts + 1 if row.period_due_at == due else 1
            row.period_due_at, row.last_attempt_at, row.closed_at = due, now, None
            session.add(row)
            return _to_state(row)

    def close(self, job_id: str, due: datetime, now: datetime) -> None:
        """End the period `due`: it gets no other attempt, not even after a restart."""
        with self._writing() as session:
            row = session.get(ScheduleStateRow, job_id)
            if row is not None and row.period_due_at == due:
                row.closed_at = now
