"""P03 AC-09: a block or a deferral stops every source on the host (ADR-0010 section 1).

Written from the ADR, not from the code. `tcgdex` and `tcgdex-market` share one host; the
refusals are answers of the mock transport, and every run goes through `cmt`.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy.exc import OperationalError

from card_market_tracker import cli
from card_market_tracker.infrastructure.db.engine import create_db_engine, database_path
from card_market_tracker.infrastructure.db.source_health import SqlSourceHealthStore
from card_market_tracker.infrastructure.metrics import CATALOG as METRICS
from card_market_tracker.infrastructure.metrics import Counter
from card_market_tracker.infrastructure.sources.health import (
    DisabledReason,
    HealthState,
    SourceHealth,
)
from tests.integration.conftest import FakeTcgdex
from tests.integration.test_market_fetch import events
from tests.integration.test_market_schedule import (
    CARDS,
    CATALOG,
    DAY,
    DUE,
    HOUR,
    MARKET,
    MINUTE,
    SETS,
    TICK,
    World,
    lost,
    no_network,
)

HOST = "api.tcgdex.net"
LONG_WAIT = {"Retry-After": "3600"}
BOTH_WAYS = pytest.mark.parametrize(("first", "other"), [(MARKET, CATALOG), (CATALOG, MARKET)])


@pytest.fixture
def world(
    fake: FakeTcgdex,
    data_dir: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> World:
    caplog.set_level(logging.INFO)
    return World(fake, data_dir, tmp_path, monkeypatch)


def run(world: World, source: str) -> int:
    """One manual run of a source."""
    if source == MARKET:
        return world.fetch()
    return world.cmt("catalog", "import", "--source", CATALOG, "--set", "me06")


def refused(world: World, source: str, status: int = 403) -> None:
    """One run that the host refuses at its first request."""
    world.refusals[source] = (status, {})
    world.clear()
    assert run(world, source) == cli.EXIT_UNHEALTHY
    assert len(world.paths(source)) == 1  # a refusal is never retried
    world.refusals.clear()


def stopped_at_the_gate(world: World, source: str) -> None:
    """No request, no client, and nothing written: neither health nor metrics."""

    def seen() -> tuple[object, ...]:
        counted = ("collector_runs_total", "provider_requests_total")
        totals = [counter(name).value(source=source) for name in counted]
        return (world.health(source), world.state(source), *totals)

    before = seen()
    world.clear()
    assert run(world, source) == cli.EXIT_UNHEALTHY
    assert (world.asked, world.clients) == ([], [])
    assert seen() == before


def counter(name: str) -> Counter:
    metric = METRICS[name]
    assert isinstance(metric, Counter)
    return metric


def store(world: World, health: SourceHealth) -> None:
    engine = create_db_engine(database_path(world.data))
    try:
        SqlSourceHealthStore(engine).save(health)
    finally:
        engine.dispose()


def is_blocked(world: World, source: str) -> bool:
    return world.health(source).disabled_reason is DisabledReason.ACCESS_BLOCKED


# -- the persisted gate ----------------------------------------------------------------------


@BOTH_WAYS
def test_blocked_host_stops_every_source_on_it(
    world: World, caplog: pytest.LogCaptureFixture, first: str, other: str
) -> None:
    refused(world, first)
    world.now += DAY + HOUR
    refused(world, first)
    assert is_blocked(world, first)
    world.now += 30 * DAY  # no cool-down is left, and time never lifts a block
    caplog.clear()
    stopped_at_the_gate(world, other)
    (gate,) = events(caplog, "collector.run.host_blocked")
    assert (gate["source"], gate["host"], gate["blocked_by"]) == (other, HOST, first)
    assert gate["error_category"] == "ACCESS_BLOCKED"
    assert not events(caplog, "collector.run.started")
    stopped_at_the_gate(world, first)

    # Only enabling the disabled source releases the host.
    assert world.cmt("sources", "enable", other) == cli.EXIT_OK
    stopped_at_the_gate(world, other)
    assert world.cmt("sources", "enable", first) == cli.EXIT_OK
    assert run(world, other) == cli.EXIT_OK
    assert run(world, first) == cli.EXIT_OK


@BOTH_WAYS
def test_deferred_host_defers_every_source_on_it(
    world: World, caplog: pytest.LogCaptureFixture, first: str, other: str
) -> None:
    world.refusals[first] = (429, LONG_WAIT)
    assert run(world, first) == cli.EXIT_UNHEALTHY
    world.refusals.clear()
    assert world.health(first).next_allowed_at == DUE + HOUR
    world.now = DUE + HOUR - timedelta(seconds=1)
    caplog.clear()
    stopped_at_the_gate(world, other)
    (gate,) = events(caplog, "collector.run.deferred")
    assert (gate["source"], gate["host"], gate["blocked_by"]) == (other, HOST, first)
    assert gate["error_category"] == "RATE_LIMITED"
    stopped_at_the_gate(world, first)
    assert world.health(other).next_allowed_at is None  # only the refused source's row holds it
    world.now = DUE + HOUR
    assert run(world, other) == cli.EXIT_OK
    assert run(world, first) == cli.EXIT_OK


@BOTH_WAYS
@pytest.mark.parametrize("status", [401, 403])
def test_one_refusal_stops_the_host_for_24_hours(
    world: World, first: str, other: str, status: int
) -> None:
    refused(world, first, status)
    health = world.health(first)
    assert health.next_allowed_at == DUE + DAY
    assert health.disabled_reason is None and health.state != "DISABLED"
    world.now = DUE + DAY - timedelta(seconds=1)
    stopped_at_the_gate(world, other)
    stopped_at_the_gate(world, first)
    world.now = DUE + DAY
    assert run(world, other) == cli.EXIT_OK


# -- two refusals on the host ----------------------------------------------------------------


@BOTH_WAYS
def test_a_second_refusal_by_the_other_source_disables_it(
    world: World, caplog: pytest.LogCaptureFixture, first: str, other: str
) -> None:
    """Counted on the host, and `enable` does not reset it: the next refusal disables again."""
    refused(world, first)
    world.now += DAY + HOUR
    refused(world, other)
    assert is_blocked(world, other) and not is_blocked(world, first)
    (disabled,) = events(caplog, "system.SOURCE_DISABLED")
    assert disabled["source"] == other
    world.now += DAY + HOUR
    stopped_at_the_gate(world, first)

    assert world.cmt("sources", "enable", other) == cli.EXIT_OK
    refused(world, other)
    assert is_blocked(world, other)


@BOTH_WAYS
def test_a_success_on_the_host_between_two_refusals_resets_the_count(
    world: World, first: str, other: str
) -> None:
    refused(world, first)
    world.now += DAY + HOUR
    assert run(world, other) == cli.EXIT_OK
    world.now += DAY + HOUR
    refused(world, first)
    assert not is_blocked(world, first)
    assert world.health(first).next_allowed_at == world.now + DAY  # the cool-down, again


def test_another_failure_of_the_refused_source_resets_the_count(world: World) -> None:
    refused(world, MARKET)
    world.now += DAY + HOUR
    world.before = no_network
    assert run(world, MARKET) == cli.EXIT_UNHEALTHY
    world.before = lambda _path: None
    refused(world, CATALOG)
    assert not is_blocked(world, CATALOG)


# -- what the Owner does ---------------------------------------------------------------------


def test_enable_releases_the_deferrals_of_the_whole_host(world: World) -> None:
    refused(world, MARKET)
    stopped_at_the_gate(world, CATALOG)
    assert world.cmt("sources", "enable", CATALOG) == cli.EXIT_OK
    assert world.health(MARKET).next_allowed_at is None
    assert run(world, CATALOG) == cli.EXIT_OK
    assert run(world, MARKET) == cli.EXIT_OK


def test_a_source_the_owner_disabled_blocks_only_itself(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    assert world.cmt("sources", "disable", CATALOG) == cli.EXIT_OK
    assert status(world, capsys)[MARKET]["host_blocked_by"] is None
    assert run(world, MARKET) == cli.EXIT_OK
    stopped_at_the_gate(world, CATALOG)


def status(world: World, capsys: pytest.CaptureFixture[str]) -> dict[str, dict[str, Any]]:
    capsys.readouterr()
    assert world.cmt("sources", "status") == cli.EXIT_OK
    return {row["source_id"]: row for row in json.loads(capsys.readouterr().out)["sources"]}


def test_sources_status_names_the_host_and_what_blocks_it(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    rows = status(world, capsys)
    assert {row["host"] for row in rows.values()} == {HOST}
    assert {row["host_blocked_by"] for row in rows.values()} == {None}
    blocked = SourceHealth(CATALOG, state=HealthState.DISABLED, updated_at=DUE)
    store(world, replace(blocked, disabled_reason=DisabledReason.ACCESS_BLOCKED))
    assert status(world, capsys)[MARKET]["host_blocked_by"] == CATALOG


# -- runs in flight --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("answer", "category"), [((403, {}), "ACCESS_BLOCKED"), ((429, LONG_WAIT), "RATE_LIMITED")]
)
def test_a_refusal_stops_the_run_in_flight_on_the_same_host(
    world: World,
    caplog: pytest.LogCaptureFixture,
    answer: tuple[int, dict[str, str]],
    category: str,
) -> None:
    """Both start at 13:15. The catalog's first request is still waiting for its answer when
    the market is refused: it sends no other one, and its health shows no failure."""
    world.configure(catalog_at="13:15")
    world.refusals[MARKET] = answer
    catalog_waits = threading.Event()

    def before(path: str) -> None:
        if path == "en/sets/aa1":  # the market's first request
            assert catalog_waits.wait(5)
            return
        catalog_waits.set()
        deadline = time.monotonic() + 5
        while not events(caplog, "collector.run.failed") and time.monotonic() < deadline:
            time.sleep(0.001)

    world.before = before
    world.now = DUE - MINUTE
    world.serve(DUE + 8 * HOUR)
    assert (world.paths(MARKET), world.paths(CATALOG)) == (["en/sets/aa1"], ["en/sets"])
    first, stopped = events(caplog, "collector.run.failed")
    assert (first["source"], first["error_category"]) == (MARKET, category)
    assert (stopped["source"], stopped["error_category"]) == (CATALOG, "RATE_LIMITED")
    assert stopped["blocked_by"] == MARKET
    health = world.health(CATALOG)
    assert health.last_started_at is not None and health.last_finished_at is not None
    assert health.last_finished_at >= health.last_started_at  # not shown as interrupted
    assert health == SourceHealth(
        CATALOG,
        last_started_at=health.last_started_at,
        last_finished_at=health.last_finished_at,
        updated_at=health.updated_at,
    )
    for source in (MARKET, CATALOG):  # neither is resumed that day
        state = world.state(source)
        assert state is not None and state.attempts == 1 and state.closed_at is not None


def test_a_refusal_whose_health_write_failed_still_stops_the_host(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The gate sees nothing, so the next run starts; the flag in memory stops it before its
    first request. It expires: the same process asks again a day later."""
    update = SqlSourceHealthStore.update

    def failing(self: SqlSourceHealthStore, source_id: str, *args: Any, **kwargs: Any) -> Any:
        if source_id == MARKET and world.asked and world.now < DUE + HOUR:
            raise OperationalError("UPDATE", {}, Exception("disk I/O error"))
        return update(self, source_id, *args, **kwargs)

    monkeypatch.setattr(SqlSourceHealthStore, "update", failing)
    world.configure(catalog_at="13:20")
    world.refusals[MARKET] = (403, {})
    world.now = DUE - MINUTE
    world.serve(DUE + HOUR)
    assert world.health(MARKET).next_allowed_at is None  # nothing was stored
    assert world.paths(MARKET) == ["en/sets/aa1"] and world.paths(CATALOG) == []
    state = world.state(CATALOG)
    assert state is not None and state.attempts == 1 and state.closed_at is not None


def test_the_flag_in_memory_expires_with_the_cool_down(world: World) -> None:
    """One process, for two days: the flag must not outlive the 24 hours."""
    world.configure(catalog_at="13:20")
    world.refusals[MARKET] = (403, {})

    def before(_path: str) -> None:
        if world.now > DUE + HOUR:
            world.refusals.clear()

    world.before = before
    world.now = DUE - MINUTE
    world.serve(DUE + DAY + HOUR)
    assert world.times(CATALOG)[0] >= DUE + DAY
    assert world.cards() == CARDS
    assert world.health(CATALOG).last_success_at is not None


# -- what the scheduler does -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("answer", "waits"), [((403, {}), True), ((429, LONG_WAIT), False)], ids=["403", "429"]
)
def test_a_refusal_closes_the_period(
    world: World,
    caplog: pytest.LogCaptureFixture,
    answer: tuple[int, dict[str, str]],
    waits: bool,
) -> None:
    """The fifth request is refused, 5 minutes after the start. The missing sets wait for the
    next due time, even when the host is free again after an hour; the 24 hours of a 403 end
    just after that due time, which is then planned at the release."""

    def before(path: str) -> None:
        world.now += MINUTE
        if path == "en/cards/bb1-1":
            world.refusals[MARKET] = answer

    world.before = before
    world.now = DUE - MINUTE
    world.serve(DUE + 10 * HOUR)
    assert world.paths()[-1] == "en/cards/bb1-1" and len(world.paths()) == 5
    state = world.state()
    assert state is not None and state.attempts == 1 and state.closed_at is not None
    assert lost(caplog) == [(MARKET, DUE.isoformat(), ["bb1", "cc1"], logging.WARNING)]

    release = world.health().next_allowed_at
    assert release is not None and release > DUE + HOUR
    world.before = lambda _path: None
    world.refusals.clear()
    world.clear()
    caplog.clear()
    world.serve(DUE + DAY + 2 * HOUR)
    starts = release if waits else DUE + DAY
    assert world.cards() == CARDS
    assert starts <= world.times()[0] <= starts + TICK
    deferred = events(caplog, "schedule.deferred")
    assert [event["job"] for event in deferred] == ([MARKET] if waits else [])
    if waits:
        assert deferred[0]["next_allowed_at"] == release.isoformat()


def test_a_release_after_the_latest_start_is_a_gap(
    world: World, caplog: pytest.LogCaptureFixture
) -> None:
    """Deferred until 23:45 by the other source: the market waits for the next day's time."""
    store(
        world,
        SourceHealth(
            CATALOG,
            next_allowed_at=DUE.replace(hour=23, minute=45),
            updated_at=DUE - 2 * HOUR,
        ),
    )
    world.now = DUE - HOUR
    world.serve(DUE + DAY + HOUR)
    assert world.cards() == CARDS
    assert DUE + DAY <= world.times()[0] <= DUE + DAY + TICK
    assert lost(caplog) == [(MARKET, DUE.isoformat(), list(SETS), logging.WARNING)]
    state = world.state()
    assert state is not None and (state.period_due_at, state.attempts) == (DUE + DAY, 1)


def test_a_blocked_host_is_logged_at_each_due_time_and_is_not_an_attempt(
    world: World, caplog: pytest.LogCaptureFixture
) -> None:
    blocked = SourceHealth(CATALOG, state=HealthState.DISABLED, updated_at=DUE - DAY)
    store(world, replace(blocked, disabled_reason=DisabledReason.ACCESS_BLOCKED))
    world.now = DUE - HOUR
    world.serve(DUE + DAY + HOUR)
    assert (world.asked, world.clients) == ([], [])
    assert world.state() is None and world.health() == SourceHealth(MARKET)
    logged = events(caplog, "schedule.host_blocked")
    assert [(e["job"], e["host"], e["blocked_by"]) for e in logged] == [
        (MARKET, HOST, CATALOG),
        (MARKET, HOST, CATALOG),
    ]

    # The Owner releases it with the service stopped; the day can still be fetched.
    assert world.cmt("sources", "enable", CATALOG) == cli.EXIT_OK
    start = world.now
    world.serve(start + HOUR)
    assert world.cards() == CARDS
    assert start + MINUTE <= world.times()[0] <= start + MINUTE + TICK


def test_a_refused_listing_ends_the_run_and_marks_nothing(world: World) -> None:
    """A refused listing is the host's answer, not one bad set: the run ends there."""
    refused(world, MARKET)
    assert world.paths() == ["en/sets/aa1"] and world.marks() == {}
    stopped_at_the_gate(world, MARKET)
