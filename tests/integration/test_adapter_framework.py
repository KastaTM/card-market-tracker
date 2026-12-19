"""INC-02-03a: adapter framework and source health (ADR-0005; contract AC-06 part, AC-07)."""

from __future__ import annotations

import contextlib
import logging
import threading
from collections.abc import Callable, Iterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from sqlalchemy import Engine

from card_market_tracker.infrastructure.db import migrate
from card_market_tracker.infrastructure.db.engine import create_db_engine
from card_market_tracker.infrastructure.db.source_health import SqlSourceHealthStore
from card_market_tracker.infrastructure.http import HttpPolicy, SourceClient, SourceRequestError
from card_market_tracker.infrastructure.logging import ErrorCategory
from card_market_tracker.infrastructure.metrics import CATALOG, Counter, Histogram
from card_market_tracker.infrastructure.sources.config import Budget
from card_market_tracker.infrastructure.sources.framework import (
    RunContext,
    Runner,
    RunResult,
    RunStopped,
    UnitFailurePolicy,
    category_of,
)
from card_market_tracker.infrastructure.sources.health import (
    DisabledReason,
    HealthState,
    SourceHealth,
    Transition,
    disable,
)
from card_market_tracker.infrastructure.sources.outcomes import RunOutcome, StopReason

NOW = datetime(2026, 12, 12, 4, 0, tzinfo=UTC)
BUDGET = Budget(max_requests=100, max_duration_seconds=3600)
Behaviour = Callable[[RunContext], RunResult]


class FakeAdapter:
    def __init__(
        self,
        source_id: str,
        behaviour: Behaviour,
        on_unit_failure: UnitFailurePolicy = UnitFailurePolicy.CONTINUE,
    ) -> None:
        self.source_id = source_id
        self.on_unit_failure = on_unit_failure
        self._behaviour = behaviour
        self.calls = 0

    def run(self, ctx: RunContext) -> RunResult:
        self.calls += 1
        return self._behaviour(ctx)


def _ok(ctx: RunContext) -> RunResult:
    return RunResult(items_seen=3, units_done=1)


def _raise(error: Exception) -> Behaviour:
    def behaviour(ctx: RunContext) -> RunResult:
        raise error

    return behaviour


@pytest.fixture
def engine(tmp_path: Path) -> Iterator[Engine]:
    engine = create_db_engine(tmp_path / "cmt.sqlite3")
    migrate.upgrade(engine)
    yield engine
    engine.dispose()


@pytest.fixture
def store(engine: Engine) -> SqlSourceHealthStore:
    return SqlSourceHealthStore(engine)


@pytest.fixture
def runner(store: SqlSourceHealthStore) -> Runner:
    return Runner(store, clock=lambda: NOW)


def _counter(name: str) -> Counter:
    metric = CATALOG[name]
    assert isinstance(metric, Counter)
    return metric


def _histogram(name: str) -> Histogram:
    metric = CATALOG[name]
    assert isinstance(metric, Histogram)
    return metric


def _client(requests: list[httpx.Request], status: int = 200) -> SourceClient:
    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(status, json={"ok": True})

    policy = HttpPolicy(
        source="fw-http",
        base_url="https://api.example.org",
        user_agent="test",
        min_interval_seconds=0,
    )
    return SourceClient(
        policy, transport=httpx.MockTransport(handler), resolver=lambda _h: ["93.184.216.34"]
    )


def test_adapter_failure_is_isolated(runner: Runner, store: SqlSourceHealthStore) -> None:
    broken = FakeAdapter("fw-broken", _raise(RuntimeError("bug")))
    slow = FakeAdapter(
        "fw-timeout", _raise(SourceRequestError(ErrorCategory.NETWORK_ERROR, "timeout: x"))
    )
    healthy = FakeAdapter("fw-healthy", _ok)

    reports = [runner.run(adapter) for adapter in (broken, slow, healthy)]

    assert [(r.outcome, r.category) for r in reports] == [
        (RunOutcome.FAILED, ErrorCategory.INTERNAL_ERROR),
        (RunOutcome.FAILED, ErrorCategory.NETWORK_ERROR),
        (RunOutcome.SUCCEEDED, None),
    ]
    assert store.get("fw-broken").state is HealthState.DEGRADED
    assert store.get("fw-timeout").state is HealthState.DEGRADED
    assert store.get("fw-healthy").state is HealthState.HEALTHY


def test_zero_items_is_failure(runner: Runner) -> None:
    report = runner.run(FakeAdapter("fw-empty", lambda ctx: RunResult(items_seen=0)))
    assert (report.outcome, report.category) == (RunOutcome.FAILED, ErrorCategory.EMPTY_RESULT)


def test_disabled_source_makes_no_request(runner: Runner, store: SqlSourceHealthStore) -> None:
    store.save(disable(SourceHealth("fw-disabled"), DisabledReason.OWNER, NOW).health)
    before = store.get("fw-disabled")
    requests: list[httpx.Request] = []
    built: list[SourceClient] = []

    def factory() -> SourceClient:
        built.append(_client(requests))
        return built[-1]

    def fetch(ctx: RunContext) -> RunResult:
        assert ctx.client is not None
        ctx.client.get("/cards")
        return RunResult(items_seen=1)

    adapter = FakeAdapter("fw-disabled", fetch)
    report = runner.run(adapter, budget=BUDGET, client_factory=factory)

    assert report.outcome is RunOutcome.SKIPPED_DISABLED
    assert (adapter.calls, built, requests) == (0, [], [])
    assert store.get("fw-disabled") == before


def test_client_is_built_per_run_and_closed(runner: Runner) -> None:
    requests: list[httpx.Request] = []
    clients: list[SourceClient] = []

    def factory() -> SourceClient:
        clients.append(_client(requests))
        return clients[-1]

    def fetch(ctx: RunContext) -> RunResult:
        assert ctx.client is not None
        ctx.client.get("/cards")
        return RunResult(items_seen=1)

    report = runner.run(FakeAdapter("fw-client", fetch), budget=BUDGET, client_factory=factory)
    assert report.outcome is RunOutcome.SUCCEEDED
    assert len(clients) == 1 and len(requests) == 1
    with pytest.raises(RuntimeError):  # closed after the run
        clients[0].get("/cards")


def test_health_persists_across_runs(tmp_path: Path) -> None:
    path = tmp_path / "persist.sqlite3"
    adapter = FakeAdapter(
        "fw-persist", _raise(SourceRequestError(ErrorCategory.SOURCE_UNAVAILABLE, "HTTP 503"))
    )
    for expected in (1, 2):
        engine = create_db_engine(path)  # a fresh engine stands in for a restart
        migrate.upgrade(engine)
        Runner(SqlSourceHealthStore(engine), clock=lambda: NOW).run(adapter)
        engine.dispose()
        engine = create_db_engine(path)
        health = SqlSourceHealthStore(engine).get("fw-persist")
        engine.dispose()
        assert health.consecutive_failures == expected
        assert health.state is HealthState.DEGRADED
        assert health.last_failure_category is ErrorCategory.SOURCE_UNAVAILABLE
        assert health.last_failure_at == NOW
        assert health.last_started_at == NOW and health.last_finished_at == NOW


def test_store_roundtrips_every_field(store: SqlSourceHealthStore) -> None:
    health = SourceHealth(
        "fw-roundtrip",
        state=HealthState.DISABLED,
        consecutive_failures=4,
        last_started_at=NOW,
        last_finished_at=NOW,
        last_success_at=NOW,
        last_failure_at=NOW,
        last_failure_category=ErrorCategory.ACCESS_BLOCKED,
        next_allowed_at=NOW,
        disabled_reason=DisabledReason.ACCESS_BLOCKED,
        state_changed_at=NOW,
        updated_at=NOW,
    )
    store.save(health)
    assert store.get("fw-roundtrip") == health
    store.save(replace(health, consecutive_failures=5))
    assert store.get("fw-roundtrip").consecutive_failures == 5
    assert store.get("fw-unknown") == SourceHealth("fw-unknown")
    assert [h.source_id for h in store.all()] == ["fw-roundtrip"]


def test_system_health_event_logged(runner: Runner, caplog: pytest.LogCaptureFixture) -> None:
    adapter = FakeAdapter("fw-events", _raise(RuntimeError("bug")))
    caplog.set_level(logging.INFO)
    for _ in range(3):
        runner.run(adapter)
    runner.run(FakeAdapter("fw-events", _ok))

    events = [r for r in caplog.records if r.getMessage().startswith("system.")]
    assert [r.getMessage() for r in events] == [
        "system.SOURCE_DEGRADED",
        "system.ADAPTER_FAILING",
        "system.SOURCE_RECOVERED",
    ]
    for record in events:
        assert record.__dict__["system_event"] == record.getMessage().removeprefix("system.")
        assert record.__dict__["source"] == "fw-events"
        assert record.__dict__["run_id"]
    failing = events[1]
    assert failing.levelno == logging.ERROR
    assert failing.__dict__["error_category"] == ErrorCategory.INTERNAL_ERROR


def test_collector_metrics_updated(runner: Runner) -> None:
    runs, failures = _counter("collector_runs_total"), _counter("collector_failures_total")
    requests_total, errors = _counter("provider_requests_total"), _counter("provider_errors_total")
    duration = _histogram("adapter_duration_seconds")
    before = (
        runs.value(source="fw-metrics"),
        failures.value(source="fw-metrics", error_category="SOURCE_UNAVAILABLE"),
        requests_total.value(source="fw-http"),
        errors.value(source="fw-http", category="SOURCE_UNAVAILABLE"),
        duration.snapshot(source="fw-metrics").count,
    )

    def fetch(ctx: RunContext) -> RunResult:
        assert ctx.client is not None
        ctx.client.get("/cards")
        return RunResult(items_seen=1)

    adapter = FakeAdapter("fw-metrics", fetch)
    runner.run(
        adapter, budget=BUDGET, client_factory=lambda: _client([], status=404)
    )  # 404: not retried
    runner.run(FakeAdapter("fw-metrics", _ok))

    assert runs.value(source="fw-metrics") == before[0] + 2
    assert failures.value(source="fw-metrics", error_category="SOURCE_UNAVAILABLE") == before[1] + 1
    assert requests_total.value(source="fw-http") == before[2] + 1
    assert errors.value(source="fw-http", category="SOURCE_UNAVAILABLE") == before[3] + 1
    assert duration.snapshot(source="fw-metrics").count == before[4] + 2


def test_disabled_skip_is_not_counted_as_a_run(runner: Runner, store: SqlSourceHealthStore) -> None:
    store.save(disable(SourceHealth("fw-skip"), DisabledReason.OWNER, NOW).health)
    runs = _counter("collector_runs_total")
    before = runs.value(source="fw-skip")
    runner.run(FakeAdapter("fw-skip", _ok))
    assert runs.value(source="fw-skip") == before


def test_unit_failure_continue_runs_later_units(runner: Runner) -> None:
    done: list[str] = []

    def units(ctx: RunContext) -> RunResult:
        result = RunResult()
        for name in ("a", "b", "c"):
            with ctx.unit(name):
                if name == "b":
                    raise SourceRequestError(ErrorCategory.INVALID_PAYLOAD, "bad set")
                done.append(name)
                result.items_seen += 1
        return result

    report = runner.run(FakeAdapter("fw-continue", units))
    assert done == ["a", "c"]
    assert (report.outcome, report.category) == (RunOutcome.FAILED, ErrorCategory.INVALID_PAYLOAD)
    assert report.result.units_failed == 1


def test_unit_failure_stop_ends_run_at_that_unit(runner: Runner) -> None:
    done: list[str] = []

    def units(ctx: RunContext) -> RunResult:
        for name in ("a", "b", "c"):
            with ctx.unit(name):
                if name == "b":
                    raise SourceRequestError(ErrorCategory.SCHEMA_CHANGED, "shape changed")
                done.append(name)
        return RunResult(items_seen=3)

    report = runner.run(FakeAdapter("fw-stop", units, UnitFailurePolicy.STOP))
    assert done == ["a"]
    assert (report.outcome, report.category) == (RunOutcome.FAILED, ErrorCategory.SCHEMA_CHANGED)
    assert report.result.units_failed == 1


def test_run_scoped_failure_inside_unit_ends_run(runner: Runner) -> None:
    done: list[str] = []

    def units(ctx: RunContext) -> RunResult:
        for name in ("a", "b"):
            with ctx.unit(name):
                done.append(name)
                raise SourceRequestError(ErrorCategory.RATE_LIMITED, "HTTP 429")
        return RunResult(items_seen=2)

    report = runner.run(FakeAdapter("fw-run-scoped", units))
    assert done == ["a"]
    assert (report.outcome, report.category) == (RunOutcome.FAILED, ErrorCategory.RATE_LIMITED)


def test_shutdown_aborts_and_only_records_finish(
    runner: Runner, store: SqlSourceHealthStore
) -> None:
    stop = threading.Event()

    def interrupted(ctx: RunContext) -> RunResult:
        stop.set()  # the signal handler sets the run's stop event
        ctx.check_stop()
        return RunResult(items_seen=1)

    report = runner.run(FakeAdapter("fw-shutdown", interrupted), stop_event=stop)
    assert (report.outcome, report.category) == (RunOutcome.ABORTED_SHUTDOWN, None)
    health = store.get("fw-shutdown")
    assert (health.state, health.consecutive_failures, health.last_success_at) == (
        HealthState.HEALTHY,
        0,
        None,
    )
    assert health.last_finished_at == NOW


def test_shutdown_wins_over_a_normal_return(runner: Runner) -> None:
    stop = threading.Event()

    def returns(ctx: RunContext) -> RunResult:
        stop.set()
        return RunResult(items_seen=1)

    report = runner.run(FakeAdapter("fw-shutdown-return", returns), stop_event=stop)
    assert report.outcome is RunOutcome.ABORTED_SHUTDOWN


@pytest.mark.parametrize("reason", [StopReason.REQUEST_BUDGET, StopReason.TIME_BUDGET])
def test_budget_stop_is_budget_exceeded(runner: Runner, reason: StopReason) -> None:
    report = runner.run(FakeAdapter("fw-budget", _raise(RunStopped(reason))))
    assert (report.outcome, report.category) == (RunOutcome.FAILED, ErrorCategory.BUDGET_EXCEEDED)


def test_success_clears_next_allowed_at(runner: Runner, store: SqlSourceHealthStore) -> None:
    store.save(SourceHealth("fw-deferred", next_allowed_at=NOW, updated_at=NOW))
    runner.run(FakeAdapter("fw-deferred", _ok))
    assert store.get("fw-deferred").next_allowed_at is None


class _BrokenStore:
    def __init__(self, inner: SqlSourceHealthStore, fail_on_save: int) -> None:
        self._inner, self._fail_on_save, self.saves = inner, fail_on_save, 0

    def get(self, source_id: str) -> SourceHealth:
        return self._inner.get(source_id)

    def update(
        self, source_id: str, change: Callable[..., Transition], siblings: tuple[str, ...] = ()
    ) -> tuple[SourceHealth, Transition]:
        self.saves += 1
        if self.saves == self._fail_on_save:
            raise OSError("disk full")
        return self._inner.update(source_id, change, siblings)


def test_health_write_failure_is_logged_not_raised(
    store: SqlSourceHealthStore, caplog: pytest.LogCaptureFixture
) -> None:
    runner = Runner(_BrokenStore(store, fail_on_save=2), clock=lambda: NOW)
    report = runner.run(FakeAdapter("fw-record-fails", _ok))
    assert report.outcome is RunOutcome.SUCCEEDED
    record = next(r for r in caplog.records if r.getMessage() == "collector.health.write_failed")
    assert record.__dict__["error_category"] == ErrorCategory.STORAGE_ERROR


def test_start_write_failure_does_not_run_adapter(store: SqlSourceHealthStore) -> None:
    runner = Runner(_BrokenStore(store, fail_on_save=1), clock=lambda: NOW)
    adapter = FakeAdapter("fw-start-fails", _ok)
    report = runner.run(adapter)
    assert (report.outcome, report.category) == (RunOutcome.FAILED, ErrorCategory.STORAGE_ERROR)
    assert adapter.calls == 0


def test_run_logs_carry_run_id_and_counts(runner: Runner, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO)
    report = runner.run(FakeAdapter("fw-logs", _ok))
    started = next(r for r in caplog.records if r.getMessage() == "collector.run.started")
    completed = next(r for r in caplog.records if r.getMessage() == "collector.run.completed")
    assert started.__dict__["run_id"] == completed.__dict__["run_id"] == report.run_id
    assert completed.__dict__["outcome"] == "SUCCEEDED"
    assert completed.__dict__["items_seen"] == 3


def test_unit_counts_survive_a_stopped_run(runner: Runner) -> None:
    def units(ctx: RunContext) -> RunResult:
        for name in ("a", "b", "c"):
            with ctx.unit(name):
                if name == "c":
                    raise SourceRequestError(ErrorCategory.INVALID_PAYLOAD, "bad set")
        return RunResult(items_seen=3)

    report = runner.run(FakeAdapter("fw-counts", units, UnitFailurePolicy.STOP))
    assert (report.result.units_done, report.result.units_failed) == (2, 1)


def test_unit_of_work_reaches_the_adapter(runner: Runner) -> None:
    uow = object()
    seen: list[object | None] = []

    def writes(ctx: RunContext) -> RunResult:
        seen.append(ctx.uow)
        return RunResult(items_seen=1)

    runner.run(FakeAdapter("fw-uow", writes), uow=uow)
    assert seen == [uow]


@pytest.mark.parametrize(
    ("error", "category"),
    [
        (ConnectionResetError("reset"), ErrorCategory.NETWORK_ERROR),
        (TimeoutError("slow"), ErrorCategory.NETWORK_ERROR),
        (OSError(28, "No space left on device"), ErrorCategory.STORAGE_ERROR),
        (ValueError("bug"), ErrorCategory.INTERNAL_ERROR),
        (
            SourceRequestError(ErrorCategory.ACCESS_BLOCKED, "HTTP 403"),
            ErrorCategory.ACCESS_BLOCKED,
        ),
    ],
)
def test_category_of_maps_exceptions(error: Exception, category: ErrorCategory) -> None:
    assert category_of(error) is category


def test_access_blocked_twice_disables_and_stops_requests(store: SqlSourceHealthStore) -> None:
    """Context §10 end to end: a 403 from the source, twice, marks it DISABLED; no more requests."""
    requests: list[httpx.Request] = []

    def fetch(ctx: RunContext) -> RunResult:
        assert ctx.client is not None
        ctx.client.get("/cards")
        return RunResult(items_seen=1)

    adapter = FakeAdapter("fw-blocked", fetch)
    outcomes = [
        Runner(store, clock=lambda hours=hours: NOW + timedelta(hours=hours))
        .run(adapter, budget=BUDGET, client_factory=lambda: _client(requests, status=403))
        .category
        for hours in (0, 23, 25, 50)
    ]
    # One refusal pauses the source for 24 h (ADR-0010 section 1); the second disables it.
    assert outcomes == [
        ErrorCategory.ACCESS_BLOCKED,
        ErrorCategory.RATE_LIMITED,
        ErrorCategory.ACCESS_BLOCKED,
        None,
    ]
    health = store.get("fw-blocked")
    assert (health.state, health.disabled_reason) == (HealthState.DISABLED, "ACCESS_BLOCKED")
    assert len(requests) == 2


def test_disable_during_a_run_survives_the_record(
    runner: Runner, store: SqlSourceHealthStore
) -> None:
    def disabled_meanwhile(ctx: RunContext) -> RunResult:
        store.update("fw-race", lambda h: disable(h, DisabledReason.OWNER, NOW))
        return RunResult(items_seen=1)

    report = runner.run(FakeAdapter("fw-race", disabled_meanwhile))
    assert report.outcome is RunOutcome.SUCCEEDED
    health = store.get("fw-race")
    assert (health.state, health.disabled_reason) == (HealthState.DISABLED, "OWNER")


def test_runner_budget_stops_run(runner: Runner) -> None:
    def fetch_many(ctx: RunContext) -> RunResult:
        assert ctx.client is not None
        for _ in range(5):
            ctx.client.get("/cards")
        return RunResult(items_seen=5)

    requests: list[httpx.Request] = []
    report = runner.run(
        FakeAdapter("fw-budget-run", fetch_many),
        budget=Budget(max_requests=2, max_duration_seconds=3600),
        client_factory=lambda: _client(requests),
    )
    assert (report.outcome, report.category) == (RunOutcome.FAILED, ErrorCategory.BUDGET_EXCEEDED)
    assert len(requests) == 2


def test_time_budget_is_checked_between_units(store: SqlSourceHealthStore) -> None:
    ticks = iter([0.0, 0.0, 10.0, 10.0, 10.0])
    runner = Runner(store, clock=lambda: NOW, monotonic=lambda: next(ticks))

    def units(ctx: RunContext) -> RunResult:
        ctx.check_stop()
        return RunResult(items_seen=1)

    report = runner.run(
        FakeAdapter("fw-time", units), budget=Budget(max_requests=1, max_duration_seconds=5)
    )
    assert report.category is ErrorCategory.BUDGET_EXCEEDED


def test_requests_need_a_budget(runner: Runner) -> None:
    with pytest.raises(ValueError, match="budget"):
        runner.run(FakeAdapter("fw-nobudget", _ok), client_factory=lambda: _client([]))


def test_long_retry_after_defers_the_source(runner: Runner, store: SqlSourceHealthStore) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, headers={"Retry-After": "3600"})

    def fetch(ctx: RunContext) -> RunResult:
        assert ctx.client is not None
        ctx.client.get("/cards")
        return RunResult(items_seen=1)

    def factory() -> SourceClient:
        policy = HttpPolicy(
            source="fw-http",
            base_url="https://api.example.org",
            user_agent="t",
            min_interval_seconds=0,
        )
        return SourceClient(
            policy,
            transport=httpx.MockTransport(handler),
            resolver=lambda _h: ["93.184.216.34"],
            wall_clock=lambda: NOW,
        )

    adapter = FakeAdapter("fw-deferred-run", fetch)
    report = runner.run(adapter, budget=BUDGET, client_factory=factory)
    assert report.category is ErrorCategory.RATE_LIMITED
    assert store.get("fw-deferred-run").next_allowed_at == NOW + timedelta(seconds=3600)

    again = runner.run(adapter, budget=BUDGET, client_factory=factory)  # gated: no request
    assert (again.outcome, again.category) == (RunOutcome.FAILED, ErrorCategory.RATE_LIMITED)
    assert adapter.calls == 1
    health = store.get("fw-deferred-run")
    assert health.consecutive_failures == 1  # the gate leaves health unchanged


def test_next_allowed_at_in_the_past_does_not_gate(
    runner: Runner, store: SqlSourceHealthStore
) -> None:
    store.save(SourceHealth("fw-past", next_allowed_at=NOW - timedelta(seconds=1), updated_at=NOW))
    assert runner.run(FakeAdapter("fw-past", _ok)).outcome is RunOutcome.SUCCEEDED
    assert store.get("fw-past").next_allowed_at is None


def test_deferral_survives_an_adapter_that_swallows_it(
    runner: Runner, store: SqlSourceHealthStore
) -> None:
    def swallow(ctx: RunContext) -> RunResult:
        assert ctx.client is not None
        with contextlib.suppress(SourceRequestError):
            ctx.client.get("/cards")
        return RunResult(items_seen=1)

    def factory() -> SourceClient:
        policy = HttpPolicy(
            source="fw-http",
            base_url="https://api.example.org",
            user_agent="t",
            min_interval_seconds=0,
        )
        return SourceClient(
            policy,
            transport=httpx.MockTransport(
                lambda _r: httpx.Response(429, headers={"Retry-After": "3600"})
            ),
            resolver=lambda _h: ["93.184.216.34"],
            wall_clock=lambda: NOW,
        )

    report = runner.run(FakeAdapter("fw-swallow", swallow), budget=BUDGET, client_factory=factory)
    assert report.outcome is RunOutcome.SUCCEEDED
    assert store.get("fw-swallow").next_allowed_at == NOW + timedelta(seconds=3600)
