"""INC-03-08: maintenance jobs in the scheduler (ADR-0010 sections 3 to 5): periods, at most
4 attempts, resumes, catch-up and closed periods. Fake clock, real `schedule_state` table."""

from __future__ import annotations

import logging
import random
import threading
import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Engine

from card_market_tracker.infrastructure.db import migrate
from card_market_tracker.infrastructure.db.engine import create_db_engine
from card_market_tracker.infrastructure.db.schedule_state import SqlScheduleStateStore
from card_market_tracker.infrastructure.db.write_lock import StorageLockError
from card_market_tracker.infrastructure.sources.config import Schedule
from card_market_tracker.infrastructure.sources.scheduler import (
    STORAGE_ERRORS,
    Ended,
    Job,
    Scheduler,
    ScheduleState,
)

JOB = "maintenance.backup"
DUE = datetime(2026, 12, 19, 16, 0, tzinfo=UTC)
DAY, HOUR, MINUTE = timedelta(days=1), timedelta(hours=1), timedelta(minutes=1)
TICK = timedelta(seconds=61)  # the loop wakes at least every 60 s; the fake clock adds 1 s
DAILY = Schedule(kind="daily", at="16:00", jitter_seconds=900, enabled=True)


@pytest.fixture
def engine(tmp_path: Path) -> Iterator[Engine]:
    engine = create_db_engine(tmp_path / "cmt.sqlite3")
    migrate.upgrade(engine)
    yield engine
    engine.dispose()


class World:
    """A backup folder reduced to its stamps, and a process that can be restarted."""

    def __init__(self, engine: Engine, now: datetime, last: datetime | None) -> None:
        self.now = now
        self.backups = [] if last is None else [last]
        self.starts: list[datetime] = []
        self.not_started: list[datetime] = []
        self.store = SqlScheduleStateStore(engine)
        self.result: Callable[[], bool | None] = lambda: None  # None: the backup succeeds
        self.on_wait: Callable[[], None] = lambda: None
        self.seed = 0

    def attempt(self, _run_id: str, _stop: threading.Event, count: Callable[[], None]) -> Ended:
        now = self.now
        try:
            count()
        except STORAGE_ERRORS:
            self.not_started.append(now)
            return Ended.RESUMABLE
        self.starts.append(now)
        resumable = self.result()
        if resumable is None:
            self.backups.append(now)
        return Ended.RESUMABLE if resumable else Ended.CLOSED

    def missing(self, due: datetime, now: datetime) -> list[str]:
        done = any(due - 15 * MINUTE <= stamp <= now for stamp in self.backups)
        return [] if done else [JOB]

    def job(self) -> Job:
        return Job(
            JOB,
            DAILY,
            self.attempt,
            self.missing,
            start_delay=15 * MINUTE,
            start_spread=timedelta(0),
        )

    def serve(self, until: datetime) -> Scheduler:
        """One life of the process, from `self.now` to `until`."""
        stop = threading.Event()
        self.seed += 1

        def wait(seconds: float) -> bool:
            deadline = time.monotonic() + 5
            while not scheduler.idle() and time.monotonic() < deadline:
                time.sleep(0.001)
            self.now += timedelta(seconds=max(seconds, 1.0))
            self.on_wait()
            if self.now >= until:
                stop.set()
            return stop.is_set()

        scheduler = Scheduler(
            [self.job()],
            state=self.store,
            max_concurrent_runs=2,
            stop_event=stop,
            clock=lambda: self.now,
            wait=wait,
            random=random.Random(self.seed),
        )
        scheduler.run()
        assert scheduler.close(5)
        return scheduler

    def state(self) -> ScheduleState:
        state = self.store.get(JOB)
        assert state is not None
        return state


def events(caplog: pytest.LogCaptureFixture, name: str) -> list[dict[str, Any]]:
    return [vars(r) for r in caplog.records if r.getMessage() == name]


def on_time(start: datetime, due: datetime) -> bool:
    return due - 15 * MINUTE <= start <= due + 15 * MINUTE + TICK


def test_one_backup_a_day_at_the_due_time(engine: Engine) -> None:
    world = World(engine, DUE + HOUR, last=DUE)
    world.serve(DUE + 10 * DAY + HOUR)
    assert len(world.starts) == 10
    assert all(on_time(s, DUE + DAY * (i + 1)) for i, s in enumerate(world.starts))
    assert world.state().closed_at is not None


@pytest.mark.parametrize("last", [None, DUE - 5 * DAY], ids=["first-start", "off-for-days"])
def test_a_missing_backup_is_made_15_minutes_after_start_up(
    engine: Engine, last: datetime | None
) -> None:
    """Missed days collapse into one backup, on any day and at any hour."""
    start = DUE + 11 * HOUR
    world = World(engine, start, last)
    world.serve(start + 3 * HOUR)
    (made,) = world.starts
    assert start + 15 * MINUTE <= made <= start + 15 * MINUTE + TICK
    assert world.state().period_due_at == DUE


def test_a_catch_up_inside_the_next_window_also_covers_that_day(engine: Engine) -> None:
    world = World(engine, DUE - 10 * MINUTE, last=DUE - 3 * DAY)
    world.serve(DUE + 12 * HOUR)
    (made,) = world.starts
    assert made >= DUE + 5 * MINUTE
    assert world.state().period_due_at == DUE


def test_an_early_start_inside_the_window_waits_for_the_planned_time(engine: Engine) -> None:
    world = World(engine, DUE - 14 * MINUTE, last=DUE - DAY)
    world.serve(DUE + 12 * HOUR)
    assert len(world.starts) == 1 and on_time(world.starts[0], DUE)


def test_a_manual_backup_before_the_planned_time_covers_the_day(engine: Engine) -> None:
    world = World(engine, DUE - 3 * HOUR, last=DUE - DAY)
    world.on_wait = lambda: (
        world.backups.append(world.now) if DUE - 15 * MINUTE <= world.now < DUE else None
    )
    world.seed = 1  # a positive offset: the planned time comes after the manual backup
    world.serve(DUE + 12 * HOUR)
    assert world.starts == []


def test_resumable_failures_are_resumed_3_times_then_the_period_closes(
    engine: Engine, caplog: pytest.LogCaptureFixture
) -> None:
    world = World(engine, DUE - HOUR, last=DUE - DAY)
    world.result = lambda: True
    world.serve(DUE + 12 * HOUR)
    gaps = [b - a for a, b in zip(world.starts, world.starts[1:], strict=False)]
    assert len(gaps) == 3
    for gap, minutes in zip(gaps, (10, 30, 90), strict=True):
        assert minutes * MINUTE <= gap <= (minutes + 1) * MINUTE + TICK
    assert (world.state().attempts, world.state().closed_at is None) == (4, False)
    (lost,) = events(caplog, "schedule.period_lost")
    assert (lost["levelno"], lost["job"]) == (logging.WARNING, JOB)
    world.serve(DUE + DAY + HOUR)  # and the next day starts afresh
    assert on_time(world.starts[4], DUE + DAY)


def test_a_resume_that_succeeds_ends_the_period(
    engine: Engine, caplog: pytest.LogCaptureFixture
) -> None:
    world = World(engine, DUE - HOUR, last=DUE - DAY)
    world.result = lambda: True if len(world.starts) < 2 else None
    world.serve(DUE + 12 * HOUR)
    assert len(world.starts) == 2
    assert world.state().closed_at is not None
    assert not events(caplog, "schedule.period_lost")


def test_a_closed_period_is_not_rerun_after_a_restart(
    engine: Engine, caplog: pytest.LogCaptureFixture
) -> None:
    """PR #64 review: a failed integrity check or a shrunk history waits for a person, and
    for the next due time; restarting the service does not try again."""
    world = World(engine, DUE - HOUR, last=DUE - DAY)
    world.result = lambda: False
    world.serve(DUE + HOUR)
    assert len(world.starts) == 1
    assert len(events(caplog, "schedule.period_lost")) == 1
    for restart in range(1, 6):
        world.serve(DUE + (restart + 1) * HOUR)
    assert len(world.starts) == 1
    world.serve(DUE + DAY + HOUR)
    assert len(world.starts) == 2 and on_time(world.starts[1], DUE + DAY)
    assert len(events(caplog, "schedule.period_lost")) == 2


def test_four_failed_attempts_are_not_rerun_after_a_restart(engine: Engine) -> None:
    world = World(engine, DUE - HOUR, last=DUE - DAY)
    world.result = lambda: True
    world.serve(DUE + 4 * HOUR)
    world.serve(DUE + 12 * HOUR)
    assert len(world.starts) == 4


def test_a_crash_loop_makes_at_most_4_attempts_a_period(engine: Engine) -> None:
    """Every life of the process dies inside the backup: counted at the start, never closed."""
    world = World(engine, DUE + HOUR, last=DUE - DAY)
    for _ in range(8):
        state = world.store.get(JOB)
        life = world.now
        world.result = lambda: None
        before = len(world.backups)
        world.serve(life + 20 * MINUTE)
        if len(world.backups) == before:
            assert state is not None and state.attempts == 4
            continue
        world.backups.pop()  # killed: no file, and the row stays open
        attempts = world.state().attempts
        assert life + 15 * MINUTE <= world.starts[-1] <= life + 15 * MINUTE + TICK
        with engine.begin() as conn:
            conn.exec_driver_sql("UPDATE schedule_state SET closed_at = NULL")
        assert attempts == len(world.starts)
    assert len(world.starts) == 4


def test_a_pending_resume_survives_a_restart(engine: Engine) -> None:
    world = World(engine, DUE - HOUR, last=DUE - DAY)
    world.result = lambda: True
    world.on_wait = lambda: None
    world.serve(DUE + 20 * MINUTE)
    tried = len(world.starts)
    world.result = lambda: None
    restart = world.now
    world.serve(DUE + 12 * HOUR)
    assert len(world.starts) == tried + 1
    assert world.starts[-1] >= restart + 15 * MINUTE
    assert world.state().attempts == tried + 1


@pytest.mark.parametrize("hours", [10, 40], ids=["same-period", "next-period"])
def test_a_resume_due_during_sleep_starts_on_wake(
    engine: Engine, caplog: pytest.LogCaptureFixture, hours: int
) -> None:
    world = World(engine, DUE - HOUR, last=DUE - DAY)
    world.result = lambda: True if len(world.starts) == 1 else None
    woke: list[datetime] = []

    def sleep() -> None:
        if len(world.starts) == 1 and not woke:
            world.now += hours * HOUR
            woke.append(world.now)

    world.on_wait = sleep
    world.serve(DUE + 47 * HOUR)
    assert woke and world.starts[1] - woke[0] <= TICK
    if hours == 10:
        assert not events(caplog, "schedule.period_lost")
        assert world.starts[2] > DUE + DAY - 15 * MINUTE
    else:
        (lost,) = events(caplog, "schedule.period_lost")
        assert lost["period_due_at"] == DUE.isoformat()
        assert world.state().period_due_at == DUE + DAY


def test_a_resume_never_runs_past_its_period(
    engine: Engine, caplog: pytest.LogCaptureFixture
) -> None:
    """A catch-up that fails just before the next window: that day's own run takes over."""
    start = DUE + DAY - 31 * MINUTE
    world = World(engine, start, last=DUE - DAY)
    world.result = lambda: True if len(world.starts) == 1 else None
    world.serve(DUE + DAY + 12 * HOUR)
    assert len(world.starts) == 2 and on_time(world.starts[1], DUE + DAY)
    (lost,) = events(caplog, "schedule.period_lost")
    assert lost["period_due_at"] == DUE.isoformat()
    assert (world.state().period_due_at, world.state().attempts) == (DUE + DAY, 1)


def test_a_restored_database_does_not_report_a_lost_period(
    engine: Engine, caplog: pytest.LogCaptureFixture
) -> None:
    """A backup holds its own attempt as still open: after a restore that is not a loss."""
    world = World(engine, DUE + 20 * HOUR, last=DUE + MINUTE)
    world.store.start_attempt(JOB, DUE, DUE)
    world.serve(DUE + DAY + HOUR)
    assert len(world.starts) == 1
    assert not events(caplog, "schedule.period_lost")


def test_a_crashing_job_closes_its_period(engine: Engine, caplog: pytest.LogCaptureFixture) -> None:
    def crash() -> bool:
        raise RuntimeError("wiring bug")

    world = World(engine, DUE - HOUR, last=DUE - DAY)
    world.result = crash
    world.serve(DUE + 12 * HOUR)
    assert len(world.starts) == 1
    assert events(caplog, "schedule.run.crashed")
    assert world.state().closed_at is not None


def test_an_attempt_that_cannot_be_counted_does_not_run(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = World(engine, DUE + HOUR, last=DUE - DAY)
    real, calls = world.store.start_attempt, [0]

    def start_attempt(job_id: str, due: datetime, now: datetime) -> ScheduleState:
        calls[0] += 1
        if calls[0] == 1:
            raise StorageLockError("write lock not acquired within 30 s")
        return real(job_id, due, now)

    monkeypatch.setattr(world.store, "start_attempt", start_attempt)
    world.serve(DUE + 12 * HOUR)
    (made,) = world.starts
    assert made >= DUE + HOUR + 25 * MINUTE
    assert len(world.not_started) == 1


def test_a_broken_schedule_state_table_is_reported_and_bounded(
    engine: Engine, caplog: pytest.LogCaptureFixture
) -> None:
    """Neither readable nor writable: the loop goes on, every try is reported as a failed
    backup, and the limit of 4 still holds."""
    world = World(engine, DUE - HOUR, last=DUE - DAY)
    with engine.begin() as conn:
        conn.exec_driver_sql("DROP TABLE schedule_state")
    world.serve(DUE + 12 * HOUR)
    assert world.starts == [] and len(world.not_started) == 4
    assert events(caplog, "schedule.state_failed")
    assert len(events(caplog, "schedule.period_lost")) == 1
    world.serve(DUE + DAY + 12 * HOUR)
    assert len(world.not_started) > 4  # and the next day it tries again


def test_a_queued_attempt_is_not_counted_when_the_service_stops(engine: Engine) -> None:
    """One worker, busy with a source run: the backup waits its turn and the stop cancels it."""
    world = World(engine, DUE + HOUR, last=DUE - DAY)
    hourly = Schedule(kind="interval", every_seconds=3600, jitter_seconds=0, enabled=True)

    def occupy(_run_id: str, stop: threading.Event, _count: Callable[[], None]) -> Ended:
        stop.wait(10)
        return Ended.CLOSED

    # It sorts before `maintenance.backup`, so it takes the only worker first.
    busy = Job("catalog", hourly, occupy, lambda _due, _now: ["catalog"], start_delay=MINUTE)
    stop_at = DUE + 3 * HOUR
    stop = threading.Event()
    started = threading.Event()

    def wait(seconds: float) -> bool:
        world.now += timedelta(seconds=max(seconds, 1.0))
        started.wait(0.001)
        if world.now >= stop_at:
            stop.set()
        return stop.is_set()

    scheduler = Scheduler(
        [busy, world.job()],
        state=world.store,
        max_concurrent_runs=1,
        stop_event=stop,
        clock=lambda: world.now,
        wait=wait,
    )
    scheduler.run()
    assert scheduler.close(5)
    assert world.starts == [] and world.store.get(JOB) is None


@pytest.mark.parametrize("failed", [False, True], ids=["succeeded", "resume-pending"])
def test_a_clock_corrected_backwards_replans_the_backup(
    engine: Engine, caplog: pytest.LogCaptureFixture, failed: bool
) -> None:
    """A backup stamped by a clock that ran a month ahead counts for nothing afterwards, and a
    resume planned on that clock does not wait a month."""
    world = World(engine, DUE + 30 * DAY + HOUR, last=DUE - DAY)
    world.result = lambda: True if failed and len(world.starts) == 1 else None

    corrected: list[datetime] = []

    def correct() -> None:
        if world.starts and not corrected:
            corrected.append(world.now)
            world.now = DUE + HOUR

    world.on_wait = correct
    world.serve(DUE + 31 * DAY)
    assert len(events(caplog, "scheduler.clock_jumped_back")) == 1
    assert DUE + HOUR <= world.starts[1] <= DUE + 2 * HOUR
    for day in range(1, 30):
        assert on_time(world.starts[1 + day], DUE + day * DAY), day
