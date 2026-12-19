"""INC-02-07: the `cmt run` scheduling loop (ADR-0006, AC-11), on a fake clock. Periods,
attempts and resumes (ADR-0010 section 3): `test_maintenance_job.py`.

The fake `wait` advances the clock instead of sleeping, and stops the loop at a
chosen time; runs execute on the real thread pool.
"""

from __future__ import annotations

import logging
import random
import sqlite3
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from card_market_tracker.infrastructure import metrics
from card_market_tracker.infrastructure.db.write_lock import write_lock
from card_market_tracker.infrastructure.logging import ErrorCategory
from card_market_tracker.infrastructure.sources.config import Schedule
from card_market_tracker.infrastructure.sources.health import (
    HealthState,
    SourceHealth,
    Transition,
    host_hold,
)
from card_market_tracker.infrastructure.sources.scheduler import (
    Ended,
    Scheduler,
    ScheduleState,
    due_after,
    due_at_or_before,
    record_interrupted,
)
from card_market_tracker.infrastructure.sources.scheduler import Job as SchedulerJob

START = datetime(2026, 12, 13, 10, 0, tzinfo=UTC)
DAILY = Schedule(kind="daily", at="04:00", jitter_seconds=900, enabled=True)
NO_JITTER = Schedule(kind="daily", at="04:00", jitter_seconds=0, enabled=True)
EVERY_20 = Schedule(kind="interval", every_seconds=1200, jitter_seconds=300, enabled=True)


class FakeTime:
    """With `sync`, each wait first lets the runs in progress finish (real time), so a run
    that returns at once is never still "running" when the fake clock jumps ahead."""

    def __init__(
        self, stop: threading.Event, until: datetime, start: datetime = START, sync: bool = True
    ) -> None:
        self.now, self.stop, self.until, self.sync = start, stop, until, sync
        self.waits: list[float] = []
        self.sched: Scheduler | None = None

    def clock(self) -> datetime:
        return self.now

    def wait(self, seconds: float) -> bool:
        self.waits.append(seconds)
        deadline = time.monotonic() + 2
        while self.sync and self.sched and not self.sched.idle() and time.monotonic() < deadline:
            time.sleep(0.001)
        self.now += timedelta(seconds=max(seconds, 1.0))
        if self.now >= self.until:
            self.stop.set()
        return self.stop.is_set()


@dataclass(frozen=True)
class Job:
    """A source job reduced to what these tests need: every run that returns succeeds."""

    source_id: str
    schedule: Schedule
    run: Callable[[str, threading.Event], object]


class MemoryState:
    def __init__(self) -> None:
        self.rows: dict[str, ScheduleState] = {}

    def get(self, job_id: str) -> ScheduleState | None:
        return self.rows.get(job_id)

    def start_attempt(self, job_id: str, due: datetime, now: datetime) -> ScheduleState:
        row = self.rows.get(job_id)
        attempts = row.attempts + 1 if row is not None and row.period_due_at == due else 1
        self.rows[job_id] = ScheduleState(due, attempts, now)
        return self.rows[job_id]

    def close(self, job_id: str, due: datetime, now: datetime) -> None:
        row = self.rows[job_id]
        self.rows[job_id] = ScheduleState(due, row.attempts, row.last_attempt_at, now)


def scheduler(
    jobs: list[Job],
    fake: FakeTime,
    health: dict[str, SourceHealth] | None = None,
    workers: int = 2,
    seed: int = 1,
) -> Scheduler:
    """`last_started_at` of `health` stands for the last success too."""
    states = health or {}
    success = {source: state.last_started_at for source, state in states.items()}

    def build(job: Job) -> SchedulerJob:
        source, jitter = job.source_id, timedelta(seconds=job.schedule.jitter_seconds)

        def run(run_id: str, stop: threading.Event, count: Callable[[], None]) -> Ended:
            count()
            job.run(run_id, stop)
            success[source] = fake.now
            return Ended.CLOSED

        def missing(due: datetime, _now: datetime) -> list[str]:
            last = success.get(source)
            return [] if last is not None and last >= due - jitter else [source]

        return SchedulerJob(
            source,
            job.schedule,
            run,
            missing,
            waits_first=lambda _now: success.get(source) is None,
            hold=lambda now: host_hold([states.get(source, SourceHealth(source))], now),
        )

    fake.sched = Scheduler(
        [build(job) for job in jobs],
        state=MemoryState(),
        max_concurrent_runs=workers,
        stop_event=fake.stop,
        clock=fake.clock,
        wait=fake.wait,
        random=random.Random(seed),
    )
    return fake.sched


def recorder(starts: list[datetime], fake: FakeTime) -> Callable[[str, threading.Event], None]:
    def run(_run_id: str, _stop: threading.Event) -> None:
        starts.append(fake.now)

    return run


def events(caplog: pytest.LogCaptureFixture, name: str) -> list[dict[str, Any]]:
    return [vars(r) for r in caplog.records if r.getMessage() == name]


def test_due_times() -> None:
    assert due_at_or_before(DAILY, START) == datetime(2026, 12, 13, 4, 0, tzinfo=UTC)
    assert due_after(DAILY, START) == datetime(2026, 12, 14, 4, 0, tzinfo=UTC)
    assert due_at_or_before(DAILY, datetime(2026, 12, 13, 3, 59, tzinfo=UTC)).day == 12
    # Interval due times are anchored at 2026-01-01 00:00 UTC, so they survive restarts.
    assert due_at_or_before(EVERY_20, START + timedelta(minutes=7)) == START
    assert due_after(EVERY_20, START) == START + timedelta(minutes=20)


def test_scheduler_jitter_within_bounds() -> None:
    stop = threading.Event()
    fake = FakeTime(stop, until=START + timedelta(days=30))
    starts: list[datetime] = []
    scheduler([Job("tcgdex", DAILY, recorder(starts, fake))], fake, seed=7).run()
    assert len(starts) == 30  # one run a day, never two
    offsets = [(s - s.replace(hour=4, minute=0, second=0, microsecond=0)) for s in starts]
    # Each start is its due time plus an offset within ±15 min (to the 1 s fake tick).
    assert all(
        timedelta(minutes=-15) <= o <= timedelta(minutes=15, seconds=1)
        for o in offsets
        if o < timedelta(hours=12)
    ) and all(o >= timedelta(hours=23, minutes=45) for o in offsets if o >= timedelta(hours=12))
    assert len({round(o.total_seconds()) for o in offsets}) > 20  # drawn fresh each time
    assert max(fake.waits) <= 60.0  # the loop never sleeps longer than a minute


def test_clock_jumping_back_replans_from_the_corrected_time(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A clock that booted a day ahead, then NTP corrects it: the plan made on the wrong
    clock (two days out in real time) is replaced by the next real due time."""
    stop = threading.Event()
    ahead = START + timedelta(days=1)
    fake = FakeTime(stop, until=START + timedelta(days=2), start=ahead)
    starts: list[datetime] = []
    sched = scheduler([Job("tcgdex", NO_JITTER, recorder(starts, fake))], fake)
    corrected = [False]
    real_wait = fake.wait

    def wait(seconds: float) -> bool:
        if not corrected[0]:
            corrected[0] = True
            fake.now = START  # NTP sync: back by one day
        return real_wait(seconds)

    sched._wait = wait
    sched.run()
    assert events(caplog, "scheduler.clock_jumped_back")
    assert starts and starts[0] == datetime(2026, 12, 14, 4, 0, tzinfo=UTC)


def test_first_start_waits_for_the_next_due_time() -> None:
    stop = threading.Event()
    fake = FakeTime(stop, until=START + timedelta(hours=12))
    starts: list[datetime] = []
    scheduler([Job("tcgdex", DAILY, recorder(starts, fake))], fake).run()
    assert starts == []  # 10:00 → next due 04:00 tomorrow, not now


def test_missed_runs_collapse_into_one_soon_after_start() -> None:
    stop = threading.Event()
    fake = FakeTime(stop, until=START + timedelta(hours=1))
    starts: list[datetime] = []
    last = SourceHealth("tcgdex", last_started_at=START - timedelta(days=5))
    scheduler([Job("tcgdex", DAILY, recorder(starts, fake))], fake, {"tcgdex": last}).run()
    assert len(starts) == 1
    assert timedelta(seconds=60) <= starts[0] - START <= timedelta(seconds=60 + 900 + 1)


def test_a_due_time_started_early_is_not_repeated_after_restart() -> None:
    """ADR-0010 section 3: done if it succeeded at or after `D - jitter`."""
    stop = threading.Event()
    start = datetime(2026, 12, 13, 3, 55, tzinfo=UTC)
    fake = FakeTime(stop, until=start + timedelta(hours=2), start=start)
    starts: list[datetime] = []
    early = SourceHealth("tcgdex", last_started_at=start - timedelta(minutes=5))  # 03:50
    scheduler([Job("tcgdex", DAILY, recorder(starts, fake))], fake, {"tcgdex": early}).run()
    assert starts == []


def test_deferred_source_waits_for_next_allowed_at(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO)
    stop = threading.Event()
    fake = FakeTime(stop, until=START + timedelta(hours=3))
    starts: list[datetime] = []
    allowed = START + timedelta(hours=2)
    health = {"src": SourceHealth("src", last_started_at=START, next_allowed_at=allowed)}
    scheduler([Job("src", EVERY_20, recorder(starts, fake))], fake, health).run()
    assert starts and min(starts) >= allowed
    assert events(caplog, "schedule.deferred")


def test_global_concurrency_limit() -> None:
    stop = threading.Event()
    fake = FakeTime(stop, until=START + timedelta(minutes=5), sync=False)
    gate, lock = threading.Event(), threading.Lock()
    active, peak, done = [0], [0], []

    def blocking(_run_id: str, _stop: threading.Event) -> None:
        with lock:
            active[0] += 1
            peak[0] = max(peak[0], active[0])
        gate.wait(5)
        with lock:
            active[0] -= 1
            done.append(1)

    missed = {s: SourceHealth(s, last_started_at=START - timedelta(days=1)) for s in "abc"}
    sched = scheduler([Job(s, NO_JITTER, blocking) for s in "abc"], fake, missed, workers=2)

    def wait(seconds: float) -> bool:  # stays at 5 minutes: a queued run never starts after a stop
        if fake.now < START + timedelta(minutes=5):
            fake.now += timedelta(seconds=max(seconds, 1.0))
        return stop.wait(0.005)

    sched._wait = wait
    loop = threading.Thread(target=sched.run)
    loop.start()
    deadline = time.monotonic() + 5
    while active[0] < 2 and time.monotonic() < deadline:
        time.sleep(0.01)
    time.sleep(0.1)
    assert active[0] == 2  # the third run waits for a worker
    gate.set()
    deadline = time.monotonic() + 5
    while len(done) < 3 and time.monotonic() < deadline:
        time.sleep(0.01)
    stop.set()
    loop.join(5)
    assert sched.close(5)
    assert (peak[0], len(done)) == (2, 3)


def test_same_source_never_runs_twice_at_once(caplog: pytest.LogCaptureFixture) -> None:
    stop = threading.Event()
    fake = FakeTime(stop, until=START + timedelta(hours=2), sync=False)
    release = threading.Event()
    runs: list[str] = []

    def slow(run_id: str, _stop: threading.Event) -> None:
        runs.append(run_id)
        release.wait(5)

    health = {"src": SourceHealth("src", last_started_at=START - timedelta(hours=1))}
    sched = scheduler([Job("src", EVERY_20, slow)], fake, health)
    sched.run()  # 2 fake hours pass while the first run is still busy
    release.set()
    assert sched.close(5)
    assert len(runs) == 1
    skipped = events(caplog, "schedule.skipped_overlap")
    assert skipped and {e["run_id"] for e in skipped} == {runs[0]}


def test_writes_are_serialized() -> None:
    """Two runs at once fetch in parallel but never hold the write lock together."""
    stop = threading.Event()
    fake = FakeTime(stop, until=START + timedelta(minutes=5), sync=False)
    inside, overlaps, finished = [0], [0], threading.Semaphore(0)
    guard = threading.Lock()

    def writer(_run_id: str, _stop: threading.Event) -> None:
        for _ in range(20):
            with write_lock():
                with guard:
                    inside[0] += 1
                    overlaps[0] = max(overlaps[0], inside[0])
                time.sleep(0.001)
                with guard:
                    inside[0] -= 1
        finished.release()

    missed = {s: SourceHealth(s, last_started_at=START - timedelta(days=1)) for s in "ab"}
    sched = scheduler([Job(s, NO_JITTER, writer) for s in "ab"], fake, missed)
    sched.run()
    assert sched.close(10)
    assert finished.acquire(timeout=1) and finished.acquire(timeout=1)
    assert overlaps[0] == 1


def test_stop_event_reaches_a_running_run_and_close_waits() -> None:
    stop = threading.Event()
    fake = FakeTime(stop, until=START + timedelta(minutes=5), sync=False)
    saw_stop: list[bool] = []

    def run(_run_id: str, run_stop: threading.Event) -> None:
        saw_stop.append(run_stop.wait(5))  # a run waits on the shared stop event

    missed = {"src": SourceHealth("src", last_started_at=START - timedelta(days=1))}
    sched = scheduler([Job("src", DAILY, run)], fake, missed)
    sched.run()
    assert sched.close(5) and saw_stop == [True]


def test_close_reports_a_run_that_outlives_the_grace_period() -> None:
    stop = threading.Event()
    fake = FakeTime(stop, until=START + timedelta(minutes=5), sync=False)
    release = threading.Event()
    missed = {"src": SourceHealth("src", last_started_at=START - timedelta(days=1))}
    sched = scheduler([Job("src", DAILY, lambda *_: release.wait(5))], fake, missed)
    sched.run()
    assert sched.close(0.05) is False
    release.set()


def test_a_crashing_job_is_logged_and_does_not_stop_the_loop(
    caplog: pytest.LogCaptureFixture,
) -> None:
    stop = threading.Event()
    fake = FakeTime(stop, until=START + timedelta(minutes=5))

    def crash(_run_id: str, _stop: threading.Event) -> None:
        raise RuntimeError("wiring bug")

    missed = {"src": SourceHealth("src", last_started_at=START - timedelta(days=1))}
    sched = scheduler([Job("src", DAILY, crash)], fake, missed)
    sched.run()
    assert sched.close(5)
    (crashed,) = events(caplog, "schedule.run.crashed")
    assert crashed["error_category"] is ErrorCategory.INTERNAL_ERROR


def test_a_health_read_that_fails_at_start_up_does_not_end_the_loop(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The PC has no restart policy: a locked database must not leave it without a service."""
    stop = threading.Event()
    fake = FakeTime(stop, until=START + timedelta(hours=1))

    def locked(_now: datetime) -> bool:
        raise sqlite3.OperationalError("database is locked")

    job = SchedulerJob("src", DAILY, lambda *_: Ended.CLOSED, lambda *_: [], waits_first=locked)
    fake.sched = Scheduler(
        [job],
        state=MemoryState(),
        max_concurrent_runs=1,
        stop_event=stop,
        clock=fake.clock,
        wait=fake.wait,
    )
    fake.sched.run()
    assert fake.sched.close(5)
    assert events(caplog, "schedule.state_failed")


def test_metrics_snapshot_logged(caplog: pytest.LogCaptureFixture) -> None:
    """PSC-06: a `metrics_snapshot` event every 15 minutes with every §6.6 metric."""
    caplog.set_level(logging.INFO)
    metrics.CATALOG["collector_runs_total"].inc(source="snapshot-test")  # type: ignore[union-attr]
    stop = threading.Event()
    fake = FakeTime(stop, until=START + timedelta(minutes=46))
    scheduler([], fake).run()
    snapshots = events(caplog, "metrics_snapshot")
    assert len(snapshots) == 3  # at 15, 30 and 45 minutes
    for snapshot in snapshots:
        assert set(snapshot["metrics"]) == set(metrics.CATALOG)
    runs = snapshots[0]["metrics"]["collector_runs_total"]
    assert {"labels": {"source": "snapshot-test"}, "value": 1.0} in runs
    assert "count" in str(snapshots[0]["metrics"]["adapter_duration_seconds"]) or (
        snapshots[0]["metrics"]["adapter_duration_seconds"] == []
    )


class _Store:
    def __init__(self, health: SourceHealth) -> None:
        self.health = health

    def get(self, source_id: str) -> SourceHealth:
        return self.health

    def update(
        self, source_id: str, change: Callable[[SourceHealth], Transition]
    ) -> tuple[SourceHealth, Transition]:
        before = self.health
        transition = change(before)
        self.health = transition.health
        return before, transition


def test_interrupted_run_is_recorded_failed(caplog: pytest.LogCaptureFixture) -> None:
    started = START - timedelta(hours=1)
    store = _Store(SourceHealth("tcgdex", last_started_at=started, updated_at=started))
    record_interrupted(store, ["tcgdex"], START)
    assert store.health.state is HealthState.DEGRADED
    assert store.health.last_failure_category is ErrorCategory.INTERNAL_ERROR
    assert store.health.last_finished_at == START
    (logged,) = events(caplog, "scheduler.run.interrupted")
    assert logged["reason"] == "interrupted"
    record_interrupted(store, ["tcgdex"], START)  # finished now: not interrupted twice
    assert store.health.consecutive_failures == 1
