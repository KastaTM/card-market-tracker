"""INC-03-09, found by `reviewer` and `sec`: the daily guard around midnight and when a mark
cannot be written, a long `Retry-After` on the last attempt, and the clock hold of `cmt run`."""

from __future__ import annotations

import itertools
import logging
import random
import threading
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy.exc import OperationalError

from card_market_tracker.cli import run as cli_run
from card_market_tracker.infrastructure.config import Settings
from card_market_tracker.infrastructure.db.engine import create_db_engine, database_path
from card_market_tracker.infrastructure.db.repositories import SqlUnitStateRepository
from card_market_tracker.infrastructure.db.source_health import SqlSourceHealthStore
from card_market_tracker.infrastructure.db.unit_of_work import SqlUnitOfWork, read_unit_state
from card_market_tracker.infrastructure.http import SourceClient, SourceRequestError
from card_market_tracker.infrastructure.logging import ErrorCategory
from card_market_tracker.infrastructure.sources.authorities import CATALOG_AUTHORITIES
from card_market_tracker.infrastructure.sources.budget import BudgetedClient
from card_market_tracker.infrastructure.sources.config import Budget
from card_market_tracker.infrastructure.sources.framework import Runner, RunReport
from card_market_tracker.infrastructure.sources.health import SourceHealth
from card_market_tracker.infrastructure.sources.tcgdex.importer import tcgdex_policy
from card_market_tracker.infrastructure.sources.tcgdex.market import TcgdexMarketAdapter
from card_market_tracker.normalization.catalog_service import CatalogService
from tests.integration.conftest import FakeTcgdex, _config, write_config

SOURCE = "tcgdex-market"
BUDGET = Budget(max_requests=100, max_duration_seconds=3600)
Handler = Callable[[httpx.Request], httpx.Response]


def client(handler: Handler, clock: Callable[[], datetime]) -> SourceClient:
    ticks = itertools.count()
    return SourceClient(
        tcgdex_policy("test", SOURCE),
        transport=httpx.MockTransport(handler),
        resolver=lambda _host: ["104.18.0.10"],
        clock=lambda: float(next(ticks)),
        wall_clock=clock,
    )


def fetch(data: Path, handler: Handler, clock: Callable[[], datetime]) -> RunReport:
    engine = create_db_engine(database_path(data))
    try:
        return Runner(SqlSourceHealthStore(engine), clock=clock, random=random.Random(1)).run(
            TcgdexMarketAdapter(
                CatalogService(CATALOG_AUTHORITIES), set_ids=("me06",), clock=clock
            ),
            client_factory=lambda: client(handler, clock),
            budget=BUDGET,
            uow=SqlUnitOfWork(engine),
        )
    finally:
        engine.dispose()


def marks(data: Path) -> dict[str, str]:
    engine = create_db_engine(database_path(data))
    try:
        return read_unit_state(engine, SOURCE)
    finally:
        engine.dispose()


def events(caplog: pytest.LogCaptureFixture, name: str) -> list[dict[str, Any]]:
    return [vars(r) for r in caplog.records if r.getMessage() == name]


def test_a_card_answered_after_midnight_belongs_to_the_new_day(
    data_dir: Path, fake: FakeTcgdex, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The first request of a card fails at 23:59:59, its retry is answered at 00:00:01. A mark
    for the old day would let the new day ask for the same card again."""
    now = [datetime(2026, 12, 19, 23, 59, 59, tzinfo=UTC)]
    asked: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        asked.append(request.url.path)
        if "/cards/" in request.url.path and now[0].day == 19:
            now[0] += timedelta(seconds=2)
            return httpx.Response(503)
        return fake.handler(request)

    monkeypatch.setattr(threading.Event, "wait", lambda self, _seconds=None: self.is_set())
    fetch(data_dir, handler, lambda: now[0])
    cards = {unit: day for unit, day in marks(data_dir).items() if unit.startswith("card:")}
    assert cards and set(cards.values()) == {"2026-12-20"}
    answered = [path for path in asked if "/cards/" in path][1:]
    now[0] += timedelta(hours=13)
    fetch(data_dir, handler, lambda: now[0])
    assert [path for path in asked if "/cards/" in path][1:] == answered


def test_a_mark_that_cannot_be_written_ends_the_run(
    data_dir: Path, fake: FakeTcgdex, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Otherwise every later card would be answered, left unmarked and asked for again by each
    resume. The accepted residual is one card per attempt (ADR-0010 section 2)."""
    for path in [path for path in fake.routes if "/cards/" in path]:
        fake.put(path, {"not": "a card"})

    def broken(*_args: object) -> None:
        raise OperationalError("INSERT", {}, Exception("database or disk is full"))

    monkeypatch.setattr(SqlUnitStateRepository, "record", broken)
    report = fetch(data_dir, fake.handler, lambda: datetime(2026, 12, 19, 13, 15, tzinfo=UTC))
    assert report.category is ErrorCategory.STORAGE_ERROR
    assert len([path for path in fake.requests if "/cards/" in path]) == 1


@pytest.mark.parametrize("status", [429, 503])
def test_a_long_retry_after_is_rate_limited_on_any_attempt(status: int) -> None:
    """On the last one too: `SOURCE_UNAVAILABLE` would be resumed the same day, and ADR-0010
    section 1 closes the period."""
    now = datetime(2026, 12, 19, 13, 15, tzinfo=UTC)
    answers = [{}, {}, {"Retry-After": "7200"}]

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, headers=answers.pop(0))

    budgeted = BudgetedClient(
        client(handler, lambda: now),
        BUDGET,
        stop_event=threading.Event(),
        monotonic=lambda: 0.0,
        wall_clock=lambda: now,
        rng=random.Random(1),
        wait=lambda _seconds: False,
    )
    with pytest.raises(SourceRequestError) as failure:
        budgeted.get("/en/cards/x-1")
    assert answers == []
    assert failure.value.category is ErrorCategory.RATE_LIMITED
    assert budgeted.deferred_until == now + timedelta(hours=2)


@pytest.mark.parametrize("killed", [False, True], ids=["clean-stop", "killed-mid-run"])
def test_the_clock_hold_survives_the_health_writes_of_the_wrong_clock(
    data_dir: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    killed: bool,
) -> None:
    """The service stopped at 13:20 and starts with a clock that says 12:00. Recording the
    interrupted run writes 12:15 over the evidence; the market still waits for 13:20."""
    base = _config()
    schedule = (
        '[sources.tcgdex-market]\nwatchlist = ["me06"]\n[sources.tcgdex-market.schedule]\n'
        'kind = "daily"\nat = "13:15"\njitter_seconds = 0\nenabled = true\n'
    )
    market = base.replace("tcgdex", SOURCE).replace("2700", "1800")
    write_config(tmp_path, monkeypatch, base + market + schedule)
    stopped = datetime(2026, 12, 19, 13, 20, tzinfo=UTC)
    engine = create_db_engine(database_path(data_dir))
    SqlSourceHealthStore(engine).save(
        SourceHealth(
            SOURCE,
            last_started_at=stopped,
            last_finished_at=None if killed else stopped,
            updated_at=stopped,
        )
    )
    engine.dispose()
    now, ticks, stop = [datetime(2026, 12, 19, 12, 0, tzinfo=UTC)], [0.0], threading.Event()
    asked: list[datetime] = []

    def handler(_request: httpx.Request) -> httpx.Response:
        asked.append(now[0])
        return httpx.Response(404)

    def wait(seconds: float) -> bool:
        threading.Event().wait(0.002)
        now[0] += timedelta(seconds=max(seconds, 1.0))
        ticks[0] += max(seconds, 1.0)
        if now[0] >= datetime(2026, 12, 19, 14, 0, tzinfo=UTC):
            stop.set()
        return stop.is_set()

    cli_run.serve(
        Settings(data_dir=data_dir, _env_file=None),
        client_factory=lambda _source: client(handler, lambda: now[0]),
        stop_event=stop,
        clock=lambda: now[0],
        monotonic=lambda: ticks[0],
        wait=wait,
    )
    assert events(caplog, "scheduler.clock_check_expired")
    assert events(caplog, "market.clock_blocked")[0]["levelno"] == logging.ERROR
    assert asked and min(asked) >= stopped
