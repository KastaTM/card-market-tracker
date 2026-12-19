"""Outbound HTTP for sources (threat model "External responses", contract AC-12).

One client per source. Every request: HTTPS only, TLS verified, a timeout, a
maximum response size, an honest User-Agent and the source's minimum interval
between requests. Redirects are followed by hand, at most `max_redirects`, and
only to HTTPS hosts whose every address is public (no private, loopback or
link-local target). The host check runs before httpx connects; a DNS answer that
changes in between (rebinding) is a residual risk noted in the threat model.

ADR-0005 additions: a total deadline per request (redirects and body read
included); `Retry-After` on 429/503 is parsed onto the error; the minimum interval
is kept by a per-host limiter that clients of one host share, and its wait ends at
once when a bound stop event is set (`RequestInterrupted`).
"""

from __future__ import annotations

import ipaddress
import re
import socket
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime

import httpx

from card_market_tracker.infrastructure.logging import ErrorCategory
from card_market_tracker.infrastructure.metrics import CATALOG, Counter

Resolver = Callable[[str], list[str]]


def resolve_host(host: str) -> list[str]:
    """Every address `host` resolves to (IPv4 and IPv6)."""
    infos = socket.getaddrinfo(host, 443, proto=socket.IPPROTO_TCP)
    return sorted({str(info[4][0]) for info in infos})


@dataclass(frozen=True, kw_only=True)
class HttpPolicy:
    source: str
    base_url: str
    user_agent: str
    timeout_seconds: float = 10.0
    max_response_bytes: int = 2_000_000
    min_interval_seconds: float = 1.0
    max_redirects: int = 3
    deadline_seconds: float = 30.0  # total per request: every hop and the capped body read


class SourceRequestError(Exception):
    """A request failed; `category` is the `error_category` to log."""

    def __init__(
        self,
        category: ErrorCategory,
        message: str,
        *,
        status: int | None = None,
        retry_after: float | None = None,
    ):
        super().__init__(message)
        self.category = category
        self.status = status
        self.retry_after = retry_after  # seconds, from an untrusted header (429/503 only)


class RequestInterrupted(Exception):
    """A wait inside the client ended because the bound stop event was set."""


class HostPaused(Exception):
    """Another run was refused or deferred by this host (ADR-0010 section 1): no request."""

    category = ErrorCategory.RATE_LIMITED

    def __init__(self, host: str, blocked_by: str, until: datetime) -> None:
        super().__init__(f"{host} is paused until {until.isoformat()}, set by {blocked_by}")
        self.host, self.blocked_by, self.until = host, blocked_by, until


class RequestBudgetSpent(Exception):
    """`request_cap` hops were sent: no further hop, redirects included."""


_DELTA_SECONDS = re.compile(r"[0-9]+")  # may parse as inf: callers clamp


def parse_retry_after(value: str | None, now: datetime) -> float | None:
    """Seconds from a `Retry-After` header (delta-seconds or an HTTP date), or None."""
    if value is None:
        return None
    value = value.strip()
    if _DELTA_SECONDS.fullmatch(value):  # ASCII digits only: `str.isdigit` accepts "²"
        return float(value)
    try:
        when = parsedate_to_datetime(value)
    except (TypeError, ValueError, IndexError, OverflowError):
        return None
    if when.tzinfo is None:
        return None
    return max(0.0, (when - now).total_seconds())


REFUSAL_PAUSE = timedelta(hours=24)  # after one 401 or 403 (ADR-0010 section 1)


@dataclass(frozen=True)
class _Pause:
    until: datetime
    source: str
    owner: object  # the client that set it: its own run is already ending


class HostLimiter:
    """Minimum interval between requests per host, shared by every client of that host, and
    the host's pause: a refusal or a long `Retry-After` seen by one run stops the others.

    Thread-safe: a caller reserves its slot under the lock and waits outside it. The pause
    only stops runs in flight; whether a run starts is read from `source_health`.
    """

    def __init__(self) -> None:
        self._next: dict[str, float] = {}
        self._paused: dict[str, _Pause] = {}
        self._lock = threading.Lock()

    def pause(self, host: str, until: datetime, source: str, owner: object) -> None:
        """A later release time wins; an earlier one never shortens the pause."""
        with self._lock:
            current = self._paused.get(host)
            if current is None or until > current.until:
                self._paused[host] = _Pause(until, source, owner)

    def check_pause(self, host: str, now: datetime, owner: object) -> None:
        with self._lock:
            pause = self._paused.get(host)
        if pause is not None and pause.owner is not owner and now < pause.until:
            raise HostPaused(host, pause.source, pause.until)

    def reserve(self, host: str, interval: float, now: float) -> float:
        """Seconds to wait before this request may go out."""
        with self._lock:
            slot = max(now, self._next.get(host, now))
            self._next[host] = slot + interval
            return slot - now


HOST_LIMITER = HostLimiter()  # the process-wide limiter production clients share


def _counter(name: str) -> Counter:
    metric = CATALOG[name]
    if not isinstance(metric, Counter):
        raise TypeError(f"{name} is not a counter")
    return metric


class SourceClient:
    def __init__(
        self,
        policy: HttpPolicy,
        *,
        transport: httpx.BaseTransport | None = None,
        resolver: Resolver = resolve_host,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        limiter: HostLimiter | None = None,
        wall_clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        if not policy.base_url.startswith("https://"):
            raise ValueError("sources are reached over HTTPS only")
        self._policy = policy
        self._resolver = resolver
        self._clock = clock
        self._sleep = sleep
        self._wall_clock = wall_clock
        self._limiter = limiter or HostLimiter()
        self._stop: threading.Event | None = None
        self.requests_sent = 0  # every hop, for the request budget (ADR-0005)
        self.request_cap: int | None = None  # checked before every hop, redirects included
        self.on_send: Callable[[], None] = lambda: None  # right before every hop
        self._http = httpx.Client(
            base_url=policy.base_url,
            headers={
                "User-Agent": policy.user_agent,
                "Accept": "application/json",
                # No compression: the size cap then counts bytes on the wire,
                # so a small compressed body cannot expand past it.
                "Accept-Encoding": "identity",
            },
            timeout=httpx.Timeout(policy.timeout_seconds),
            verify=True,
            follow_redirects=False,
            # Ignore proxy, CA bundle and netrc credentials from the environment: a
            # proxy would bypass the public-address check, a CA would weaken TLS.
            trust_env=False,
            transport=transport,
        )

    @property
    def host(self) -> str:
        return self._http.base_url.host

    def pause_host(self, until: datetime) -> None:
        """Stop every other run on this host before its next request."""
        self._limiter.pause(self.host, until, self._policy.source, self)

    def close(self) -> None:
        self._http.close()

    def bind_stop(self, stop: threading.Event) -> None:
        """Make every wait in this client end at once when `stop` is set."""
        self._stop = stop

    def __enter__(self) -> SourceClient:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def get(self, path: str, params: Mapping[str, str] | None = None) -> bytes:
        """The body of a 2xx response, or `SourceRequestError`."""
        source = self._policy.source
        _counter("provider_requests_total").inc(source=source)
        try:
            return self._get(path, params)
        except SourceRequestError as error:
            _counter("provider_errors_total").inc(source=source, category=error.category)
            raise

    def _get(self, path: str, params: Mapping[str, str] | None) -> bytes:
        url = self._http.build_request("GET", path, params=params).url
        deadline = self._clock() + self._policy.deadline_seconds
        for _hop in range(self._policy.max_redirects + 1):
            if self.request_cap is not None and self.requests_sent >= self.request_cap:
                raise RequestBudgetSpent(f"request budget of {self.request_cap} spent")
            self._check_public(url)
            self._wait_turn()
            # After the wait, so a refusal that arrived meanwhile also stops this request.
            self._limiter.check_pause(self.host, self._wall_clock(), self)
            self._check_deadline(deadline, url)
            self.requests_sent += 1
            self.on_send()
            # Each hop's per-operation timeout never runs past the total deadline.
            remaining = max(0.001, min(self._policy.timeout_seconds, deadline - self._clock()))
            try:
                with self._http.stream("GET", url, timeout=httpx.Timeout(remaining)) as response:
                    if response.is_redirect:
                        url = self._next_url(response)
                        continue
                    self._check_status(response, self._wall_clock())
                    return self._read_capped(response, deadline)
            except httpx.TimeoutException as error:
                raise SourceRequestError(ErrorCategory.NETWORK_ERROR, f"timeout: {url}") from error
            except httpx.TransportError as error:
                raise SourceRequestError(
                    ErrorCategory.NETWORK_ERROR, f"{type(error).__name__}: {url}"
                ) from error
            except httpx.DecodingError as error:
                raise SourceRequestError(
                    ErrorCategory.INVALID_PAYLOAD, f"undecodable body: {url}"
                ) from error
            except (httpx.HTTPError, httpx.InvalidURL) as error:
                raise SourceRequestError(
                    ErrorCategory.SOURCE_UNAVAILABLE, f"{type(error).__name__}: {url}"
                ) from error
        raise SourceRequestError(ErrorCategory.SOURCE_UNAVAILABLE, f"too many redirects: {url}")

    def _wait_turn(self) -> None:
        host = self.host
        wait = self._limiter.reserve(host, self._policy.min_interval_seconds, self._clock())
        if wait > 0:
            if self._stop is None:
                self._sleep(wait)
            elif self._stop.wait(wait):
                raise RequestInterrupted(f"stopped while waiting for {host}")
        elif self._stop is not None and self._stop.is_set():
            raise RequestInterrupted(f"stopped before a request to {host}")

    def _check_deadline(self, deadline: float, url: httpx.URL) -> None:
        if self._clock() > deadline:
            raise SourceRequestError(
                ErrorCategory.NETWORK_ERROR, f"request deadline exceeded: {url}"
            )

    def _check_public(self, url: httpx.URL) -> None:
        if url.scheme != "https":
            raise SourceRequestError(ErrorCategory.SOURCE_UNAVAILABLE, f"not HTTPS: {url}")
        host = url.host
        try:
            addresses = [ipaddress.ip_address(host)]
        except ValueError:
            try:
                addresses = [ipaddress.ip_address(a) for a in self._resolver(host)]
            except (OSError, UnicodeError) as error:  # UnicodeError: invalid IDNA host
                raise SourceRequestError(
                    ErrorCategory.NETWORK_ERROR, f"cannot resolve {host}"
                ) from error
        if not addresses or not all(a.is_global for a in addresses):
            raise SourceRequestError(
                ErrorCategory.SOURCE_UNAVAILABLE, f"refused non-public address for {host}"
            )

    @staticmethod
    def _next_url(response: httpx.Response) -> httpx.URL:
        location = response.headers.get("location")
        if not location:
            raise SourceRequestError(
                ErrorCategory.SOURCE_UNAVAILABLE,
                "redirect without Location",
                status=response.status_code,
            )
        return response.url.join(location)

    @staticmethod
    def _check_status(response: httpx.Response, now: datetime) -> None:
        status = response.status_code
        if 200 <= status < 300:
            return
        if status == 429:
            category = ErrorCategory.RATE_LIMITED
        elif status in (401, 403):  # ADR-0005: a refusal to serve us, never worked around (§10)
            category = ErrorCategory.ACCESS_BLOCKED
        else:
            category = ErrorCategory.SOURCE_UNAVAILABLE
        retry_after = None
        if status in (429, 503):
            retry_after = parse_retry_after(response.headers.get("retry-after"), now)
        raise SourceRequestError(
            category, f"HTTP {status}: {response.url}", status=status, retry_after=retry_after
        )

    def _read_capped(self, response: httpx.Response, deadline: float) -> bytes:
        limit = self._policy.max_response_bytes
        declared = response.headers.get("content-length")
        if declared is not None and _DELTA_SECONDS.fullmatch(declared) and int(declared) > limit:
            raise SourceRequestError(
                ErrorCategory.INVALID_PAYLOAD, f"response larger than {limit} bytes"
            )
        body = bytearray()
        for chunk in response.iter_bytes():
            self._check_deadline(deadline, response.url)
            body += chunk
            if len(body) > limit:
                raise SourceRequestError(
                    ErrorCategory.INVALID_PAYLOAD, f"response larger than {limit} bytes"
                )
        return bytes(body)
