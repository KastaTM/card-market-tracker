"""AC-12: the source client's limits, all through a mock transport (no network)."""

from __future__ import annotations

import socket
import threading
from collections.abc import Callable, Iterator

import httpx
import pytest

from card_market_tracker.infrastructure.http import (
    HostLimiter,
    HttpPolicy,
    RequestInterrupted,
    SourceClient,
    SourceRequestError,
)
from card_market_tracker.infrastructure.logging import ErrorCategory
from card_market_tracker.infrastructure.metrics import CATALOG, Counter
from tests.conftest import NetworkAccessError

PUBLIC = "104.18.0.10"
Handler = Callable[[httpx.Request], httpx.Response]


def policy(**overrides: object) -> HttpPolicy:
    values: dict[str, object] = {
        "source": "testsource",
        "base_url": "https://api.example.org/v2",
        "user_agent": "card-market-tracker/test (personal catalog sync)",
        "timeout_seconds": 2.0,
        "max_response_bytes": 1000,
        "min_interval_seconds": 1.0,
    }
    values.update(overrides)
    return HttpPolicy(**values)  # type: ignore[arg-type]


class FakeClock:
    def __init__(self) -> None:
        self.now = 100.0
        self.slept: list[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.slept.append(round(seconds, 3))
        self.now += seconds


def client(
    handler: Handler,
    *,
    resolver: Callable[[str], list[str]] = lambda _host: [PUBLIC],
    clock: FakeClock | None = None,
    **overrides: object,
) -> SourceClient:
    clock = clock or FakeClock()
    return SourceClient(
        policy(**overrides),
        transport=httpx.MockTransport(handler),
        resolver=resolver,
        clock=clock,
        sleep=clock.sleep,
    )


def counter(name: str) -> Counter:
    metric = CATALOG[name]
    assert isinstance(metric, Counter)
    return metric


def test_client_sends_user_agent() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, content=b"[]")

    with client(handler) as c:
        assert c.get("/en/sets") == b"[]"
    assert seen[0].headers["user-agent"] == "card-market-tracker/test (personal catalog sync)"
    assert str(seen[0].url) == "https://api.example.org/v2/en/sets"


def test_client_enforces_timeout_and_size_limit() -> None:
    def slow(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out", request=request)

    with client(slow) as c, pytest.raises(SourceRequestError) as timeout:
        c.get("/en/sets")
    assert timeout.value.category is ErrorCategory.NETWORK_ERROR

    big = b"x" * 1001
    for headers in ({"content-length": "1001"}, {}):
        body = big if headers else None

        def large(
            _request: httpx.Request, headers: dict[str, str] = headers, body: bytes | None = body
        ) -> httpx.Response:
            if body is None:  # declared size
                return httpx.Response(200, headers=headers, content=big)
            return httpx.Response(200, stream=httpx.ByteStream(body))

        with client(large) as c, pytest.raises(SourceRequestError) as too_big:
            c.get("/en/sets")
        assert too_big.value.category is ErrorCategory.INVALID_PAYLOAD


def test_timeout_is_configured_on_the_client() -> None:
    timeouts: list[dict[str, float | None]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        timeouts.append(request.extensions["timeout"])
        return httpx.Response(200, content=b"{}")

    with client(handler, timeout_seconds=3.5) as c:
        c.get("/x")
    assert set(timeouts[0].values()) == {3.5}


@pytest.mark.parametrize(
    "target",
    [
        "https://127.0.0.1/x",
        "https://10.0.0.5/x",
        "https://192.168.1.1/x",
        "https://169.254.169.254/latest/meta-data",
        "https://[::1]/x",
        "https://internal.example.org/x",  # resolves to a private address
        "http://api.example.org/x",  # downgrade to plain HTTP
    ],
)
def test_client_rejects_private_redirect(target: str) -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        return httpx.Response(302, headers={"location": target})

    def resolver(host: str) -> list[str]:
        return ["10.1.2.3"] if host == "internal.example.org" else [PUBLIC]

    with client(handler, resolver=resolver) as c, pytest.raises(SourceRequestError) as refused:
        c.get("/en/sets")
    assert refused.value.category is ErrorCategory.SOURCE_UNAVAILABLE
    assert calls == ["https://api.example.org/v2/en/sets"]  # the target is never contacted


def test_public_redirect_is_followed_within_the_limit() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v2/old":
            return httpx.Response(301, headers={"location": "/v2/new"})
        return httpx.Response(200, content=b"ok")

    with client(handler) as c:
        assert c.get("/old") == b"ok"

    def loop(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"location": "/v2/again"})

    with client(loop) as c, pytest.raises(SourceRequestError, match="too many redirects"):
        c.get("/again")


def test_host_resolving_partly_private_is_refused() -> None:
    with (
        client(lambda _r: httpx.Response(200), resolver=lambda _h: [PUBLIC, "10.0.0.1"]) as c,
        pytest.raises(SourceRequestError, match="non-public"),
    ):
        c.get("/x")


def test_unresolvable_host_is_a_network_error() -> None:
    def resolver(_host: str) -> list[str]:
        raise socket.gaierror("no such host")

    with (
        client(lambda _r: httpx.Response(200), resolver=resolver) as c,
        pytest.raises(SourceRequestError) as error,
    ):
        c.get("/x")
    assert error.value.category is ErrorCategory.NETWORK_ERROR


def test_https_only() -> None:
    with pytest.raises(ValueError, match="HTTPS"):
        SourceClient(policy(base_url="http://api.example.org"))


@pytest.mark.parametrize(
    ("status", "category"),
    [
        (429, ErrorCategory.RATE_LIMITED),
        (503, ErrorCategory.SOURCE_UNAVAILABLE),
        (404, ErrorCategory.SOURCE_UNAVAILABLE),
        (401, ErrorCategory.ACCESS_BLOCKED),
        (403, ErrorCategory.ACCESS_BLOCKED),
    ],
)
def test_error_status_maps_to_category(status: int, category: ErrorCategory) -> None:
    errors_before = counter("provider_errors_total").value(
        source="testsource", category=category.value
    )
    with client(lambda _r: httpx.Response(status)) as c, pytest.raises(SourceRequestError) as error:
        c.get("/x")
    assert (error.value.category, error.value.status) == (category, status)
    after = counter("provider_errors_total").value(source="testsource", category=category.value)
    assert after == errors_before + 1


def test_transport_error_is_a_network_error() -> None:
    def broken(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    with client(broken) as c, pytest.raises(SourceRequestError) as error:
        c.get("/x")
    assert error.value.category is ErrorCategory.NETWORK_ERROR


def test_rate_limit_spaces_requests() -> None:
    clock = FakeClock()
    requests_before = counter("provider_requests_total").value(source="testsource")
    with client(lambda _r: httpx.Response(200, content=b"{}"), clock=clock) as c:
        c.get("/a")
        clock.now += 0.25
        c.get("/b")
        c.get("/c")
    assert clock.slept == [0.75, 1.0]
    assert counter("provider_requests_total").value(source="testsource") == requests_before + 3


def test_no_network_in_tests() -> None:
    with pytest.raises(NetworkAccessError):
        socket.getaddrinfo("api.tcgdex.net", 443)
    with pytest.raises(NetworkAccessError):
        socket.create_connection(("api.tcgdex.net", 443))
    with socket.socket() as raw, pytest.raises(NetworkAccessError):
        raw.connect(("192.0.2.1", 443))


def test_environment_proxy_and_ca_settings_are_ignored(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HTTPS_PROXY", "http://10.0.0.1:3128")
    monkeypatch.setenv("SSL_CERT_FILE", "/tmp/untrusted-ca-bundle")
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, content=b"{}")

    with client(handler) as c:
        assert c._http.trust_env is False
        c.get("/x")
    assert seen[0].headers["accept-encoding"] == "identity"


def test_undecodable_body_is_invalid_payload() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"content-encoding": "gzip"}, content=b"not gzip")

    with client(handler) as c, pytest.raises(SourceRequestError) as error:
        c.get("/x")
    assert error.value.category is ErrorCategory.INVALID_PAYLOAD


def test_malformed_redirect_target_is_refused() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"location": "https://[not-an-ip/x"})

    with client(handler) as c, pytest.raises(SourceRequestError) as error:
        c.get("/x")
    assert error.value.category is ErrorCategory.SOURCE_UNAVAILABLE


def test_invalid_idna_host_is_a_network_error() -> None:
    def resolver(_host: str) -> list[str]:
        raise UnicodeError("label too long")

    with (
        client(lambda _r: httpx.Response(200), resolver=resolver) as c,
        pytest.raises(SourceRequestError) as error,
    ):
        c.get("/x")
    assert error.value.category is ErrorCategory.NETWORK_ERROR


# --- INC-02-03b: SourceClient hardening (ADR-0005) ---


@pytest.mark.parametrize(
    ("header", "expected"),
    [("120", 120.0), ("0", 0.0), ("soon", None), ("-5", None), ("\u00b2", None), ("9" * 40, 1e40)],
)
def test_retry_after_is_attached_to_the_error(header: str, expected: float | None) -> None:
    with (
        client(
            lambda _r: httpx.Response(429, headers={"Retry-After": header.encode("latin-1")})
        ) as c,
        pytest.raises(SourceRequestError) as error,
    ):
        c.get("/x")
    assert error.value.retry_after == expected


def test_retry_after_ignored_on_other_statuses() -> None:
    with (
        client(lambda _r: httpx.Response(500, headers={"Retry-After": "60"})) as c,
        pytest.raises(SourceRequestError) as error,
    ):
        c.get("/x")
    assert error.value.retry_after is None


def test_total_deadline_covers_a_slow_body() -> None:
    clock = FakeClock()

    class SlowStream(httpx.SyncByteStream):
        def __iter__(self) -> Iterator[bytes]:
            for _ in range(5):
                clock.now += 10.0  # each chunk arrives within the per-operation timeout
                yield b"x"

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, stream=SlowStream())

    with (
        client(handler, clock=clock, deadline_seconds=30.0) as c,
        pytest.raises(SourceRequestError) as error,
    ):
        c.get("/x")
    assert error.value.category is ErrorCategory.NETWORK_ERROR
    assert "deadline" in str(error.value)


def test_hosts_share_one_limiter() -> None:
    clock = FakeClock()
    limiter = HostLimiter()

    def make() -> SourceClient:
        return SourceClient(
            policy(),
            transport=httpx.MockTransport(lambda _r: httpx.Response(200)),
            resolver=lambda _h: [PUBLIC],
            clock=clock,
            sleep=clock.sleep,
            limiter=limiter,
        )

    with make() as first, make() as second:
        first.get("/a")
        second.get("/b")  # another source on the same host waits its turn
    assert clock.slept == [1.0]


def test_minimum_interval_wait_is_interruptible() -> None:
    clock = FakeClock()
    stop = threading.Event()
    with client(lambda _r: httpx.Response(200), clock=clock) as c:
        c.bind_stop(stop)
        c.get("/a")
        stop.set()
        with pytest.raises(RequestInterrupted):
            c.get("/b")


def test_requests_sent_counts_redirect_hops() -> None:
    responses = iter(
        [
            httpx.Response(302, headers={"location": "https://api.example.org/v2/y"}),
            httpx.Response(200),
        ]
    )
    with client(lambda _r: next(responses), min_interval_seconds=0) as c:
        c.get("/x")
        assert c.requests_sent == 2
