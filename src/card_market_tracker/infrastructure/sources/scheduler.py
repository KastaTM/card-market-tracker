"""The `cmt run` scheduling loop (ADR-0006): a plain in-process loop, standard library only.

The main thread only plans and submits; runs execute in a `ThreadPoolExecutor` with
`max_concurrent_runs` workers, and every write already takes the in-process write
lock. The loop never sleeps for a precomputed duration: it wakes at least every
60 s and recomputes from the UTC wall clock, so a clock jump after NTP sync is
picked up within a minute. Built-in job: `metrics_snapshot` every 15 minutes.

Every job, source or maintenance, follows the periods of ADR-0010 section 3: a period
belongs to one due time and takes at most 4 attempts, counted in `schedule_state` so
that a restart cannot reset them. It is done when the job says that nothing is missing,
or when it is closed. What differs between jobs is in `Job`.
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
from enum import StrEnum
from typing import Protocol

from sqlalchemy.exc import SQLAlchemyError

from card_market_tracker.infrastructure import metrics
from card_market_tracker.infrastructure.db.write_lock import StorageLockError
from card_market_tracker.infrastructure.logging import ErrorCategory, new_run_id
from card_market_tracker.infrastructure.sources.config import Schedule
from card_market_tracker.infrastructure.sources.framework import (
    HealthStore,
    RunReport,
    log_system_events,
)
from card_market_tracker.infrastructure.sources.health import (
    SOURCE_HOSTS,
    HostHold,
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
CLOCK_RECHECK = timedelta(minutes=10)  # a job held by an untrusted clock looks again
STORAGE_ERRORS = (StorageLockError, sqlite3.Error, SQLAlchemyError)
# A failed run worth another attempt in its period (ADR-0010 section 3).
RESUMABLE = frozenset(
    {
        ErrorCategory.NETWORK_ERROR,
        ErrorCategory.SOURCE_UNAVAILABLE,
        ErrorCategory.STORAGE_ERROR,
        ErrorCategory.INTERNAL_ERROR,
        ErrorCategory.BUDGET_EXCEEDED,
    }
)


def due_at_or_before(schedule: Schedule, now: datetime) -> datetime:
    """The latest due time not after `now`."""
    if schedule.kind == "daily":
        today = _daily_due(schedule, now)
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


def _daily_due(schedule: Schedule, now: datetime) -> datetime:
    """The due time of a daily schedule on the UTC day of `now`."""
    assert schedule.at is not None
    hour, minute = map(int, schedule.at.split(":"))
    return now.astimezone(UTC).replace(hour=hour, minute=minute, second=0, microsecond=0)


class Ended(StrEnum):
    """How an attempt ended, for the period it belongs to."""

    CLOSED = "closed"  # done, or not worth another attempt
    RESUMABLE = "resumable"
    HELD = "held"  # refused by the host gate after the scheduler's own check: look again
    SKIPPED = "skipped"  # the source is DISABLED: not an attempt


def ended(report: RunReport, counted: bool) -> Ended:
    """What a source run means for its period (ADR-0010 section 3)."""
    if report.outcome is RunOutcome.SKIPPED_DISABLED:
        return Ended.SKIPPED
    if report.outcome is RunOutcome.ABORTED_SHUTDOWN:
        return Ended.RESUMABLE
    refused = report.category in (ErrorCategory.ACCESS_BLOCKED, ErrorCategory.RATE_LIMITED)
    if report.outcome is RunOutcome.FAILED and refused and not counted:
        return Ended.HELD
    if report.outcome is RunOutcome.FAILED and report.category in RESUMABLE:
        return Ended.RESUMABLE
    return Ended.CLOSED


def _never(_now: datetime) -> bool:
    return False


def _no_hold(_now: datetime) -> HostHold | None:
    return None


@dataclass(frozen=True)
class Job:
    """One enabled schedule: a source, or a maintenance job (no health, no requests).

    - `run(run_id, stop_event, count)` makes one attempt. It calls `count()` when the attempt
      starts, after any gate and before any work; an attempt that cannot be counted must not
      do its work.
    - `missing(due, now)` names what the period of `due` still lacks; empty means done.
    - `start_delay` and `start_spread`: a missed or interrupted period runs this long after
      start-up, plus `U[0, start_spread]`.
    - `latest_start`: set for a job whose period is the UTC day of its due time (the market):
      how long after midnight an attempt may still start. Otherwise a period runs from a
      due time minus jitter to the next one.
    - `waits_first(now)`: nothing to catch up, e.g. a source that never ran.
    - `hold(now)`: the block or deferral of the source's host.
    - `clock_behind(now)`: the wall clock cannot be trusted to date this job's work.
    """

    job_id: str
    schedule: Schedule
    run: Callable[[str, threading.Event, Callable[[], None]], Ended]
    missing: Callable[[datetime, datetime], list[str]]
    start_delay: timedelta = MISSED_RUN_DELAY
    start_spread: timedelta | None = None  # None: the schedule's jitter
    latest_start: timedelta | None = None
    waits_first: Callable[[datetime], bool] = _never
    hold: Callable[[datetime], HostHold | None] = _no_hold
    clock_behind: Callable[[datetime], bool] = _never

    @property
    def jitter(self) -> timedelta:
        return timedelta(seconds=self.schedule.jitter_seconds)

    def period(self, now: datetime) -> datetime:
        """The due time whose period holds `now`."""
        if self.latest_start is not None:
            return _daily_due(self.schedule, now)
        return due_at_or_before(self.schedule, now + self.jitter)

    def keeps_day(self, due: datetime, moment: datetime) -> bool:
        """False only for a UTC-day job whose day would be lost by starting at `moment`."""
        return self.latest_start is None or self.may_start(due, moment)

    def may_start(self, due: datetime, moment: datetime) -> bool:
        """An attempt for `due` may start at `moment`, as far as the end of its period goes."""
        if self.period(moment) != due:
            return False
        if self.latest_start is None:
            return True
        midnight = due.replace(hour=0, minute=0)
        return moment <= midnight + self.latest_start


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
    `FAILED` / `INTERNAL_ERROR`, reason `interrupted`. The scheduler resumes it within the
    attempt limit of its period, so a run that kills the process cannot loop."""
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
        state: ScheduleStore,
        max_concurrent_runs: int,
        stop_event: threading.Event,
        clock: Callable[[], datetime],
        wait: Callable[[float], object] | None = None,
        random: random_module.Random | None = None,
    ) -> None:
        self._jobs = {job.job_id: job for job in jobs}
        self._state, self._stop, self._clock = state, stop_event, clock
        self._wait = wait or stop_event.wait
        self._random = random or random_module.Random()
        self._pool = ThreadPoolExecutor(max_concurrent_runs, thread_name_prefix="cmt-run")
        self._futures: set[Future[None]] = set()
        self._running: dict[str, str] = {}  # job -> run_id
        self._plans: dict[str, datetime] = {}
        self._planned_due: dict[str, datetime] = {}  # the period each plan is for
        self._resumes: dict[str, datetime] = {}  # planned by a worker, read by the loop
        # (period, attempts) seen by this process: the limit also holds if nothing can be stored.
        self._attempts: dict[str, tuple[datetime, int]] = {}
        self._lock = threading.Lock()

    # Planning ---------------------------------------------------------------------------

    def _offset(self, low: timedelta, high: timedelta) -> timedelta:
        seconds = self._random.uniform(low.total_seconds(), high.total_seconds())
        return timedelta(seconds=seconds)

    def _plan(self, job: Job, run_at: datetime) -> None:
        self._plans[job.job_id] = run_at
        self._planned_due[job.job_id] = job.period(run_at)
        log.info("schedule.planned", extra={"job": job.job_id, "run_at": run_at.isoformat()})

    def _planned_time(self, job: Job, due: datetime, now: datetime) -> datetime:
        """`due` plus a fresh offset in `[-jitter, +jitter]`; at once if that has passed."""
        return max(due + self._offset(-job.jitter, job.jitter), now)

    def _plan_after(self, job: Job, due: datetime, now: datetime) -> None:
        """Plan the next period after that of `due`."""
        self._plan(job, self._planned_time(job, due_after(job.schedule, due), now))

    def _first_plan(self, job: Job, now: datetime) -> None:
        """At start-up, and after the clock was corrected backwards."""
        try:
            waits = job.waits_first(now)
        except STORAGE_ERRORS as error:
            self._log_state_failed(job, error)
            waits = False
        if waits:
            self._plan_after(job, due_at_or_before(job.schedule, now), now)
            return
        due = job.period(now)
        done = self._done(job, due, now)
        # The latest due time may be one period behind, when `now` is in the jitter window.
        latest = due if job.latest_start is not None else due_at_or_before(job.schedule, now)
        missed = latest <= now and not self._done(job, latest, now)
        state = self._stored(job)
        cut_short = state is not None and state.period_due_at == due and not done
        if missed or cut_short:
            spread = job.jitter if job.start_spread is None else job.start_spread
            run_at = now + job.start_delay
            if job.keeps_day(due, run_at):
                later = run_at + self._offset(timedelta(0), spread)
                self._plan(job, later if job.keeps_day(due, later) else run_at)
                return
            self._log_lost(job, due, now)
            self._plan_after(job, due, now)
        elif done:
            self._plan_after(job, due, now)
        else:
            self._plan(job, self._planned_time(job, due, now))

    def _stored(self, job: Job) -> ScheduleState | None:
        """The stored state; None if it cannot be read: the attempt then reports the failure,
        and the loop, which also runs the other jobs, goes on."""
        try:
            return self._state.get(job.job_id)
        except STORAGE_ERRORS as error:
            self._log_state_failed(job, error)
            return None

    def _missing(self, job: Job, due: datetime, now: datetime) -> list[str]:
        """What the period lacks; everything, if that cannot be read."""
        try:
            return job.missing(due, now)
        except STORAGE_ERRORS as error:
            self._log_state_failed(job, error)
            return [job.job_id]

    def _done(self, job: Job, due: datetime, now: datetime) -> bool:
        """The work is there, or the period is closed: a restart does not open it again."""
        state = self._stored(job)
        closed = (
            state is not None
            and state.period_due_at == due
            and (state.closed_at is not None or state.attempts >= MAX_ATTEMPTS)
        )
        return closed or not self._missing(job, due, now)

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
            self._first_plan(job, now)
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
                self._plan(self._jobs[job_id], min(resume_at, latest))
            for job_id, planned in sorted(self._plans.items()):
                if planned <= now:
                    self._due(self._jobs[job_id], now)
            if now >= next_metrics:
                log.info("metrics_snapshot", extra={"metrics": metrics.snapshot()})
                while next_metrics <= now:
                    next_metrics += METRICS_EVERY
            wake = min([*self._plans.values(), next_metrics])
            self._wait(min(max((wake - now).total_seconds(), 0.0), WAKE_SECONDS))

    def _clock_went_back(self, previous: datetime, now: datetime) -> datetime:
        """A clock that booted ahead and was corrected backwards (NTP): plans made on the
        wrong clock would delay runs by the jump, so plan again from now. A forward jump
        needs nothing: overdue plans simply start."""
        log.warning(
            "scheduler.clock_jumped_back",
            extra={"from": previous.isoformat(), "to": now.isoformat()},
        )
        with self._lock:
            self._resumes.clear()
        for job in self._jobs.values():
            self._first_plan(job, now)
        return now + METRICS_EVERY

    def _due(self, job: Job, now: datetime) -> None:
        due = job.period(now)
        planned_for = self._planned_due[job.job_id]
        if planned_for < due:  # the planned period ended while the PC slept
            self._log_skipped_period(job, planned_for, now)
        if now < due - job.jitter:  # a UTC-day period whose window has not opened yet
            self._plan(job, self._planned_time(job, due, now))
            return
        with self._lock:
            running = self._running.get(job.job_id)
        if running is not None:  # the same job never runs twice at once
            log.warning("schedule.skipped_overlap", extra={"job": job.job_id, "run_id": running})
            self._plan_after(job, due, now)
            return
        if self._done(job, due, now):  # e.g. a manual run or backup did the work meanwhile
            self._plan_after(job, due, now)
            return
        if not job.may_start(due, now):
            self._log_lost(job, due, now)
            self._plan_after(job, due, now)
            return
        if self._held(job, due, now):
            return
        run_id = new_run_id()
        with self._lock:
            self._running[job.job_id] = run_id
        self._plan_after(job, due, now)
        log.info("schedule.run.submitted", extra={"job": job.job_id, "run_id": run_id})
        # The worker logs under the run_id that `new_run_id` has just set here.
        future = self._pool.submit(copy_context().run, self._attempt, job, run_id, due)
        with self._lock:
            self._futures.add(future)
        future.add_done_callback(self._forget)

    def _held(self, job: Job, due: datetime, now: datetime) -> bool:
        """Hold the job back for its host or the clock, and plan when to look again. None of
        this is an attempt (ADR-0010 section 1)."""
        if job.clock_behind(now):
            log.error(
                "market.clock_blocked",
                extra={"job": job.job_id, "error_category": ErrorCategory.STORAGE_ERROR},
            )
            self._plan_at_or_after(job, due, now + CLOCK_RECHECK, now)
            return True
        try:
            hold = job.hold(now)
        except STORAGE_ERRORS as error:  # the run's own gate reads it again, and fails
            self._log_state_failed(job, error)
            return False
        if hold is None:
            return False
        extra: dict[str, object] = {
            "job": job.job_id,
            "host": SOURCE_HOSTS.get(job.job_id),
            "blocked_by": hold.blocked_by,
        }
        if hold.until is None:
            log.warning("schedule.host_blocked", extra=extra)
            self._log_lost(job, due, now)
            self._plan_after(job, due, now)
        else:
            extra["next_allowed_at"] = hold.until.isoformat()
            log.info("schedule.deferred", extra=extra)
            self._plan_at_or_after(job, due, hold.until, now)
        return True

    def _plan_at_or_after(self, job: Job, due: datetime, moment: datetime, now: datetime) -> None:
        """Plan at `moment`; a UTC-day job that cannot start then loses the day."""
        if not job.may_start(due, moment):
            self._log_lost(job, due, now)
        if job.keeps_day(due, moment):
            self._plan(job, moment)
        else:
            self._plan_after(job, due, now)

    def _forget(self, future: Future[None]) -> None:
        with self._lock:
            self._futures.discard(future)

    # Attempts (in a worker) -------------------------------------------------------------

    def _attempt(self, job: Job, run_id: str, submitted_for: datetime) -> None:
        """One attempt: run it, then close its period or plan a resume."""
        try:
            if self._stop.is_set():
                return
            now = self._clock()
            if not job.keeps_day(submitted_for, now):
                # It waited for a worker until its day was over, and the loop decides what comes
                # next. On the same day the loop also logs the loss.
                if job.period(now) != submitted_for:
                    self._log_lost(job, submitted_for, now)
                self._resume(job, now)
                return
            due = job.period(now)
            known_due, known = self._attempts.get(job.job_id, (due, 0))
            attempts = known + 1 if known_due == due else 1

            def count() -> None:
                nonlocal attempts
                before = self._stored(job)
                attempts = self._state.start_attempt(job.job_id, due, now).attempts
                if before is not None and before.period_due_at < due and before.closed_at is None:
                    self._log_lost(job, before.period_due_at, now)

            result = self._run(job, run_id, count)
            if result is Ended.SKIPPED:
                return
            if result is Ended.HELD:
                self._resume(job, self._clock())
                return
            self._attempts[job.job_id] = (due, attempts)
            end = self._clock()
            if result is Ended.RESUMABLE and attempts < MAX_ATTEMPTS:
                spread = self._offset(timedelta(0), RESUME_SPREAD)
                resume_at = end + RESUME_AFTER[attempts - 1] + spread
                if job.may_start(due, resume_at):
                    self._resume(job, resume_at)
                    return
            self._log_lost(job, due, end)
            try:
                self._state.close(job.job_id, due, end)
            except STORAGE_ERRORS as error:
                self._log_state_failed(job, error)  # at worst, a restart tries again
        finally:
            with self._lock:
                self._running.pop(job.job_id, None)

    def _run(self, job: Job, run_id: str, count: Callable[[], None]) -> Ended:
        try:
            return job.run(run_id, self._stop, count)
        except Exception as error:  # jobs report their own failures; this guards the wiring
            log.error(
                "schedule.run.crashed",
                extra={
                    "job": job.job_id,
                    "run_id": run_id,
                    "error_category": ErrorCategory.INTERNAL_ERROR,
                    "error": str(error),
                },
            )
            return Ended.CLOSED

    def _resume(self, job: Job, resume_at: datetime) -> None:
        with self._lock:
            self._resumes[job.job_id] = resume_at

    # Logs -------------------------------------------------------------------------------

    def _log_lost(self, job: Job, due: datetime, now: datetime) -> None:
        """Log a period that ends with work missing."""
        missing = self._missing(job, due, now)
        if missing:
            log.warning(
                "schedule.period_lost",
                extra={"job": job.job_id, "period_due_at": due.isoformat(), "missing": missing},
            )

    def _log_skipped_period(self, job: Job, due: datetime, now: datetime) -> None:
        """A planned period that passed without any attempt. One with an open row is logged
        by the next attempt, which also covers a restart."""
        state = self._stored(job)
        if state is None or state.period_due_at != due:
            self._log_lost(job, due, now)

    def _log_state_failed(self, job: Job, error: Exception) -> None:
        log.error(
            "schedule.state_failed",
            extra={
                "job": job.job_id,
                "error_category": ErrorCategory.STORAGE_ERROR,
                "error": str(error),
            },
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
