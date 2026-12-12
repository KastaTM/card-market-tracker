"""Adapter framework (ADR-0005): one runner for every source.

The runner gates on health, starts the run, calls the adapter, classifies the
outcome on its own state, records health and metrics, and always returns: an
adapter exception never reaches the caller (context §6.2). Retries, budgets and
the shared write lock wrap this in INC-02-03b; until then a run makes the requests
its adapter makes through the `SourceClient` it is given.
"""

from __future__ import annotations

import logging
import random as random_module
import sqlite3
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Protocol

from sqlalchemy.exc import SQLAlchemyError

from card_market_tracker.infrastructure.http import SourceClient
from card_market_tracker.infrastructure.logging import ErrorCategory, new_run_id
from card_market_tracker.infrastructure.metrics import CATALOG, Counter, Histogram
from card_market_tracker.infrastructure.sources.health import HealthState as _State
from card_market_tracker.infrastructure.sources.health import (
    SourceHealth,
    SystemEvent,
    Transition,
    record_outcome,
    record_start,
)
from card_market_tracker.infrastructure.sources.outcomes import RunOutcome, StopReason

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


class RunStopped(Exception):
    """A stop was requested: shutdown, or a request or time budget spent."""

    def __init__(self, reason: StopReason) -> None:
        super().__init__(reason.value)
        self.reason = reason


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
        self, source_id: str, change: Callable[[SourceHealth], Transition]
    ) -> tuple[SourceHealth, Transition]:
        """Read, apply `change` and write in one transaction; returns (before, transition)."""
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
        client: SourceClient | None,
        uow: object | None,
        stop_event: threading.Event,
        clock: Callable[[], datetime],
        monotonic: Callable[[], float],
        random: random_module.Random,
    ) -> None:
        self.run_id, self.source_id, self.client, self.uow = run_id, source_id, client, uow
        self.clock, self.monotonic, self.random = clock, monotonic, random
        self._policy, self._stop_event = policy, stop_event
        self.unit_failures: list[tuple[str, ErrorCategory]] = []
        self.units_done = 0

    def check_stop(self) -> None:
        if self._stop_event.is_set():
            raise RunStopped(StopReason.SHUTDOWN)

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
        uow: object | None = None,
        stop_event: threading.Event | None = None,
    ) -> RunReport:
        """`uow` is the adapter's unit of work for writes (ADR-0005); the write lock wraps it
        in INC-02-03b."""
        source, run_id = adapter.source_id, new_run_id()
        stop_event = stop_event or threading.Event()
        base = {"run_id": run_id, "source": source}
        # 1. Gate and 2. start, atomically: a DISABLED source makes no request, builds no
        # client and writes nothing; otherwise `last_started_at` is written in one transaction.
        now = self._clock()

        def start(health: SourceHealth) -> Transition:
            disabled = health.state is _State.DISABLED
            return Transition(health if disabled else record_start(health, now))

        try:
            before, _ = self._store.update(source, start)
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
        )
        result, failure = self._call(adapter, ctx, client_factory)
        outcome, category = self._classify(ctx, stop_event, result, failure)
        duration = self._monotonic() - started
        self._record(source, run_id, outcome, category, result, duration)
        return RunReport(source, run_id, outcome, category, result, duration)

    @staticmethod
    def _call(
        adapter: SourceAdapter,
        ctx: RunContext,
        client_factory: Callable[[], SourceClient] | None,
    ) -> tuple[RunResult, BaseException | None]:
        try:
            if client_factory is None:
                return adapter.run(ctx), None
            with client_factory() as client:
                ctx.client = client
                return adapter.run(ctx), None
        except Exception as error:  # isolation: nothing escapes the runner
            # Keep the unit counts: units committed before the failure stay committed.
            partial = RunResult(units_done=ctx.units_done, units_failed=len(ctx.unit_failures))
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
    ) -> None:
        """5. Record health and metrics. Never raises (ADR-0005)."""
        _histogram("adapter_duration_seconds").observe(duration, source=source)
        if outcome is RunOutcome.FAILED and category is not None:
            _counter("collector_failures_total").inc(source=source, error_category=category)
        now = self._clock()
        try:
            # Read and write in one transaction: a `sources disable` during the run survives.
            _, transition = self._store.update(
                source, lambda health: record_outcome(health, outcome, category, now)
            )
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
        fields = {
            "run_id": run_id,
            "source": source,
            "outcome": outcome.value,
            "items_seen": result.items_seen,
            "units_done": result.units_done,
            "units_skipped": result.units_skipped,
            "units_failed": result.units_failed,
            **result.counts,
            "duration_seconds": round(duration, 3),
        }
        if outcome is RunOutcome.SUCCEEDED:
            log.info("collector.run.completed", extra=fields)
        elif outcome is RunOutcome.ABORTED_SHUTDOWN:
            log.warning("collector.run.aborted", extra=fields)
        else:
            log.error("collector.run.failed", extra={**fields, "error_category": category})
