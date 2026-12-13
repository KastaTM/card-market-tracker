"""INC-02-03b: retries, backoff, jitter, `Retry-After` and budgets (ADR-0005; contract AC-06)."""

from __future__ import annotations

import random
import threading
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from card_market_tracker.infrastructure.http import HttpPolicy, SourceClient, SourceRequestError
from card_market_tracker.infrastructure.logging import ErrorCategory
from card_market_tracker.infrastructure.sources.budget import (
    MAX_ATTEMPTS,
    MAX_RETRY_AFTER_SECONDS,
    BudgetedClient,
    backoff_delay,
)
from card_market_tracker.infrastructure.sources.config import Budget
from card_market_tracker.infrastructure.sources.outcomes import RunStopped, StopReason

NOW = datetime(2026, 12, 12, 4, 0, tzinfo=UTC)
Handler = Callable[[httpx.Request], httpx.Response]


class FakeTime:
    """Monotonic clock and interruptible wait: a wait advances the clock."""

    def __init__(self, stop: threading.Event | None = None) -> None:
        self.now = 0.0
        self.waits: list[float] = []
        self.stop = stop or threading.Event()

    def monotonic(self) -> float:
        return self.now

    def wait(self, seconds: float) -> bool:
        self.waits.append(seconds)
        self.now += seconds
        return self.stop.is_set()


def _source(handler: Handler) -> SourceClient:
    policy = HttpPolicy(
        source="budget-test",
        base_url="https://api.example.org",
        user_agent="test",
        min_interval_seconds=0,
    )
    return SourceClient(
        policy,
        transport=httpx.MockTransport(handler),
        resolver=lambda _h: ["93.184.216.34"],
        wall_clock=lambda: NOW,
    )


def _budgeted(
    handler: Handler,
    fake: FakeTime,
    budget: Budget | None = None,
    seed: int = 7,
) -> BudgetedClient:
    return BudgetedClient(
        _source(handler),
        budget or Budget(max_requests=100, max_duration_seconds=3600),
        stop_event=fake.stop,
        monotonic=fake.monotonic,
        wall_clock=lambda: NOW,
        rng=random.Random(seed),
        wait=fake.wait,
    )


def _sequence(*responses: httpx.Response) -> tuple[Handler, list[httpx.Request]]:
    seen: list[httpx.Request] = []
    queue = list(responses)

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return queue.pop(0)

    return handler, seen


def test_retry_backoff_with_jitter() -> None:
    handler, seen = _sequence(httpx.Response(503), httpx.Response(503), httpx.Response(200))
    fake = FakeTime()
    assert _budgeted(handler, fake, seed=7).get("/x") == b""
    rng = random.Random(7)
    expected = [backoff_delay(1, rng), backoff_delay(2, rng)]
    assert fake.waits == expected
    assert 1.0 <= fake.waits[0] <= 2.0 and 2.0 <= fake.waits[1] <= 4.0  # d x U(0.5, 1.0)
    assert len(seen) == MAX_ATTEMPTS == 3


def test_retries_stop_after_three_attempts() -> None:
    handler, seen = _sequence(*(httpx.Response(503) for _ in range(5)))
    with pytest.raises(SourceRequestError) as error:
        _budgeted(handler, FakeTime()).get("/x")
    assert error.value.category is ErrorCategory.SOURCE_UNAVAILABLE
    assert len(seen) == 3


@pytest.mark.parametrize("status", [401, 403, 404, 400])
def test_non_retryable_status_is_not_retried(status: int) -> None:
    handler, seen = _sequence(httpx.Response(status), httpx.Response(200))
    fake = FakeTime()
    with pytest.raises(SourceRequestError):
        _budgeted(handler, fake).get("/x")
    assert (len(seen), fake.waits) == (1, [])


def test_retry_after_is_honoured() -> None:
    handler, _ = _sequence(
        httpx.Response(429, headers={"Retry-After": "120"}), httpx.Response(200, content=b"ok")
    )
    fake = FakeTime()
    assert _budgeted(handler, fake).get("/x") == b"ok"
    assert fake.waits == [120.0]  # longer than the computed delay: never shortened


def test_short_retry_after_keeps_the_computed_delay() -> None:
    handler, _ = _sequence(
        httpx.Response(503, headers={"Retry-After": "0"}), httpx.Response(200, content=b"ok")
    )
    fake = FakeTime()
    _budgeted(handler, fake, seed=3).get("/x")
    assert fake.waits == [backoff_delay(1, random.Random(3))]


def test_retry_after_http_date_is_parsed() -> None:
    later = (NOW + timedelta(seconds=90)).strftime("%a, %d %b %Y %H:%M:%S GMT")
    handler, _ = _sequence(
        httpx.Response(503, headers={"Retry-After": later}), httpx.Response(200, content=b"ok")
    )
    fake = FakeTime()
    _budgeted(handler, fake).get("/x")
    assert fake.waits == [90.0]


def test_long_retry_after_stops_run_and_defers_source() -> None:
    handler, seen = _sequence(httpx.Response(429, headers={"Retry-After": "86400000"}))
    fake = FakeTime()
    client = _budgeted(handler, fake)
    with pytest.raises(SourceRequestError) as error:
        client.get("/x")
    assert error.value.category is ErrorCategory.RATE_LIMITED
    assert (len(seen), fake.waits) == (1, [])
    assert client.deferred_until == NOW + timedelta(hours=24)  # untrusted header, capped


def test_retry_after_above_cap_defers_by_its_value() -> None:
    handler, _ = _sequence(
        httpx.Response(429, headers={"Retry-After": str(int(MAX_RETRY_AFTER_SECONDS) + 1)})
    )
    client = _budgeted(handler, FakeTime())
    with pytest.raises(SourceRequestError):
        client.get("/x")
    assert client.deferred_until == NOW + timedelta(seconds=MAX_RETRY_AFTER_SECONDS + 1)


def test_budget_stops_run() -> None:
    handler, seen = _sequence(*(httpx.Response(200) for _ in range(5)))
    client = _budgeted(handler, FakeTime(), Budget(max_requests=2, max_duration_seconds=3600))
    client.get("/a")
    client.get("/b")
    with pytest.raises(RunStopped) as stopped:
        client.get("/c")
    assert stopped.value.reason is StopReason.REQUEST_BUDGET
    assert len(seen) == 2


def test_redirect_hops_count_toward_the_request_budget() -> None:
    handler, seen = _sequence(
        httpx.Response(302, headers={"location": "https://api.example.org/next"}),
        httpx.Response(200),
        httpx.Response(200),
    )
    client = _budgeted(handler, FakeTime(), Budget(max_requests=2, max_duration_seconds=3600))
    client.get("/a")
    with pytest.raises(RunStopped):
        client.get("/b")
    assert len(seen) == 2


def test_time_budget_stops_run() -> None:
    handler, _ = _sequence(httpx.Response(200), httpx.Response(200))
    fake = FakeTime()
    client = _budgeted(handler, fake, Budget(max_requests=100, max_duration_seconds=60))
    client.get("/a")
    fake.now = 61.0
    with pytest.raises(RunStopped) as stopped:
        client.get("/b")
    assert stopped.value.reason is StopReason.TIME_BUDGET


def test_backoff_longer_than_time_left_is_not_waited() -> None:
    handler, _ = _sequence(httpx.Response(429, headers={"Retry-After": "200"}))
    fake = FakeTime()
    client = _budgeted(handler, fake, Budget(max_requests=100, max_duration_seconds=100))
    with pytest.raises(SourceRequestError) as error:
        client.get("/x")
    assert error.value.category is ErrorCategory.RATE_LIMITED
    assert fake.waits == []
    assert client.deferred_until == NOW + timedelta(seconds=200)


def test_computed_backoff_beyond_time_left_ends_with_budget() -> None:
    handler, _ = _sequence(httpx.Response(503))
    fake = FakeTime()
    client = _budgeted(handler, fake, Budget(max_requests=100, max_duration_seconds=1))
    with pytest.raises(RunStopped) as stopped:
        client.get("/x")
    assert stopped.value.reason is StopReason.TIME_BUDGET
    assert fake.waits == []


def test_shutdown_interrupts_backoff() -> None:
    handler, seen = _sequence(httpx.Response(503), httpx.Response(200))
    stop = threading.Event()
    fake = FakeTime(stop)
    stop.set()  # the signal arrives while the client waits
    with pytest.raises(RunStopped) as stopped:
        _budgeted(handler, fake).get("/x")
    assert stopped.value.reason is StopReason.SHUTDOWN
    assert len(seen) == 0  # a stop already requested is seen before the first attempt


def test_shutdown_during_wait_ends_without_retry() -> None:
    handler, seen = _sequence(httpx.Response(503), httpx.Response(200))
    stop = threading.Event()

    class StopsOnWait(FakeTime):
        def wait(self, seconds: float) -> bool:
            stop.set()
            return super().wait(seconds)

    with pytest.raises(RunStopped) as stopped:
        _budgeted(handler, StopsOnWait(stop)).get("/x")
    assert stopped.value.reason is StopReason.SHUTDOWN
    assert len(seen) == 1


@pytest.mark.parametrize("header", ["100000000000000", "9" * 400])
def test_huge_retry_after_defers_by_the_cap(header: str) -> None:
    handler, _ = _sequence(httpx.Response(429, headers={"Retry-After": header}))
    client = _budgeted(handler, FakeTime())
    with pytest.raises(SourceRequestError) as error:
        client.get("/x")
    assert error.value.category is ErrorCategory.RATE_LIMITED
    assert client.deferred_until == NOW + timedelta(hours=24)  # clamped, no overflow


def test_long_retry_after_on_the_last_attempt_still_defers() -> None:
    handler, _ = _sequence(
        httpx.Response(503),
        httpx.Response(503),
        httpx.Response(429, headers={"Retry-After": "3600"}),
    )
    client = _budgeted(handler, FakeTime())
    with pytest.raises(SourceRequestError) as error:
        client.get("/x")
    assert error.value.category is ErrorCategory.RATE_LIMITED
    assert client.deferred_until == NOW + timedelta(seconds=3600)


def test_capped_retry_after_is_logged(caplog: pytest.LogCaptureFixture) -> None:
    handler, _ = _sequence(httpx.Response(429, headers={"Retry-After": "200000"}))
    with pytest.raises(SourceRequestError):
        _budgeted(handler, FakeTime()).get("/x")
    assert any(r.getMessage() == "collector.retry_after.capped" for r in caplog.records)


def test_capped_infinite_retry_after_logs_valid_json() -> None:
    import io
    import json

    from card_market_tracker.infrastructure.logging import configure_logging

    stream = io.StringIO()
    configure_logging("INFO", stream)
    handler, _ = _sequence(httpx.Response(429, headers={"Retry-After": "9" * 400}))
    with pytest.raises(SourceRequestError):
        _budgeted(handler, FakeTime()).get("/x")
    for line in stream.getvalue().splitlines():
        json.loads(line, parse_constant=lambda c: pytest.fail(f"non-JSON constant {c}"))


def test_deferred_client_makes_no_further_request() -> None:
    handler, seen = _sequence(
        httpx.Response(429, headers={"Retry-After": "3600"}), httpx.Response(200)
    )
    client = _budgeted(handler, FakeTime())
    with pytest.raises(SourceRequestError):
        client.get("/x")
    with pytest.raises(SourceRequestError) as error:  # an adapter that swallowed the first one
        client.get("/y")
    assert error.value.category is ErrorCategory.RATE_LIMITED
    assert len(seen) == 1


def test_request_budget_is_enforced_on_every_redirect_hop() -> None:
    redirect = httpx.Response(302, headers={"location": "https://api.example.org/next"})
    handler, seen = _sequence(redirect, redirect, redirect, httpx.Response(200))
    client = _budgeted(handler, FakeTime(), Budget(max_requests=2, max_duration_seconds=3600))
    with pytest.raises(RunStopped) as stopped:
        client.get("/a")
    assert stopped.value.reason is StopReason.REQUEST_BUDGET
    assert len(seen) == 2
