"""The `cmt run` scheduling loop (ADR-0006): a plain in-process loop, standard library only.

The main thread only plans and submits; runs execute in a `ThreadPoolExecutor` with
`max_concurrent_runs` workers, and every write already takes the in-process write
lock. The loop never sleeps for a precomputed duration: it wakes at least every
60 s and recomputes from the UTC wall clock, so a clock jump after NTP sync is
picked up within a minute. Built-in job: `metrics_snapshot` every 15 minutes.

Maintenance jobs (the backup) follow the periods of ADR-0010 section 3: a period runs from
a due time minus jitter to the next one, and takes at most 4 attempts, counted in
`schedule_state` so that a restart cannot reset them.
"""

from __future__ import annotations

import logging
import random as random_module
import sqlite3
import threading
from collections.abc import Callable, Iterable
from concurrent.futures import Future, ThreadPoolExecutor
from concurrent.futures import wait as wait_futures
from contextvars import copy_context
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Protocol

from sqlalchemy.exc import SQLAlchemyError

from card_market_tracker.infrastructure import metrics
from card_market_tracker.infrastructure.db.write_lock import StorageLockError
from card_market_tracker.infrastructure.logging import ErrorCategory, new_run_id
from card_market_tracker.infrastructure.sources.config import Schedule
from card_market_tracker.infrastructure.sources.framework import HealthStore, log_system_events
from card_market_tracker.infrastructure.sources.health import (
    SourceHealth,
    Transition,
    record_outcome,
)
from card_market_tracker.infrastructure.sources.outcomes import RunOutcome

log = logging.getLogger(__name__)

ANCHOR = datetime(2026, 1, 1, tzinfo=UTC)  # interval due times survive restarts
WAKE_SECONDS = 60.0
MISSED_RUN_DELAY = timedelta(seconds=60)
METRICS_EVERY = timedelta(minutes=15)
CLOCK_JUMP = timedelta(seconds=WAKE_SECONDS)  # a backward step larger than this re-plans
MAX_ATTEMPTS = 4  # per period: the first and at most 3 resumes (ADR-0010 section 3)
RESUME_AFTER = tuple(timedelta(minutes=minutes) for minutes in (10, 30, 90))
RESUME_SPREAD = timedelta(seconds=60)
MAINTENANCE_DELAY = timedelta(minutes=15)  # after start-up: the source catch-ups go first


def due_at_or_before(schedule: Schedule, now: datetime) -> datetime:
    """The latest due time not after `now`."""
    if schedule.kind == "daily":
        assert schedule.at is not None
        hour, minute = map(int, schedule.at.split(":"))
        today = now.astimezone(UTC).replace(hour=hour, minute=minute, second=0, microsecond=0)
        return today if today <= now else today - timedelta(days=1)
    assert schedule.every_seconds is not None
    every = timedelta(seconds=schedule.every_seconds)
    return ANCHOR + every * ((now - ANCHOR) // every)


def due_after(schedule: Schedule, moment: datetime) -> datetime:
    """The earliest due time strictly after `moment`."""
    latest = due_at_or_before(schedule, moment)
    if schedule.kind == "daily":
        return latest + timedelta(days=1)
    assert schedule.every_seconds is not None
    return latest + timedelta(seconds=schedule.every_seconds)


def _done(due: datetime, last_started: datetime | None, jitter: timedelta) -> bool:
    """ADR-0006: a due time counts as done if a run started at or after `due - jitter`."""
    return last_started is not None and last_started >= due - jitter


@dataclass(frozen=True)
class Job:
    """One enabled schedule. `run(run_id, stop_event)` makes one run through the Runner."""

    source_id: str
    schedule: Schedule
    run: Callable[[str, threading.Event], object]


@dataclass(frozen=True)
class MaintenanceJob:
    """A scheduled job that is not a source (ADR-0010 section 5): no health, no requests.

    `run(run_id, now)` returns True when it failed in a way worth another attempt.
    `completed_since(moment, now)` is the job's own proof that the work was done.
    `not_started(error)` reports an attempt that could not be counted, so it did not run."""

    job_id: str
    schedule: Schedule
    run: Callable[[str, datetime], bool]
    completed_since: Callable[[datetime, datetime], bool]
    not_started: Callable[[Exception], None]

    @property
    def jitter(self) -> timedelta:
        return timedelta(seconds=self.schedule.jitter_seconds)

    def period(self, now: datetime) -> datetime:
        """The due time whose period holds `now`: it starts at the due time minus jitter."""
        return due_at_or_before(self.schedule, now + self.jitter)


@dataclass(frozen=True)
class ScheduleState:
    """The `schedule_state` row of a job: the attempts of its latest period."""

    period_due_at: datetime
    attempts: int
    last_attempt_at: datetime
    closed_at: datetime | None = None


class ScheduleStore(Protocol):
    def get(self, job_id: str) -> ScheduleState | None: ...

    def start_attempt(self, job_id: str, due: datetime, now: datetime) -> ScheduleState: ...

    def close(self, job_id: str, due: datetime, now: datetime) -> None: ...


def record_interrupted(store: HealthStore, sources: Iterable[str], now: datetime) -> None:
    """A run that started and never finished (crash, OOM kill, power loss) is recorded as
    `FAILED` / `INTERNAL_ERROR`, reason `interrupted`. It is not rerun before its next due
    time, so a run that kills the process is retried once per period, not in a loop."""
    for source in sources:
        health = store.get(source)
        started, finished = health.last_started_at, health.last_finished_at
        if started is None or (finished is not None and finished >= started):
            continue

        def change(current: SourceHealth) -> Transition:
            return record_outcome(current, RunOutcome.FAILED, ErrorCategory.INTERNAL_ERROR, now)

        _, transition = store.update(source, change)
        log.error(
            "scheduler.run.interrupted",
            extra={
                "source": source,
                "error_category": ErrorCategory.INTERNAL_ERROR,
                "reason": "interrupted",
                "last_started_at": started.isoformat(),
            },
        )
        log_system_events(transition.events, transition.health, new_run_id())


class Scheduler:
    def __init__(
        self,
        jobs: Iterable[Job],
        *,
        health: Callable[[str], SourceHealth],
        max_concurrent_runs: int,
        stop_event: threading.Event,
        clock: Callable[[], datetime],
        wait: Callable[[float], object] | None = None,
        random: random_module.Random | None = None,
        maintenance: Iterable[MaintenanceJob] = (),
        schedule_state: ScheduleStore | None = None,
    ) -> None:
        self._jobs = {job.source_id: job for job in jobs}
        self._maintenance = {job.job_id: job for job in maintenance}
        if self._maintenance and schedule_state is None:
            raise ValueError("maintenance jobs need a schedule_state store")
        self._state = schedule_state
        self._resumes: dict[str, datetime] = {}  # planned by a worker, read by the loop
        # (period, attempts) seen by this process: the limit also holds if nothing can be stored.
        self._attempts: dict[str, tuple[datetime, int]] = {}
        self._health, self._stop, self._clock = health, stop_event, clock
        self._wait = wait or stop_event.wait
        self._random = random or random_module.Random()
        self._pool = ThreadPoolExecutor(max_concurrent_runs, thread_name_prefix="cmt-run")
        self._futures: set[Future[None]] = set()
        self._running: dict[str, str] = {}  # source or maintenance job -> run_id
        self._last_started: dict[str, datetime | None] = {}
        self._plans: dict[str, datetime] = {}
        self._lock = threading.Lock()

    # Planning ---------------------------------------------------------------------------

    def _offset(self, low: timedelta, high: timedelta) -> timedelta:
        seconds = self._random.uniform(low.total_seconds(), high.total_seconds())
        return timedelta(seconds=seconds)

    def _next_plan(self, job: Job, now: datetime) -> datetime:
        """The next due time that is not done, plus a fresh offset in `[-jitter, +jitter]`;
        at once if that time has already passed."""
        jitter = timedelta(seconds=job.schedule.jitter_seconds)
        due = due_after(job.schedule, now)
        while _done(due, self._last_started.get(job.source_id), jitter):
            due = due_after(job.schedule, due)
        return max(due + self._offset(-jitter, jitter), now)

    def _first_plan(self, job: Job, now: datetime) -> datetime:
        last = self._health(job.source_id).last_started_at
        self._last_started[job.source_id] = last
        jitter = timedelta(seconds=job.schedule.jitter_seconds)
        if last is None:  # first start: the next due time
            return self._next_plan(job, now)
        if _done(due_at_or_before(job.schedule, now), last, jitter):
            return self._next_plan(job, now)
        # Missed runs collapse into one, 60 s after start-up plus `[0, +jitter]`.
        return now + MISSED_RUN_DELAY + self._offset(timedelta(0), jitter)

    def plans(self) -> dict[str, datetime]:
        return dict(self._plans)

    def idle(self) -> bool:
        """No run in progress."""
        with self._lock:
            return not self._running

    # Loop -------------------------------------------------------------------------------

    def run(self) -> None:
        """Plan every job, then loop until the stop event is set."""
        now = self._clock()
        for job in self._jobs.values():
            self._plans[job.source_id] = self._first_plan(job, now)
            log.info(
                "schedule.planned",
                extra={"source": job.source_id, "run_at": self._plans[job.source_id].isoformat()},
            )
        for job_id, maintenance in self._maintenance.items():
            self._plan_maintenance(job_id, self._first_maintenance_plan(maintenance, now))
        next_metrics = now + METRICS_EVERY
        previous = now
        while not self._stop.is_set():
            now = self._clock()
            if now < previous - CLOCK_JUMP:
                next_metrics = self._clock_went_back(previous, now)
            previous = now
            with self._lock:
                resumes, self._resumes = self._resumes, {}
            for job_id, resume_at in resumes.items():
                # Never later than the longest spacing: the clock may have been corrected since.
                latest = now + RESUME_AFTER[-1] + RESUME_SPREAD
                self._plan_maintenance(job_id, min(resume_at, latest))
            for source, planned in sorted(self._plans.items()):
                if planned > now:
                    continue
                if source in self._maintenance:
                    self._maintenance_due(self._maintenance[source], now)
                else:
                    self._due(self._jobs[source], now)
            if now >= next_metrics:
                log.info("metrics_snapshot", extra={"metrics": metrics.snapshot()})
                while next_metrics <= now:
                    next_metrics += METRICS_EVERY
            wake = min([*self._plans.values(), next_metrics])
            self._wait(min(max((wake - now).total_seconds(), 0.0), WAKE_SECONDS))

    def _clock_went_back(self, previous: datetime, now: datetime) -> datetime:
        """A clock that booted ahead and was corrected backwards (NTP): plans and start
        times made on the wrong clock would delay runs by the jump, so plan again from
        now. A forward jump needs nothing: overdue plans simply start."""
        log.warning(
            "scheduler.clock_jumped_back",
            extra={"from": previous.isoformat(), "to": now.isoformat()},
        )
        for source, job in self._jobs.items():
            last = self._last_started.get(source)
            if last is not None and last > now:
                self._last_started[source] = now
            with self._lock:
                running = source in self._running
            if not running:
                self._plans[source] = self._next_plan(job, now)
        with self._lock:
            self._resumes.clear()  # planned on the wrong clock
        for job_id, maintenance in self._maintenance.items():
            self._plan_maintenance(job_id, self._first_maintenance_plan(maintenance, now))
        return now + METRICS_EVERY

    def _due(self, job: Job, now: datetime) -> None:
        source = job.source_id
        with self._lock:
            running = self._running.get(source)
        if running is not None:  # the same source never runs twice at once
            log.warning("schedule.skipped_overlap", extra={"source": source, "run_id": running})
            self._plans[source] = self._next_plan(job, now)
            return
        allowed = self._health(source).next_allowed_at
        if allowed is not None and allowed > now:  # a long `Retry-After` (ADR-0005)
            log.info(
                "schedule.deferred",
                extra={"source": source, "next_allowed_at": allowed.isoformat()},
            )
            self._plans[source] = allowed
            return
        run_id = new_run_id()
        with self._lock:
            self._running[source] = run_id
        self._last_started[source] = now
        self._plans[source] = self._next_plan(job, now)
        log.info(
            "schedule.run.submitted",
            extra={
                "source": source,
                "run_id": run_id,
                "next_run_at": self._plans[source].isoformat(),
            },
        )
        self._submit(self._execute, job, run_id)

    def _submit[J](self, execute: Callable[[J, str], None], job: J, run_id: str) -> None:
        # The worker logs under the run_id that `new_run_id` has just set here.
        future = self._pool.submit(copy_context().run, execute, job, run_id)
        with self._lock:
            self._futures.add(future)
        future.add_done_callback(self._forget)

    def _forget(self, future: Future[None]) -> None:
        with self._lock:
            self._futures.discard(future)

    def _execute(self, job: Job, run_id: str) -> None:
        try:
            job.run(run_id, self._stop)
        except Exception as error:  # the Runner never raises; this guards the wiring
            self._log_crash(job.source_id, run_id, error)
        finally:
            with self._lock:
                self._running.pop(job.source_id, None)

    def _log_crash(self, source: str, run_id: str, error: Exception) -> None:
        log.error(
            "schedule.run.crashed",
            extra={
                "source": source,
                "run_id": run_id,
                "error_category": ErrorCategory.INTERNAL_ERROR,
                "error": str(error),
            },
        )

    # Maintenance jobs (ADR-0010 sections 3 to 5) ----------------------------------------

    def _plan_maintenance(self, job_id: str, run_at: datetime) -> None:
        self._plans[job_id] = run_at
        log.info("schedule.planned", extra={"job": job_id, "run_at": run_at.isoformat()})

    def _plan_after(self, job: MaintenanceJob, due: datetime, now: datetime) -> datetime:
        """The planned time of the period after `due`, with a fresh offset."""
        offset = self._offset(-job.jitter, job.jitter)
        return max(due_after(job.schedule, due) + offset, now)

    def _stored(self, job: MaintenanceJob) -> ScheduleState | None:
        """The stored state; None if it cannot be read: the attempt then reports the failure,
        and the loop, which also runs the sources, goes on."""
        assert self._state is not None
        try:
            return self._state.get(job.job_id)
        except (sqlite3.Error, SQLAlchemyError) as error:
            self._log_state_failed(job, error)
            return None

    def _period_done(self, job: MaintenanceJob, due: datetime, now: datetime) -> bool:
        """The work is there, or the period is closed: a restart does not open it again."""
        state = self._stored(job)
        closed = (
            state is not None
            and state.period_due_at == due
            and (state.closed_at is not None or state.attempts >= MAX_ATTEMPTS)
        )
        return closed or job.completed_since(due - job.jitter, now)

    def _first_maintenance_plan(self, job: MaintenanceJob, now: datetime) -> datetime:
        """15 minutes after start-up if the latest due time is not done, whatever the day, or
        if an attempt of the period in progress was cut short; else the planned time."""
        latest, current = due_at_or_before(job.schedule, now), job.period(now)
        state = self._stored(job)
        started = state is not None and state.period_due_at == current
        current_done = self._period_done(job, current, now)
        if not self._period_done(job, latest, now) or (started and not current_done):
            return now + MAINTENANCE_DELAY
        if current_done:
            return self._plan_after(job, current, now)
        return max(current + self._offset(-job.jitter, job.jitter), now)  # it has just begun

    def _maintenance_due(self, job: MaintenanceJob, now: datetime) -> None:
        due = job.period(now)
        with self._lock:
            running = self._running.get(job.job_id)
        self._plans[job.job_id] = self._plan_after(job, due, now)
        if running is not None:
            log.warning("schedule.skipped_overlap", extra={"job": job.job_id, "run_id": running})
            return
        if self._period_done(job, due, now):  # e.g. `cmt backup create` ran meanwhile
            return
        run_id = new_run_id()
        with self._lock:
            self._running[job.job_id] = run_id
        log.info("schedule.run.submitted", extra={"job": job.job_id, "run_id": run_id})
        self._submit(self._attempt, job, run_id)

    def _attempt(self, job: MaintenanceJob, run_id: str) -> None:
        """One attempt, in a worker: count it, run it, then close its period or plan a resume."""
        assert self._state is not None
        try:
            if self._stop.is_set():
                return
            now = self._clock()
            due = job.period(now)
            before = self._stored(job)
            known_due, known = self._attempts.get(job.job_id, (due, 0))
            attempts = known + 1 if known_due == due else 1
            try:
                attempts = self._state.start_attempt(job.job_id, due, now).attempts
            except (StorageLockError, sqlite3.Error, SQLAlchemyError) as error:
                # Not counted, so not run: a crash loop could repeat it without limit.
                job.not_started(error)
                resumable = True
            else:
                if before is not None and before.period_due_at < due and before.closed_at is None:
                    self._log_if_lost(job, before.period_due_at, now)
                resumable = self._run_maintenance(job, run_id, now)
            self._attempts[job.job_id] = (due, attempts)
            end = self._clock()
            if resumable and attempts < MAX_ATTEMPTS:
                spread = self._offset(timedelta(0), RESUME_SPREAD)
                resume_at = end + RESUME_AFTER[attempts - 1] + spread
                if job.period(resume_at) == due:
                    with self._lock:
                        self._resumes[job.job_id] = resume_at
                    return
            self._log_if_lost(job, due, end)
            try:
                self._state.close(job.job_id, due, end)
            except (StorageLockError, sqlite3.Error, SQLAlchemyError) as error:
                self._log_state_failed(job, error)  # at worst, a restart tries again
        finally:
            with self._lock:
                self._running.pop(job.job_id, None)

    def _run_maintenance(self, job: MaintenanceJob, run_id: str, now: datetime) -> bool:
        try:
            return job.run(run_id, now)
        except Exception as error:  # the job reports its own failures; this guards the wiring
            self._log_crash(job.job_id, run_id, error)
            return False

    def _log_state_failed(self, job: MaintenanceJob, error: Exception) -> None:
        log.error(
            "schedule.state_failed",
            extra={
                "job": job.job_id,
                "error_category": ErrorCategory.STORAGE_ERROR,
                "error": str(error),
            },
        )

    def _log_if_lost(self, job: MaintenanceJob, due: datetime, now: datetime) -> None:
        if not job.completed_since(due - job.jitter, now):
            log.warning(
                "schedule.period_lost",
                extra={"job": job.job_id, "period_due_at": due.isoformat()},
            )

    def close(self, grace_seconds: float) -> bool:
        """Stop taking runs and wait up to `grace_seconds` for the running ones.
        True when every run finished in time."""
        self._stop.set()
        with self._lock:
            pending = set(self._futures)
        self._pool.shutdown(wait=False, cancel_futures=True)
        # `wait` never counts a cancelled queued run as done: it would use up the whole grace.
        running = {future for future in pending if not future.cancelled()}
        _, not_done = wait_futures(running, timeout=grace_seconds)
        return not not_done
