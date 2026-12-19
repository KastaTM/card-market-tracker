"""`BudgetedClient`: retries, backoff, jitter, `Retry-After` and budgets (ADR-0005).

Wraps one run's `SourceClient`; adapters never call `httpx` or sleep on their own.
Both budgets are checked before every attempt, and every wait is on the run's stop
event, so a run overruns its time budget by at most one request deadline.
"""

from __future__ import annotations

import logging
import random
import threading
from collections.abc import Callable, Mapping
from datetime import datetime, timedelta

from card_market_tracker.infrastructure.http import (
    REFUSAL_PAUSE,
    HostPaused,
    RequestBudgetSpent,
    RequestInterrupted,
    SourceClient,
    SourceRequestError,
)
from card_market_tracker.infrastructure.logging import ErrorCategory
from card_market_tracker.infrastructure.sources.config import Budget
from card_market_tracker.infrastructure.sources.outcomes import RunStopped, StopReason

log = logging.getLogger(__name__)

MAX_ATTEMPTS = 3
BASE_DELAY_SECONDS = 2.0
MAX_RETRY_AFTER_SECONDS = 300.0
MAX_DEFERRAL = timedelta(hours=24)
RETRYABLE = frozenset(
    {ErrorCategory.NETWORK_ERROR, ErrorCategory.RATE_LIMITED, ErrorCategory.SOURCE_UNAVAILABLE}
)


def _retryable(error: SourceRequestError) -> bool:
    """ADR-0005 table: network errors, 429 and 5xx; never other 4xx, refusals or redirects."""
    if error.category is ErrorCategory.SOURCE_UNAVAILABLE:
        return error.status is not None and error.status >= 500
    return error.category in RETRYABLE


def backoff_delay(attempt: int, rng: random.Random) -> float:
    """Delay before retry `attempt` (1-based): 2 s * 2^(n-1), then * U(0.5, 1.0)."""
    return BASE_DELAY_SECONDS * 2.0 ** (attempt - 1) * rng.uniform(0.5, 1.0)


class BudgetedClient:
    def __init__(
        self,
        client: SourceClient,
        budget: Budget,
        *,
        stop_event: threading.Event,
        monotonic: Callable[[], float],
        wall_clock: Callable[[], datetime],
        rng: random.Random,
        wait: Callable[[float], bool] | None = None,
    ) -> None:
        self._client, self._budget, self._stop = client, budget, stop_event
        self._monotonic, self._wall_clock, self._rng = monotonic, wall_clock, rng
        self._wait = wait or stop_event.wait
        self._started = monotonic()
        self.deferred_until: datetime | None = None  # persisted as `next_allowed_at`
        self.host_pause: HostPaused | None = None  # set by another run on the same host
        self.last_sent_at: datetime | None = None  # when the last request went out
        client.on_send = self._note_sent
        client.bind_stop(stop_event)
        client.request_cap = budget.max_requests

    def _note_sent(self) -> None:
        self.last_sent_at = self._wall_clock()

    @property
    def requests_sent(self) -> int:
        return self._client.requests_sent

    def time_left(self) -> float:
        return self._budget.max_duration_seconds - (self._monotonic() - self._started)

    def check_budgets(self) -> None:
        if self._stop.is_set():
            raise RunStopped(StopReason.SHUTDOWN)
        if self.host_pause is not None:
            raise self.host_pause
        if self.deferred_until is not None:  # refused, or asked to wait: no more requests
            raise SourceRequestError(
                ErrorCategory.RATE_LIMITED, f"source deferred until {self.deferred_until}"
            )
        if self._client.requests_sent >= self._budget.max_requests:
            raise RunStopped(StopReason.REQUEST_BUDGET)
        if self.time_left() <= 0:
            raise RunStopped(StopReason.TIME_BUDGET)

    def get(self, path: str, params: Mapping[str, str] | None = None) -> bytes:
        attempt = 0
        while True:
            attempt += 1
            self.check_budgets()
            try:
                return self._client.get(path, params)
            except RequestInterrupted as interrupted:
                raise RunStopped(StopReason.SHUTDOWN) from interrupted
            except RequestBudgetSpent as spent:
                raise RunStopped(StopReason.REQUEST_BUDGET) from spent
            except HostPaused as paused:
                self.host_pause = paused
                raise
            except SourceRequestError as error:
                if error.category is ErrorCategory.ACCESS_BLOCKED:
                    self._defer(self._wall_clock() + REFUSAL_PAUSE)
                if not _retryable(error):
                    raise
                # A long `Retry-After` ends the run as RATE_LIMITED on any attempt, the last one
                # too: the source asked to wait, whatever the status (ADR-0010 section 1).
                if attempt == MAX_ATTEMPTS and not self._too_long(error):
                    raise
                self._back_off(attempt, error)

    def _too_long(self, error: SourceRequestError) -> bool:
        retry_after = error.retry_after
        return retry_after is not None and (
            retry_after > MAX_RETRY_AFTER_SECONDS or retry_after > self.time_left()
        )

    def _defer_if_too_long(self, error: SourceRequestError) -> None:
        if error.retry_after is None or not self._too_long(error):
            return
        cap = MAX_DEFERRAL.total_seconds()
        if error.retry_after > cap:  # untrusted header: capped, and the cap is logged
            log.warning(
                "collector.retry_after.capped",
                extra={
                    "retry_after_seconds": str(error.retry_after),
                    "cap_seconds": cap,
                },  # may be inf
            )
        # Clamp before building the timedelta: a huge header must not overflow it.
        self._defer(self._wall_clock() + timedelta(seconds=min(error.retry_after, cap)))

    def _defer(self, until: datetime) -> None:
        """No more requests in this run, nor in any other run on the host (ADR-0010 section 1)."""
        self.deferred_until = until
        self._client.pause_host(until)

    def _back_off(self, attempt: int, error: SourceRequestError) -> None:
        delay = backoff_delay(attempt, self._rng)
        if error.retry_after is not None:
            if self._too_long(error):
                self._defer_if_too_long(error)
                raise SourceRequestError(
                    ErrorCategory.RATE_LIMITED,
                    f"Retry-After {min(error.retry_after, 1e9):.0f} s is too long to wait",
                    status=error.status,
                    retry_after=error.retry_after,
                ) from error
            delay = max(error.retry_after, delay)  # never shortened
        if delay > self.time_left():
            raise RunStopped(StopReason.TIME_BUDGET) from error
        if self._wait(delay):
            raise RunStopped(StopReason.SHUTDOWN) from error
