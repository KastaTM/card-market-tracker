"""P03 AC-09: the daily market guard, the market job and its resumes (ADR-0010 sections 2 to 4).

Written from the ADR, not from the code. Three small priced sets behind a mock transport, one
fake clock for everything, and a `cmt` that can be started, stopped and killed again on the
same data folder. `World` is also used by `test_host_blocking.py`.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy.exc import OperationalError

from card_market_tracker import cli
from card_market_tracker.cli import run as cli_run
from card_market_tracker.infrastructure.config import Settings
from card_market_tracker.infrastructure.db.engine import create_db_engine, database_path
from card_market_tracker.infrastructure.db.observations import SqlObservationRepository
from card_market_tracker.infrastructure.db.schedule_state import SqlScheduleStateStore
from card_market_tracker.infrastructure.db.source_health import SqlSourceHealthStore
from card_market_tracker.infrastructure.http import HostLimiter, SourceClient
from card_market_tracker.infrastructure.sources import budget
from card_market_tracker.infrastructure.sources.health import SourceHealth
from card_market_tracker.infrastructure.sources.scheduler import Scheduler, ScheduleState
from card_market_tracker.infrastructure.sources.tcgdex.importer import tcgdex_policy
from tests.integration.conftest import FakeTcgdex, write_config
from tests.integration.test_market_fetch import _fixture, block, events, failures, sql

MARKET, CATALOG = "tcgdex-market", "tcgdex"
SETS = ("aa1", "bb1", "cc1")
CARDS = [f"{code}-{number}" for code in SETS for number in (1, 2)]
# Far ahead of the real clock, which `cmt sources enable` may stamp on a health row.
DUE = datetime(2099, 1, 14, 13, 15, tzinfo=UTC)
DAY, HOUR, MINUTE = timedelta(days=1), timedelta(hours=1), timedelta(minutes=1)
TICK = timedelta(seconds=61)  # the loop wakes at least every 60 s; the fake clock adds 1 s
TODAY = DUE.date().isoformat()


class Killed(BaseException):
    """The process dies here: nothing that runs after a failure gets to run."""


def put_set(fake: FakeTcgdex, code: str, cards: int = 2) -> None:
    """A priced set, in English only: TCGdex answers 404 for the Spanish one."""
    ids = [f"{code}-{number}" for number in range(1, cards + 1)]
    listed = [{"id": card, "localId": card[-1], "name": card} for card in ids]
    count = {"total": cards, "official": cards}
    fake.put(f"/v2/en/sets/{code}", {"id": code, "name": code, "cardCount": count, "cards": listed})
    for card in listed:
        rest = {"set": {"id": code, "name": code}, "variants": {"normal": True}}
        fake.put(f"/v2/en/cards/{card['id']}", {**card, **rest, "pricing": block()})


class World:
    def __init__(
        self, fake: FakeTcgdex, data: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        self.fake, self.data, self._tmp, self._patch = fake, data, tmp_path, monkeypatch
        self.now = DUE
        self.asked: list[tuple[datetime, str, str]] = []  # when, source and path
        self.answered: list[tuple[datetime, str, str]] = []
        self.clients: list[str] = []
        self.refusals: dict[str, tuple[int, dict[str, str]]] = {}  # by source: status, headers
        self.before: Callable[[str], None] = lambda _path: None  # may raise, or move the clock
        self.stop = threading.Event()
        self.scheduler: Scheduler | None = None
        self._limiter = HostLimiter()
        for code in SETS:
            put_set(fake, code)
        count = {"total": 2, "official": 2}
        listed = [{"id": code, "name": code, "cardCount": count} for code in SETS]
        for language in ("en", "es"):
            fake.put(f"/v2/{language}/sets", listed)
        self.configure()
        world = self

        class Watched(Scheduler):
            def __init__(self, *args: Any, **kwargs: Any) -> None:
                super().__init__(*args, **kwargs)
                world.scheduler = self

        monkeypatch.setattr(cli_run, "Scheduler", Watched)
        monkeypatch.setattr(cli, "source_client", self.client)
        monkeypatch.setattr(cli, "utc_now", lambda: self.now)
        monkeypatch.setattr(budget, "BASE_DELAY_SECONDS", 0.0)  # no real wait before a retry

    def configure(
        self,
        *,
        watchlist: tuple[str, ...] = SETS,
        schedule: str = 'kind = "daily"\nat = "13:15"\njitter_seconds = 0',
        duration: int = 1800,
        manual_requests: int = 500,
        catalog_at: str | None = None,
    ) -> None:
        content = f"[sources.{MARKET}]\nwatchlist = {json.dumps(watchlist)}\n"
        for source in (MARKET, CATALOG):
            for use, requests in (("scheduled", 500), ("manual", manual_requests)):
                content += f"[sources.{source}.budgets.{use}]\nmax_requests = {requests}\n"
                content += f"max_duration_seconds = {duration}\n"
        content += f"[sources.{MARKET}.schedule]\n{schedule}\nenabled = true\n"
        if catalog_at is not None:
            content += f'[sources.{CATALOG}.schedule]\nkind = "daily"\nat = "{catalog_at}"\n'
            content += "jitter_seconds = 0\nenabled = true\n"
        write_config(self._tmp, self._patch, content)

    def client(self, source: str) -> SourceClient:
        self.clients.append(source)

        def answer(request: httpx.Request) -> httpx.Response:
            path = request.url.path.removeprefix("/v2/")
            self.asked.append((self.now, source, path))
            self.before(path)
            if source in self.refusals:
                status, headers = self.refusals[source]
                return httpx.Response(status, headers=headers)
            response = self.fake.handler(request)
            self.answered.append((self.now, source, path))
            return response

        policy = tcgdex_policy("card-market-tracker/test", source)
        return SourceClient(
            replace(policy, min_interval_seconds=0.0),
            transport=httpx.MockTransport(answer),
            resolver=lambda _host: ["104.18.0.10"],
            clock=lambda: 0.0,
            sleep=lambda _seconds: None,
            limiter=self._limiter,
            wall_clock=lambda: self.now,
        )

    def cmt(self, *arguments: str) -> int:
        self._limiter = HostLimiter()  # another process: nothing is left in memory
        return cli.main(arguments)

    def fetch(self, code: str | None = None) -> int:
        chosen = () if code is None else ("--set", code)
        return self.cmt("market", "fetch", "--source", MARKET, *chosen)

    def serve(self, until: datetime) -> None:
        """One life of `cmt run`, from `self.now` to `until`, or until a run stops it."""
        self._limiter, self.scheduler = HostLimiter(), None
        stop = self.stop = threading.Event()

        def wait(seconds: float) -> bool:
            deadline = time.monotonic() + 10
            while self.scheduler is not None and not self.scheduler.idle():
                assert time.monotonic() < deadline, "a run does not end"
                time.sleep(0.001)
            if not stop.is_set():
                self.now += timedelta(seconds=max(seconds, 1.0))
            if self.now >= until:
                stop.set()
            return stop.is_set()

        exits: list[int] = []
        result = cli_run.serve(
            Settings(data_dir=self.data, _env_file=None),
            client_factory=self.client,
            stop_event=stop,
            clock=lambda: self.now,
            wait=wait,
            exit_process=exits.append,
        )
        assert (result, exits) == (0, [])

    # What can be seen from outside ------------------------------------------------------

    def clear(self) -> None:
        for seen in (self.asked, self.answered, self.clients):
            seen.clear()

    def paths(self, source: str = MARKET) -> list[str]:
        return [path for _, asker, path in self.asked if asker == source]

    def cards(self) -> list[str]:
        """The cards the market asked for, in order."""
        return [p.removeprefix("en/cards/") for p in self.paths() if p.startswith("en/cards/")]

    def times(self, source: str = MARKET) -> list[datetime]:
        """When requests went out. The clock stands still during a run: one time per run."""
        return sorted({when for when, asker, _ in self.asked if asker == source})

    def answers_per_day(self) -> dict[tuple[str, str], int]:
        """How often each card was answered to the market on each UTC day."""
        return Counter(
            (when.date().isoformat(), path.removeprefix("en/cards/"))
            for when, asker, path in self.answered
            if asker == MARKET and path.startswith("en/cards/")
        )

    def marks(self) -> dict[str, str]:
        where = f"WHERE source_id = '{MARKET}'"
        rows = sql(self.data, f"SELECT unit_key, fingerprint FROM source_unit_state {where}")
        return {row[0]: row[1] for row in rows}

    def mark(self, unit: str, day: str) -> None:
        values = f"'{MARKET}', '{unit}', '{day}', '2026-01-01T00:00:00.000000Z'"
        columns = "(source_id, unit_key, fingerprint, completed_at)"
        sql(self.data, f"INSERT INTO source_unit_state {columns} VALUES ({values})")

    def health(self, source: str = MARKET) -> SourceHealth:
        engine = create_db_engine(database_path(self.data))
        try:
            return SqlSourceHealthStore(engine).get(source)
        finally:
            engine.dispose()

    def state(self, job: str = MARKET) -> ScheduleState | None:
        engine = create_db_engine(database_path(self.data))
        try:
            return SqlScheduleStateStore(engine).get(job)
        finally:
            engine.dispose()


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


def no_network(_path: str) -> None:
    raise httpx.ConnectError("no route to host")


def failing_at(world: World, card: str, fail: Callable[[], None]) -> Callable[[str], None]:
    """Everything is answered up to `card`; that request and the later ones `fail`."""

    def before(_path: str) -> None:
        if f"en/cards/{card}" in world.paths():
            fail()

    return before


def lost(caplog: pytest.LogCaptureFixture) -> list[tuple[str, str, list[str], int]]:
    return [
        (event["job"], event["period_due_at"], list(event["missing"]), event["levelno"])
        for event in events(caplog, "schedule.period_lost")
    ]


def done(*codes: str, day: str = TODAY) -> dict[str, str]:
    """The marks of completed sets of two cards."""
    units = [f"set:{code}" for code in codes]
    return dict.fromkeys(units + [f"card:{code}-{n}" for code in codes for n in (1, 2)], day)


# -- the guard: never ask twice (section 2) --------------------------------------------------


def test_market_set_fetched_at_most_once_per_utc_day(world: World) -> None:
    """Manual, scheduled, again manual, and a restart after the due time."""
    world.now = DUE - 5 * HOUR
    assert world.fetch("bb1") == cli.EXIT_OK
    world.serve(DUE + HOUR)
    assert world.cards() == ["bb1-1", "bb1-2", "aa1-1", "aa1-2", "cc1-1", "cc1-2"]
    by_hand, scheduled = world.times()
    assert by_hand == DUE - 5 * HOUR and DUE <= scheduled <= DUE + TICK
    assert world.marks() == done(*SETS)
    world.clear()
    for code in (None, *SETS):
        assert world.fetch(code) == cli.EXIT_OK
    world.serve(DUE + 5 * HOUR)
    assert world.fetch() == cli.EXIT_OK
    assert world.asked == []

    world.serve(DUE + DAY + HOUR)  # the next day is another fetch day, for every set
    assert world.cards() == CARDS
    assert DUE + DAY <= world.times()[0] <= DUE + DAY + TICK
    assert set(world.answers_per_day().values()) == {1}


def test_a_fetch_of_done_sets_is_skipped(
    world: World, capsys: pytest.CaptureFixture[str], caplog: pytest.LogCaptureFixture
) -> None:
    assert world.fetch() == cli.EXIT_OK
    health = world.health()
    world.now += HOUR
    for code, sets in ((None, list(SETS)), ("bb1", ["bb1"])):
        world.clear()
        caplog.clear()
        capsys.readouterr()
        assert world.fetch(code) == cli.EXIT_OK
        summary = json.loads(capsys.readouterr().out)
        assert summary == {"status": "skipped", "source": MARKET, "sets": sets}
        (skipped,) = events(caplog, "market.fetch.skipped")
        assert skipped["levelno"] == logging.INFO
        assert not events(caplog, "collector.run.started")
        assert (world.asked, world.clients, world.health()) == ([], [], health)


def test_a_day_completed_by_hand_starts_no_run(
    world: World, caplog: pytest.LogCaptureFixture
) -> None:
    world.now = DUE - HOUR
    assert world.fetch() == cli.EXIT_OK
    world.clear()
    world.serve(DUE + 2 * HOUR)
    assert world.asked == [] and world.state() is None
    assert lost(caplog) == []


def test_manual_set_does_not_mark_the_day_done(world: World) -> None:
    """After the due time, where `last_started_at` used to close the day for every set."""
    world.now = DUE + 5 * MINUTE
    assert world.fetch("bb1") == cli.EXIT_OK
    assert world.state() is None  # a manual run is not an attempt
    world.clear()
    world.serve(DUE + HOUR)
    assert world.cards() == ["aa1-1", "aa1-2", "cc1-1", "cc1-2"]
    assert "en/sets/bb1" not in world.paths()
    state = world.state()
    assert state is not None and (state.period_due_at, state.attempts) == (DUE, 1)


@pytest.mark.parametrize("answer", ["not-found", "unpriced", "invalid", "another-set"])
def test_an_answered_card_is_not_asked_again_whatever_the_answer(
    world: World, answer: str, caplog: pytest.LogCaptureFixture
) -> None:
    path = "/v2/en/cards/aa1-1"
    if answer == "not-found":
        del world.fake.routes[path]
    else:
        changed: dict[str, dict[str, Any]] = {
            "unpriced": {"pricing": {}},
            "invalid": {"pricing": _fixture("price-as-string.json")["pricing"]},
            "another-set": {"set": {"id": "bb1", "name": "bb1"}},
        }
        world.fake.put(path, {**world.fake.payload(path), **changed[answer]})
    world.before = failing_at(world, "aa1-2", lambda: no_network(""))
    assert world.fetch("aa1") == cli.EXIT_UNHEALTHY
    assert failures(caplog) == (
        [("card:aa1-1", "INVALID_PAYLOAD")] if answer in ("invalid", "another-set") else []
    )
    assert world.marks() == {"card:aa1-1": TODAY}  # and the set is not done

    world.before = lambda _path: None
    world.clear()
    assert world.fetch("aa1") == cli.EXIT_OK
    assert world.paths() == ["en/sets/aa1", "en/cards/aa1-2"]
    assert world.marks() == done("aa1")


@pytest.mark.parametrize(
    ("error", "category"),
    [
        (OperationalError("INSERT", {}, sqlite3.OperationalError("disk I/O error")), "STORAGE"),
        (RuntimeError("a bug"), "INTERNAL"),
    ],
    ids=["storage", "internal"],
)
def test_a_card_whose_prices_cannot_be_stored_is_not_asked_again(
    world: World,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    error: Exception,
    category: str,
) -> None:
    append = SqlObservationRepository.append

    def failing(self: SqlObservationRepository, *args: Any, **kwargs: Any) -> Any:
        if world.cards()[-1] == "bb1-1":
            raise error
        return append(self, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(SqlObservationRepository, "append", failing)
        assert world.fetch() == cli.EXIT_UNHEALTHY
    assert world.cards() == ["aa1-1", "aa1-2", "bb1-1"]  # the run ended there
    assert world.marks() == {**done("aa1"), "card:bb1-1": TODAY}
    (failed,) = events(caplog, "collector.run.failed")
    assert failed["error_category"] == f"{category}_ERROR"
    assert failed["counts"]["priced_cards"] == 2  # section 8.3: what was committed
    stored = "SELECT count(*) FROM candidate_product WHERE external_id LIKE 'card:bb1-1:%'"
    assert sql(world.data, stored) == [(0,)]  # the card itself was rolled back

    world.clear()
    assert world.fetch() == cli.EXIT_OK
    assert world.cards() == ["bb1-2", "cc1-1", "cc1-2"]
    assert world.marks() == done(*SETS)


@pytest.mark.parametrize("status", [None, 500, 429, 403, 401])
def test_a_card_without_an_answer_is_not_marked(world: World, status: int | None) -> None:
    """A 429 without `Retry-After` defers nothing; a 401 or 403 stops the host for a day."""

    def fail() -> None:
        if status is None:
            no_network("")
        else:
            world.refusals[MARKET] = (status, {})

    world.before = failing_at(world, "aa1-2", fail)
    assert world.fetch("aa1") == cli.EXIT_UNHEALTHY
    assert world.marks() == {"card:aa1-1": TODAY}

    world.before = lambda _path: None
    world.refusals.clear()
    world.clear()
    if status in (401, 403):
        assert world.fetch("aa1") == cli.EXIT_UNHEALTHY
        assert world.asked == []
    else:
        assert world.fetch("aa1") == cli.EXIT_OK
        assert world.cards() == ["aa1-2"]


def test_a_spent_budget_leaves_the_other_cards_for_the_next_run(
    world: World, caplog: pytest.LogCaptureFixture
) -> None:
    world.configure(manual_requests=2)  # the listing and one card
    assert world.fetch("aa1") == cli.EXIT_UNHEALTHY
    assert events(caplog, "collector.run.failed")[0]["error_category"] == "BUDGET_EXCEEDED"
    assert world.marks() == {"card:aa1-1": TODAY}
    assert world.fetch("aa1") == cli.EXIT_OK
    assert world.cards() == ["aa1-1", "aa1-2"]


def test_a_resume_that_finds_no_other_price_is_not_empty(world: World) -> None:
    """The cards the guard skipped count as seen."""
    path = "/v2/en/cards/aa1-2"
    world.fake.put(path, {**world.fake.payload(path), "pricing": {}})
    world.before = failing_at(world, "aa1-2", lambda: no_network(""))
    assert world.fetch("aa1") == cli.EXIT_UNHEALTHY
    world.before = lambda _path: None
    assert world.fetch("aa1") == cli.EXIT_OK
    assert world.health().state == "HEALTHY"


def test_a_card_or_a_set_listed_twice_is_asked_once(world: World) -> None:
    listing = world.fake.payload("/v2/en/sets/aa1")
    listing["cards"] += listing["cards"][:1]
    world.fake.put("/v2/en/sets/aa1", listing)
    world.configure(watchlist=("aa1", "bb1", "aa1"))
    world.now = DUE - MINUTE
    world.serve(DUE + HOUR)
    assert world.cards() == ["aa1-1", "aa1-2", "bb1-1", "bb1-2"]
    assert world.paths().count("en/sets/aa1") == 1


def test_cards_fetched_after_midnight_belong_to_the_new_day(world: World) -> None:
    put_set(world.fake, "aa1", cards=3)
    world.now = DUE.replace(hour=23, minute=59, second=30)

    def before(path: str) -> None:
        if path == "en/cards/aa1-2":  # asked before midnight, answered after it
            world.now += MINUTE

    world.before = before
    assert world.fetch("aa1") == cli.EXIT_OK
    tomorrow = (DUE + DAY).date().isoformat()
    marks = world.marks()
    assert marks["card:aa1-1"] == marks["card:aa1-2"] == TODAY  # the day of the request
    assert marks["card:aa1-3"] == tomorrow

    world.before = lambda _path: None
    world.now = DUE + DAY
    world.clear()
    assert world.fetch("aa1") == cli.EXIT_OK
    assert world.cards() == ["aa1-1", "aa1-2"]


@pytest.mark.parametrize("unit", ["set:aa1", "card:aa1-1"])
@pytest.mark.parametrize(("ahead", "honoured"), [(1, True), (2, False), (400, False)])
def test_a_mark_from_the_future_counts_up_to_tomorrow(
    world: World, caplog: pytest.LogCaptureFixture, unit: str, ahead: int, honoured: bool
) -> None:
    """The clock went back: at most one day of it is believed, and the rest is reported."""
    stored = (DUE + ahead * DAY).date().isoformat()
    world.mark(unit, stored)
    assert world.fetch("aa1") == cli.EXIT_OK
    left = [] if unit == "set:aa1" else ["aa1-2"]
    assert world.cards() == (left if honoured else ["aa1-1", "aa1-2"])
    warned = events(caplog, "market.guard.future_mark")
    assert bool(warned) is not honoured
    assert all(event["levelno"] == logging.WARNING for event in warned)
    assert world.marks()[unit] == (stored if honoured else TODAY)


# -- one bad set -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("bad", "category"),
    [("unknown", "EMPTY_RESULT"), ("empty", "EMPTY_RESULT"), ("other", "INVALID_PAYLOAD")],
)
def test_unknown_set_does_not_fail_other_sets(
    world: World, caplog: pytest.LogCaptureFixture, bad: str, category: str
) -> None:
    """A counted failure. The set is done for the day, so the period is neither resumed nor
    lost, and a manual fetch does not ask for it again."""
    world.configure(watchlist=("aa1", "nope", "cc1"))
    if bad == "empty":
        put_set(world.fake, "nope", cards=0)
    elif bad == "other":
        world.fake.put("/v2/en/sets/nope", world.fake.payload("/v2/en/sets/bb1"))
    world.now = DUE - MINUTE
    world.serve(DUE + 6 * HOUR)
    assert world.cards() == ["aa1-1", "aa1-2", "cc1-1", "cc1-2"]
    assert world.paths().count("en/sets/nope") == 1
    assert failures(caplog) == [("set:nope", category)]
    (failed,) = events(caplog, "collector.run.failed")
    assert (failed["error_category"], failed["units_failed"]) == (category, 1)
    stored = "SELECT count(DISTINCT series_id) FROM market_snapshot"
    assert sql(world.data, stored) == [(4 * 12,)]
    assert world.marks() == {**done("aa1", "cc1"), "set:nope": TODAY}
    state = world.state()
    assert state is not None and state.attempts == 1 and state.closed_at is not None
    assert lost(caplog) == []
    world.clear()
    assert world.fetch() == cli.EXIT_OK
    assert world.asked == []


# -- attempts and resumes (section 3) --------------------------------------------------------


@pytest.mark.parametrize("cut", ["killed", "stopped", "network"])
def test_interrupted_market_run_resumes_missing_sets(world: World, cut: str) -> None:
    """The first run ends at card bb1-2; the service starts again half an hour later."""

    def fail() -> None:
        if cut == "network":
            no_network("")
        world.stop.set()
        if cut == "killed":
            raise Killed

    world.before = failing_at(world, "bb1-2", fail)
    world.now = DUE - MINUTE
    world.serve(DUE + 5 * MINUTE)
    state = world.state()
    assert state is not None and (state.attempts, state.closed_at) == (1, None)
    assert "set:bb1" not in world.marks() or cut == "stopped"  # there, bb1-2 was answered

    world.before = lambda _path: None
    world.asked.clear()  # `answered` stays: it spans both lives
    world.now = restart = DUE + 45 * MINUTE
    world.serve(DUE + 5 * HOUR)
    missing = ["cc1-1", "cc1-2"] if cut == "stopped" else ["bb1-2", "cc1-1", "cc1-2"]
    assert world.cards() == missing
    assert "en/sets/aa1" not in world.paths()
    (resumed,) = world.times()
    assert restart + MINUTE <= resumed <= restart + MINUTE + TICK
    assert world.answers_per_day() == {(TODAY, card): 1 for card in CARDS}
    assert world.marks() == done(*SETS)
    state = world.state()
    assert state is not None and state.attempts == 2 and state.closed_at is not None
    assert state.period_due_at == DUE


def test_network_down_at_start_is_retried_within_limit(
    world: World, caplog: pytest.LogCaptureFixture
) -> None:
    """Started after the due time: a catch-up, then 10, 30 and 90 minutes, and no more."""
    world.before = no_network
    world.now = start = DUE + 5 * MINUTE
    world.serve(DUE + 8 * HOUR)
    attempts = world.times()
    assert len(attempts) == 4
    assert start + MINUTE <= attempts[0] <= start + MINUTE + TICK
    for before, after, minutes in zip(attempts, attempts[1:], (10, 30, 90), strict=False):
        assert minutes * MINUTE <= after - before <= (minutes + 1) * MINUTE + TICK
    state = world.state()
    assert state is not None and state.attempts == 4 and state.closed_at is not None
    assert lost(caplog) == [(MARKET, DUE.isoformat(), list(SETS), logging.WARNING)]

    world.clear()
    world.before = lambda _path: None
    world.serve(DUE + 10 * HOUR)  # neither a restart nor the network opens the period again
    assert world.asked == []
    world.serve(DUE + DAY + HOUR)
    assert world.cards() == CARDS and DUE + DAY <= world.times()[0] <= DUE + DAY + TICK


def test_a_resume_once_the_network_is_back_completes_the_day(
    world: World, caplog: pytest.LogCaptureFixture
) -> None:
    def before(_path: str) -> None:
        if world.now < DUE + 12 * MINUTE:
            no_network("")

    world.before = before
    world.now = DUE - MINUTE
    world.serve(DUE + 8 * HOUR)
    assert len(world.times()) == 3  # at the due time, 10 minutes later, 30 minutes later
    assert world.answers_per_day() == {(TODAY, card): 1 for card in CARDS}
    state = world.state()
    assert state is not None and state.attempts == 3 and state.closed_at is not None
    assert lost(caplog) == []


# -- the period is the UTC day ---------------------------------------------------------------


def test_a_morning_start_waits_for_the_due_time(world: World) -> None:
    """The ADR's example: off at 13:15, on at 07:05 the next day. Yesterday is a gap, and
    its prices are not fetched in the morning, which would spend today's fetch."""
    world.configure(schedule='kind = "daily"\nat = "13:15"\njitter_seconds = 900')
    world.now = DUE - DAY - HOUR
    world.serve(DUE - DAY + HOUR)
    assert world.cards() == CARDS
    world.clear()
    due = DUE + DAY
    world.now = due.replace(hour=7, minute=5)
    world.serve(due + HOUR)
    (started,) = world.times()
    assert due - 15 * MINUTE <= started <= due + 15 * MINUTE + TICK
    assert world.cards() == CARDS


@pytest.mark.parametrize(
    ("start", "duration", "runs"),
    [
        ("16:15:00", 1800, True),  # a first start: no health row yet
        ("23:28:00", 1800, True),
        ("23:29:30", 1800, False),
        ("22:58:00", 3600, True),  # the latest start follows the budget
        ("22:59:30", 3600, False),
    ],
)
def test_no_market_run_starts_after_the_latest_start(
    world: World, caplog: pytest.LogCaptureFixture, start: str, duration: int, runs: bool
) -> None:
    world.configure(duration=duration)
    world.now = started = datetime.fromisoformat(f"{TODAY}T{start}+00:00")
    world.serve(DUE + DAY - HOUR)
    if runs:
        (ran,) = world.times()
        assert started + MINUTE <= ran <= started + MINUTE + TICK
        assert world.cards() == CARDS and lost(caplog) == []
    else:
        assert world.asked == [] and world.state() is None
        assert lost(caplog) == [(MARKET, DUE.isoformat(), list(SETS), logging.WARNING)]


def test_a_resume_never_starts_after_the_latest_start(
    world: World, caplog: pytest.LogCaptureFixture
) -> None:
    """Attempts at 23:06 and 23:16; the next one would be at 23:46 or later."""
    world.before = no_network
    world.now = DUE.replace(hour=23, minute=5)
    world.serve(DUE + DAY - HOUR)
    assert len(world.times()) == 2
    assert world.times()[-1] < DUE.replace(hour=23, minute=20)
    assert lost(caplog) == [(MARKET, DUE.isoformat(), list(SETS), logging.WARNING)]
    world.clear()
    world.before = lambda _path: None
    world.serve(DUE + DAY + HOUR)
    assert world.cards() == CARDS and world.times()[0] >= DUE + DAY


@pytest.mark.parametrize(
    ("schedule", "watchlist", "ready"),
    [
        ('kind = "daily"\nat = "23:15"\njitter_seconds = 900', SETS, True),
        ('kind = "daily"\nat = "00:15"\njitter_seconds = 900', SETS, True),
        ('kind = "daily"\nat = "23:16"\njitter_seconds = 900', SETS, False),
        ('kind = "daily"\nat = "00:14"\njitter_seconds = 900', SETS, False),
        ('kind = "daily"\nat = "23:31"\njitter_seconds = 0', SETS, False),
        ('kind = "interval"\nevery_seconds = 86400\njitter_seconds = 0', SETS, False),
        ('kind = "daily"\nat = "13:15"\njitter_seconds = 0', (), False),
    ],
)
def test_a_market_job_needs_a_watchlist_and_a_window_inside_one_day(
    world: World,
    caplog: pytest.LogCaptureFixture,
    schedule: str,
    watchlist: tuple[str, ...],
    ready: bool,
) -> None:
    world.configure(schedule=schedule, watchlist=watchlist)
    world.serve(world.now + 2 * MINUTE)
    assert bool(events(caplog, "scheduler.ready")) is ready
    if not ready:
        refused = events(caplog, "scheduler.not_ready")[0]
        assert refused["error_category"] == "CONFIG_ERROR"
        assert refused["reason"].startswith("config") and world.asked == []
