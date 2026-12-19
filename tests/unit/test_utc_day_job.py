"""INC-03-09: a job whose period is the UTC day, the market (ADR-0010 section 2): its window,
its latest start, sleep, an untrusted clock and the holds of its host. Fake clock."""

from __future__ import annotations

import logging
import random
import threading
import time
from collections.abc import Callable, Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Engine

from card_market_tracker.infrastructure.db import migrate
from card_market_tracker.infrastructure.db.engine import create_db_engine
from card_market_tracker.infrastructure.db.schedule_state import SqlScheduleStateStore
from card_market_tracker.infrastructure.sources.config import Schedule
from card_market_tracker.infrastructure.sources.health import HostHold
from card_market_tracker.infrastructure.sources.scheduler import Ended, Job, Scheduler

JOB = "tcgdex-market"
DUE = datetime(2026, 12, 20, 13, 15, tzinfo=UTC)
DAY, HOUR, MINUTE = timedelta(days=1), timedelta(hours=1), timedelta(minutes=1)
TICK = timedelta(seconds=61)
DAILY = Schedule(kind="daily", at="13:15", jitter_seconds=900, enabled=True)


@pytest.fixture
def engine(tmp_path: Path) -> Iterator[Engine]:
    engine = create_db_engine(tmp_path / "cmt.sqlite3")
    migrate.upgrade(engine)
    yield engine
    engine.dispose()


class World:
    def __init__(self, engine: Engine, now: datetime) -> None:
        self.now = now
        self.store = SqlScheduleStateStore(engine)
        self.done: set[date] = set()
        self.starts: list[datetime] = []
        self.result: Callable[[], Ended | None] = lambda: None  # None: the day is fetched
        self.hold: HostHold | None = None
        self.clock_behind = False
        self.on_wait: Callable[[], None] = lambda: None

    def run(self, _run_id: str, _stop: threading.Event, count: Callable[[], None]) -> Ended:
        count()
        self.starts.append(self.now)
        result = self.result()
        if result is None:
            self.done.add(self.now.date())
        return result or Ended.CLOSED

    def serve(
        self,
        until: datetime,
        seed: int = 1,
        others: tuple[Job, ...] | list[Job] = (),
        workers: int = 2,
        sync_until: datetime | None = None,
    ) -> None:
        """`sync_until`: from then on, a wait does not let the runs in progress finish first."""
        stop = threading.Event()

        def wait(seconds: float) -> bool:
            deadline = time.monotonic() + 5
            synced = sync_until is None or self.now < sync_until or self.now >= DUE + 2 * HOUR
            while synced and not scheduler.idle() and time.monotonic() < deadline:
                time.sleep(0.001)
            self.now += timedelta(seconds=max(seconds, 1.0))
            self.on_wait()
            if self.now >= until:
                stop.set()
            return stop.is_set()

        job = Job(
            JOB,
            DAILY,
            self.run,
            lambda due, _now: [] if due.date() in self.done else ["me06"],
            latest_start=timedelta(hours=23, minutes=30),
            hold=lambda now: (
                None if self.hold and self.hold.until and self.hold.until <= now else self.hold
            ),
            clock_behind=lambda _now: self.clock_behind,
        )
        scheduler = Scheduler(
            [*others, job],
            state=self.store,
            max_concurrent_runs=workers,
            stop_event=stop,
            clock=lambda: self.now,
            wait=wait,
            random=random.Random(seed),
        )
        scheduler.run()
        assert scheduler.close(5)


def events(caplog: pytest.LogCaptureFixture, name: str) -> list[dict[str, Any]]:
    return [vars(r) for r in caplog.records if r.getMessage() == name]


def on_time(start: datetime, due: datetime) -> bool:
    return due - 15 * MINUTE <= start <= due + 15 * MINUTE + TICK


def test_one_run_a_day(engine: Engine) -> None:
    world = World(engine, DUE - 13 * HOUR)
    world.serve(DUE + 9 * DAY + HOUR)
    assert len(world.starts) == 10
    assert all(on_time(start, DUE + DAY * i) for i, start in enumerate(world.starts))


@pytest.mark.parametrize(
    ("asleep", "woken"),
    [
        (timedelta(hours=5), "same-day"),
        (timedelta(hours=18), "next-morning"),
        (timedelta(hours=24), "next-window"),
    ],
)
def test_run_due_during_sleep_starts_on_wake(
    engine: Engine, caplog: pytest.LogCaptureFixture, asleep: timedelta, woken: str
) -> None:
    """The PC sleeps from 12:30. It wakes on the same day: the run starts at once. It wakes the
    next morning: that day is lost and logged, and the run waits for 13:15."""
    world = World(engine, DUE - 46 * MINUTE)
    slept: list[datetime] = []

    def sleep() -> None:
        if not slept:
            world.now += asleep
            slept.append(world.now)

    world.on_wait = sleep
    world.serve(DUE + 2 * DAY - HOUR)
    lost = [event["period_due_at"] for event in events(caplog, "schedule.period_lost")]
    if woken == "same-day":
        assert world.starts[0] - slept[0] <= TICK and lost == []
        assert on_time(world.starts[1], DUE + DAY)
    else:
        assert on_time(world.starts[0], DUE + DAY) and len(world.starts) == 1
        assert lost == [DUE.isoformat()]


@pytest.mark.parametrize(
    ("start", "runs"),
    [
        (DUE + 9 * HOUR, True),  # 22:15
        (DUE.replace(hour=23, minute=28), True),  # at 23:29 or a little later, never after 23:30
        (DUE.replace(hour=23, minute=29, second=30), False),
        (DUE.replace(hour=23, minute=59, second=30), False),
    ],
)
def test_a_catch_up_never_starts_after_the_latest_start(
    engine: Engine, caplog: pytest.LogCaptureFixture, start: datetime, runs: bool
) -> None:
    world = World(engine, start)
    world.serve(DUE + DAY - HOUR)
    if runs:
        (made,) = world.starts
        assert start + MINUTE <= made <= start + 16 * MINUTE + TICK
        assert made <= DUE.replace(hour=23, minute=30) + TICK
    else:
        assert world.starts == []  # nor early the next day
        assert len(events(caplog, "schedule.period_lost")) == 1


def test_no_resume_after_the_latest_start(engine: Engine, caplog: pytest.LogCaptureFixture) -> None:
    world = World(engine, DUE.replace(hour=22, minute=40))
    world.result = lambda: Ended.RESUMABLE
    world.serve(DUE + DAY - HOUR)
    assert 1 <= len(world.starts) <= 3
    assert all(start <= DUE.replace(hour=23, minute=30) + TICK for start in world.starts)
    (lost,) = events(caplog, "schedule.period_lost")
    assert lost["missing"] == ["me06"]


def test_a_run_that_waited_for_a_worker_past_midnight_does_not_start(
    engine: Engine, caplog: pytest.LogCaptureFixture
) -> None:
    """Queued behind a long run while the PC sleeps: at 07:15 the next day it would spend that
    day's fetch on the prices of the day before."""
    world = World(engine, DUE - HOUR)
    started, release = threading.Event(), threading.Event()

    def busy(_run_id: str, _stop: threading.Event, _count: Callable[[], None]) -> Ended:
        started.set()
        release.wait(5)
        return Ended.CLOSED

    slept: list[datetime] = []

    def sleep() -> None:
        if slept or world.now < DUE + 16 * MINUTE:
            return
        world.now += 18 * HOUR
        slept.append(world.now)
        release.set()

    world.on_wait = sleep
    other = Job("a-long-run", DAILY, busy, lambda _due, _now: [] if started.is_set() else ["x"])
    world.serve(DUE + DAY + HOUR, others=[other], workers=1, sync_until=DUE - 16 * MINUTE)
    assert slept
    assert len(world.starts) == 1 and on_time(world.starts[0], DUE + DAY)
    assert DUE.isoformat() in {e["period_due_at"] for e in events(caplog, "schedule.period_lost")}


def test_no_run_while_the_clock_cannot_be_trusted(
    engine: Engine, caplog: pytest.LogCaptureFixture
) -> None:
    """A clock that is behind would date the marks and the prices wrongly. It is checked again
    every 10 minutes, so a late NTP sync does not lose the day."""
    world = World(engine, DUE - HOUR)
    world.clock_behind = True

    def sync() -> None:
        if world.now >= DUE + 2 * HOUR:
            world.clock_behind = False

    world.on_wait = sync
    world.serve(DUE + 5 * HOUR)
    (made,) = world.starts
    assert DUE + 2 * HOUR <= made <= DUE + 2 * HOUR + 11 * MINUTE
    blocked = events(caplog, "market.clock_blocked")
    assert blocked and blocked[0]["levelno"] == logging.ERROR
    state = world.store.get(JOB)
    assert state is not None and state.attempts == 1  # waiting is not an attempt


@pytest.mark.parametrize(
    ("until", "starts"),
    [(DUE + 4 * HOUR, 1), (DUE + 11 * HOUR, 0), (None, 0)],
    ids=["released-today", "released-too-late", "blocked"],
)
def test_a_held_host_moves_the_run_or_loses_the_day(
    engine: Engine, caplog: pytest.LogCaptureFixture, until: datetime | None, starts: int
) -> None:
    caplog.set_level(logging.INFO)
    world = World(engine, DUE - HOUR)
    world.hold = HostHold("tcgdex", until)
    world.serve(DUE + DAY - HOUR)
    assert len(world.starts) == starts
    if starts:
        assert until is not None and until <= world.starts[0] <= until + TICK
        assert not events(caplog, "schedule.period_lost")
    else:
        assert world.store.get(JOB) is None  # a hold is not an attempt
        assert len(events(caplog, "schedule.period_lost")) == 1
    name = "schedule.host_blocked" if until is None else "schedule.deferred"
    assert {event["blocked_by"] for event in events(caplog, name)} == {"tcgdex"}
