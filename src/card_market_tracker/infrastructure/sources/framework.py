"""Adapter framework (ADR-0005): one runner for every source.

The runner gates on health, starts the run, calls the adapter, classifies the
outcome on its own state, records health and metrics, and always returns: an
adapter exception never reaches the caller (context §6.2). Retries, budgets and
the write lock come from `BudgetedClient` and `infrastructure/db/write_lock.py`.
"""

from __future__ import annotations

import logging
import random as random_module
import signal
import sqlite3
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from enum import StrEnum
from typing import Protocol

from sqlalchemy.exc import SQLAlchemyError

from card_market_tracker.infrastructure.http import (
    REFUSAL_PAUSE,
    HostPaused,
    SourceClient,
)
from card_market_tracker.infrastructure.logging import ErrorCategory, new_run_id
from card_market_tracker.infrastructure.metrics import CATALOG, Counter, Histogram
from card_market_tracker.infrastructure.sources.budget import BudgetedClient
from card_market_tracker.infrastructure.sources.config import Budget
from card_market_tracker.infrastructure.sources.health import (
    SOURCE_HOSTS,
    HostHold,
    SourceHealth,
    SystemEvent,
    Transition,
    host_hold,
    record_outcome,
    record_start,
    siblings_of,
)
from card_market_tracker.infrastructure.sources.health import HealthState as _State
from card_market_tracker.infrastructure.sources.outcomes import RunOutcome, RunStopped, StopReason

log = logging.getLogger(__name__)

# ADR-0005 "Scope": these end only the unit they happen in; every other category ends the run.
UNIT_SCOPED = frozenset(
    {ErrorCategory.INVALID_PAYLOAD, ErrorCategory.SCHEMA_CHANGED, ErrorCategory.EMPTY_RESULT}
)
_EVENT_LEVELS = {
    SystemEvent.SOURCE_DEGRADED: logging.WARNING,
    SystemEvent.ADAPTER_FAILING: logging.ERROR,
    SystemEvent.SOURCE_DISABLED: logging.WARNING,
    SystemEvent.SOURCE_RECOVERED: logging.INFO,
    SystemEvent.SOURCE_ENABLED: logging.INFO,
}


class UnitFailurePolicy(StrEnum):
    CONTINUE = "continue"
    STOP = "stop"


class _UnitStop(Exception):
    """A unit failed under the `stop` policy: the run ends at that unit."""


@dataclass
class RunResult:
    items_seen: int = 0
    units_done: int = 0
    units_skipped: int = 0
    units_failed: int = 0
    counts: dict[str, int] = field(default_factory=dict)


class HealthStore(Protocol):
    def get(self, source_id: str) -> SourceHealth: ...

    def update(
        self,
        source_id: str,
        change: Callable[..., Transition],
        siblings: tuple[str, ...] = (),
    ) -> tuple[SourceHealth, Transition]:
        """Read, apply `change(health, *siblings)` and write the source's health in one
        transaction; returns (before, transition)."""
        ...


def category_of(error: BaseException) -> ErrorCategory:
    """The `ErrorCategory` of an exception (ADR-0005 failure mapping)."""
    category = getattr(error, "category", None)
    if isinstance(category, ErrorCategory):
        return category
    if isinstance(error, (ConnectionError, TimeoutError)):  # OSError subclasses, not storage
        return ErrorCategory.NETWORK_ERROR
    if isinstance(error, (sqlite3.Error, SQLAlchemyError, OSError)):
        return ErrorCategory.STORAGE_ERROR
    return ErrorCategory.INTERNAL_ERROR


class RunContext:
    """The adapter's only way out (ADR-0005). Built by the runner, one per run."""

    def __init__(
        self,
        *,
        run_id: str,
        source_id: str,
        policy: UnitFailurePolicy,
        client: BudgetedClient | None,
        uow: object | None,
        stop_event: threading.Event,
        clock: Callable[[], datetime],
        monotonic: Callable[[], float],
        random: random_module.Random,
        budget: Budget | None = None,
    ) -> None:
        self.run_id, self.source_id, self.client, self.uow = run_id, source_id, client, uow
        self.clock, self.monotonic, self.random = clock, monotonic, random
        self._policy, self.stop_event = policy, stop_event
        self.unit_failures: list[tuple[str, ErrorCategory]] = []
        self.units_done = 0
        self._budget, self._started = budget, monotonic()
        # What the adapter has committed so far: the run log and the report read it when an
        # exception ends the run (ADR-0010 section 8.3).
        self.progress: Callable[[], RunResult] | None = None

    def check_stop(self) -> None:
        """Adapters call this between units: shutdown, then the time budget (ADR-0005)."""
        if self.stop_event.is_set():
            raise RunStopped(StopReason.SHUTDOWN)
        if self.client is not None:
            self.client.check_budgets()
        elif (
            self._budget is not None
            and self.monotonic() - self._started >= self._budget.max_duration_seconds
        ):
            raise RunStopped(StopReason.TIME_BUDGET)

    @contextmanager
    def unit(self, name: str) -> Iterator[None]:
        """One unit of work. The adapter writes it in one transaction inside this block,
        so a unit-scoped failure rolls that transaction back before it is caught here."""
        try:
            yield
            self.units_done += 1
        except RunStopped:
            raise
        except Exception as error:
            category = category_of(error)
            if category not in UNIT_SCOPED:
                raise
            self.unit_failures.append((name, category))
            log.warning(
                "collector.unit.failed",
                extra={
                    "run_id": self.run_id,
                    "source": self.source_id,
                    "unit": name,
                    "error_category": category,
                    "error": str(error),
                },
            )
            if self._policy is UnitFailurePolicy.STOP:
                raise _UnitStop(name) from error


class SourceAdapter(Protocol):
    source_id: str
    on_unit_failure: UnitFailurePolicy

    def run(self, ctx: RunContext) -> RunResult: ...


@dataclass(frozen=True)
class RunReport:
    source_id: str
    run_id: str
    outcome: RunOutcome
    category: ErrorCategory | None
    result: RunResult
    duration_seconds: float


def _counter(name: str) -> Counter:
    metric = CATALOG[name]
    if not isinstance(metric, Counter):
        raise TypeError(f"{name} is not a counter")
    return metric


def _histogram(name: str) -> Histogram:
    metric = CATALOG[name]
    if not isinstance(metric, Histogram):
        raise TypeError(f"{name} is not a histogram")
    return metric


def _utc_now() -> datetime:
    return datetime.now(UTC)


def log_system_events(
    events: tuple[SystemEvent, ...],
    health: SourceHealth,
    run_id: str,
    category: ErrorCategory | None = None,
) -> None:
    """`system.<TYPE>` events in their own family; never a §5.6 market type (ADR-0005)."""
    for event in events:
        extra: dict[str, object] = {
            "run_id": run_id,
            "system_event": event.value,
            "source": health.source_id,
            "state": health.state.value,
            "consecutive_failures": health.consecutive_failures,
        }
        if category is not None:
            extra["error_category"] = category
        if health.disabled_reason is not None:
            extra["disabled_reason"] = health.disabled_reason.value
        log.log(_EVENT_LEVELS[event], f"system.{event.value}", extra=extra)


SHUTDOWN_SIGNALS = (signal.SIGINT, signal.SIGTERM)


@contextmanager
def stop_on_signals(stop_event: threading.Event) -> Iterator[None]:
    """SIGINT and SIGTERM set `stop_event` while the block runs (ADR-0005 "Shutdown"), so
    Ctrl-C or `docker compose stop` ends a run as `ABORTED_SHUTDOWN`. The previous
    handlers come back afterwards. Python installs handlers only in the main thread;
    anywhere else the block runs unchanged."""
    if threading.current_thread() is not threading.main_thread():
        yield
        return

    def handler(_signum: int, _frame: object) -> None:
        stop_event.set()

    previous = {number: signal.signal(number, handler) for number in SHUTDOWN_SIGNALS}
    try:
        yield
    finally:
        for number, old in previous.items():
            signal.signal(number, old)


class Runner:
    def __init__(
        self,
        store: HealthStore,
        *,
        clock: Callable[[], datetime] = _utc_now,
        monotonic: Callable[[], float] = time.monotonic,
        random: random_module.Random | None = None,
    ) -> None:
        self._store, self._clock, self._monotonic = store, clock, monotonic
        self._random = random or random_module.Random()

    def run(
        self,
        adapter: SourceAdapter,
        *,
        client_factory: Callable[[], SourceClient] | None = None,
        budget: Budget | None = None,
        uow: object | None = None,
        stop_event: threading.Event | None = None,
        run_id: str | None = None,
        on_started: Callable[[], None] | None = None,
    ) -> RunReport:
        """Run `adapter` once. With `client_factory`, its client is wrapped in a
        `BudgetedClient` with `budget`, which is then required. `uow` is the adapter's unit
        of work for writes (ADR-0005); its transactions take the in-process write lock.
        `run_id` lets the scheduler name a run before it starts (ADR-0006 overlap log), and
        `on_started` lets it count the attempt once the gate has passed and before any
        request (ADR-0010 section 4); if that fails, the run fails."""
        if client_factory is not None and budget is None:
            raise ValueError("a run that makes requests needs a budget (ADR-0005)")
        source, run_id = adapter.source_id, run_id or new_run_id()
        stop_event = stop_event or threading.Event()
        base = {"run_id": run_id, "source": source}
        # 1. Gate and 2. start, atomically: a DISABLED source makes no request, builds no
        # client and writes nothing; otherwise `last_started_at` is written in one transaction.
        # A block or a deferral of any source on the host holds this one too (ADR-0010 §1).
        now = self._clock()
        hold: HostHold | None = None

        def start(health: SourceHealth, *siblings: SourceHealth) -> Transition:
            nonlocal hold
            hold = host_hold((health, *siblings), now)
            if health.state is _State.DISABLED or hold is not None:
                return Transition(health)
            return Transition(record_start(health, now))

        try:
            before, _ = self._store.update(source, start, siblings_of(source))
        except Exception as error:
            start_category = ErrorCategory.STORAGE_ERROR  # ADR-0005 step 2: the run does not start
            _counter("collector_failures_total").inc(source=source, error_category=start_category)
            log.error(  # a health-store error: no request was made, so no URL is in it
                "collector.run.failed",
                extra={**base, "error_category": start_category, "error": str(error)},
            )
            return RunReport(source, run_id, RunOutcome.FAILED, start_category, RunResult(), 0.0)
        if before.state is _State.DISABLED:
            log.info("collector.run.skipped", extra={**base, "reason": "DISABLED"})
            return RunReport(source, run_id, RunOutcome.SKIPPED_DISABLED, None, RunResult(), 0.0)
        if hold is not None:  # a gate like DISABLED: no request, health unchanged
            return self._held(source, run_id, hold)
        _counter("collector_runs_total").inc(source=source)
        log.info("collector.run.started", extra=base)
        started = self._monotonic()
        # 3. Run, then 4. classify on the runner's own state.
        ctx = RunContext(
            run_id=run_id,
            source_id=source,
            policy=adapter.on_unit_failure,
            client=None,
            uow=uow,
            stop_event=stop_event,
            clock=self._clock,
            monotonic=self._monotonic,
            random=self._random,
            budget=budget,
        )
        result, failure = self._call(adapter, ctx, client_factory, budget, on_started)
        outcome, category = self._classify(ctx, stop_event, result, failure)
        duration = self._monotonic() - started
        deferred = ctx.client.deferred_until if ctx.client is not None else None
        paused = ctx.client.host_pause if ctx.client is not None else None
        if paused is not None and outcome is not RunOutcome.ABORTED_SHUTDOWN:
            # Also when the adapter swallowed or wrapped it.
            outcome, category = RunOutcome.FAILED, paused.category
        self._record(source, run_id, outcome, category, result, duration, deferred, paused)
        return RunReport(source, run_id, outcome, category, result, duration)

    @staticmethod
    def _held(source: str, run_id: str, hold: HostHold) -> RunReport:
        """The report of a run that the gate refused: nothing was written or counted."""
        blocked = hold.until is None
        category = ErrorCategory.ACCESS_BLOCKED if blocked else ErrorCategory.RATE_LIMITED
        extra: dict[str, object] = {
            "run_id": run_id,
            "source": source,
            "error_category": category,
            "host": SOURCE_HOSTS.get(source),
            "blocked_by": hold.blocked_by,
        }
        if hold.until is not None:
            extra["next_allowed_at"] = str(hold.until)
        event = "collector.run.host_blocked" if blocked else "collector.run.deferred"
        log.warning(event, extra=extra)
        return RunReport(source, run_id, RunOutcome.FAILED, category, RunResult(), 0.0)

    def _call(
        self,
        adapter: SourceAdapter,
        ctx: RunContext,
        client_factory: Callable[[], SourceClient] | None,
        budget: Budget | None,
        on_started: Callable[[], None] | None,
    ) -> tuple[RunResult, BaseException | None]:
        try:
            if on_started is not None:
                on_started()
            if client_factory is None or budget is None:
                return adapter.run(ctx), None
            with client_factory() as client:
                ctx.client = BudgetedClient(
                    client,
                    budget,
                    stop_event=ctx.stop_event,
                    monotonic=self._monotonic,
                    wall_clock=self._clock,
                    rng=self._random,
                )
                return adapter.run(ctx), None
        except Exception as error:  # isolation: nothing escapes the runner
            # Keep the unit counts: units committed before the failure stay committed.
            partial = RunResult() if ctx.progress is None else ctx.progress()
            partial.units_done = max(partial.units_done, ctx.units_done)
            partial.units_failed = len(ctx.unit_failures)
            return partial, error

    @staticmethod
    def _classify(
        ctx: RunContext,
        stop_event: threading.Event,
        result: RunResult,
        error: BaseException | None,
    ) -> tuple[RunOutcome, ErrorCategory | None]:
        if stop_event.is_set():
            return RunOutcome.ABORTED_SHUTDOWN, None
        if isinstance(error, RunStopped):
            if error.reason is StopReason.SHUTDOWN:
                return RunOutcome.ABORTED_SHUTDOWN, None
            return RunOutcome.FAILED, ErrorCategory.BUDGET_EXCEEDED
        if error is not None and not isinstance(error, _UnitStop):
            return RunOutcome.FAILED, category_of(error)
        result.units_done = max(result.units_done, ctx.units_done)
        result.units_failed = max(result.units_failed, len(ctx.unit_failures))
        if result.units_failed > 0:
            first = ctx.unit_failures[0][1] if ctx.unit_failures else ErrorCategory.INTERNAL_ERROR
            return RunOutcome.FAILED, first
        if result.items_seen == 0:
            return RunOutcome.FAILED, ErrorCategory.EMPTY_RESULT
        return RunOutcome.SUCCEEDED, None

    def _record(
        self,
        source: str,
        run_id: str,
        outcome: RunOutcome,
        category: ErrorCategory | None,
        result: RunResult,
        duration: float,
        deferred_until: datetime | None = None,
        paused: HostPaused | None = None,
    ) -> None:
        """5. Record health and metrics. Never raises (ADR-0005)."""
        _histogram("adapter_duration_seconds").observe(duration, source=source)
        if outcome is RunOutcome.FAILED and category is not None and paused is None:
            _counter("collector_failures_total").inc(source=source, error_category=category)
        now = self._clock()
        try:
            # Read and write in one transaction: a `sources disable` during the run survives.
            def change(health: SourceHealth, *siblings: SourceHealth) -> Transition:
                if paused is not None:
                    # The refusal was another source's: only the end of the run is written.
                    return record_outcome(health, RunOutcome.ABORTED_SHUTDOWN, None, now)
                transition = record_outcome(health, outcome, category, now, siblings)
                # A too-long `Retry-After` or a refusal defers the source across restarts, even
                # if the adapter swallowed the error and the run succeeded.
                until = deferred_until
                if category is ErrorCategory.ACCESS_BLOCKED:
                    until = now + REFUSAL_PAUSE
                if until is None:
                    return transition
                deferred = replace(transition.health, next_allowed_at=until)
                return Transition(deferred, transition.events)

            _, transition = self._store.update(source, change, siblings_of(source))
        except Exception as error:
            log.error(
                "collector.health.write_failed",
                extra={
                    "run_id": run_id,
                    "source": source,
                    "error_category": ErrorCategory.STORAGE_ERROR,
                    "error": str(error),
                },
            )
        else:
            log_system_events(transition.events, transition.health, run_id, category)
        fields: dict[str, object] = {
            "run_id": run_id,
            "source": source,
            "outcome": outcome.value,
            "items_seen": result.items_seen,
            "units_done": result.units_done,
            "units_skipped": result.units_skipped,
            "units_failed": result.units_failed,
            # Nested: an adapter count named like a LogRecord attribute (`created`) or a
            # run-log field must not overwrite it (PR #48/#49 review note).
            "counts": dict(result.counts),
            "duration_seconds": round(duration, 3),
        }
        if outcome is RunOutcome.SUCCEEDED:
            log.info("collector.run.completed", extra=fields)
        elif outcome is RunOutcome.ABORTED_SHUTDOWN:
            log.warning("collector.run.aborted", extra=fields)
        else:
            if paused is not None:
                fields |= {"host": paused.host, "blocked_by": paused.blocked_by}
            log.error("collector.run.failed", extra={**fields, "error_category": category})
