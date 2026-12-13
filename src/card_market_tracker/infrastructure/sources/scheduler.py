"""The `cmt run` scheduling loop (ADR-0006): a plain in-process loop, standard library only.

The main thread only plans and submits; runs execute in a `ThreadPoolExecutor` with
`max_concurrent_runs` workers, and every write already takes the in-process write
lock. The loop never sleeps for a precomputed duration: it wakes at least every
60 s and recomputes from the UTC wall clock, so a clock jump after NTP sync is
picked up within a minute. Built-in job: `metrics_snapshot` every 15 minutes.
"""

from __future__ import annotations

import logging
import random as random_module
import threading
from collections.abc import Callable, Iterable
from concurrent.futures import Future, ThreadPoolExecutor
from concurrent.futures import wait as wait_futures
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from card_market_tracker.infrastructure import metrics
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
    ) -> None:
        self._jobs = {job.source_id: job for job in jobs}
        self._health, self._stop, self._clock = health, stop_event, clock
        self._wait = wait or stop_event.wait
        self._random = random or random_module.Random()
        self._pool = ThreadPoolExecutor(max_concurrent_runs, thread_name_prefix="cmt-run")
        self._futures: set[Future[None]] = set()
        self._running: dict[str, str] = {}  # source -> run_id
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
        next_metrics = now + METRICS_EVERY
        previous = now
        while not self._stop.is_set():
            now = self._clock()
            if now < previous - CLOCK_JUMP:
                next_metrics = self._clock_went_back(previous, now)
            previous = now
            for source, planned in sorted(self._plans.items()):
                if planned <= now:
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
        future = self._pool.submit(self._execute, job, run_id)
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
            log.error(
                "schedule.run.crashed",
                extra={
                    "source": job.source_id,
                    "run_id": run_id,
                    "error_category": ErrorCategory.INTERNAL_ERROR,
                    "error": str(error),
                },
            )
        finally:
            with self._lock:
                self._running.pop(job.source_id, None)

    def close(self, grace_seconds: float) -> bool:
        """Stop taking runs and wait up to `grace_seconds` for the running ones.
        True when every run finished in time."""
        self._stop.set()
        with self._lock:
            pending = set(self._futures)
        self._pool.shutdown(wait=False, cancel_futures=True)
        _, not_done = wait_futures(pending, timeout=grace_seconds)
        return not not_done
