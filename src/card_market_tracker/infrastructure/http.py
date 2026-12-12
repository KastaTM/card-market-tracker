"""Outbound HTTP for sources (threat model "External responses", contract AC-12).

One client per source. Every request: HTTPS only, TLS verified, a timeout, a
maximum response size, an honest User-Agent and the source's minimum interval
between requests. Redirects are followed by hand, at most `max_redirects`, and
only to HTTPS hosts whose every address is public (no private, loopback or
link-local target). The host check runs before httpx connects; a DNS answer that
changes in between (rebinding) is a residual risk noted in the threat model.
"""

from __future__ import annotations

import ipaddress
import socket
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass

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


class SourceRequestError(Exception):
    """A request failed; `category` is the `error_category` to log."""

    def __init__(self, category: ErrorCategory, message: str, *, status: int | None = None):
        super().__init__(message)
        self.category = category
        self.status = status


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
    ) -> None:
        if not policy.base_url.startswith("https://"):
            raise ValueError("sources are reached over HTTPS only")
        self._policy = policy
        self._resolver = resolver
        self._clock = clock
        self._sleep = sleep
        self._last_request: float | None = None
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

    def close(self) -> None:
        self._http.close()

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
        for _hop in range(self._policy.max_redirects + 1):
            self._check_public(url)
            self._wait_turn()
            try:
                with self._http.stream("GET", url) as response:
                    if response.is_redirect:
                        url = self._next_url(response)
                        continue
                    self._check_status(response)
                    return self._read_capped(response)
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
        if self._last_request is not None:
            wait = self._last_request + self._policy.min_interval_seconds - self._clock()
            if wait > 0:
                self._sleep(wait)
        self._last_request = self._clock()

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
    def _check_status(response: httpx.Response) -> None:
        status = response.status_code
        if 200 <= status < 300:
            return
        if status == 429:
            category = ErrorCategory.RATE_LIMITED
        elif status in (401, 403):  # ADR-0005: a refusal to serve us, never worked around (§10)
            category = ErrorCategory.ACCESS_BLOCKED
        else:
            category = ErrorCategory.SOURCE_UNAVAILABLE
        raise SourceRequestError(category, f"HTTP {status}: {response.url}", status=status)

    def _read_capped(self, response: httpx.Response) -> bytes:
        limit = self._policy.max_response_bytes
        declared = response.headers.get("content-length")
        if declared is not None and declared.isdigit() and int(declared) > limit:
            raise SourceRequestError(
                ErrorCategory.INVALID_PAYLOAD, f"response larger than {limit} bytes"
            )
        body = bytearray()
        for chunk in response.iter_bytes():
            body += chunk
            if len(body) > limit:
                raise SourceRequestError(
                    ErrorCategory.INVALID_PAYLOAD, f"response larger than {limit} bytes"
                )
        return bytes(body)
