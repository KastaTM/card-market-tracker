"""INC-02-07: `cmt run` start-up checks, not-ready wait and shutdown (ADR-0006, AC-11)."""

from __future__ import annotations

import json
import logging
import os
import select
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from card_market_tracker import cli
from card_market_tracker.cli import run as cli_run
from card_market_tracker.infrastructure.config import Settings
from card_market_tracker.infrastructure.db import migrate
from card_market_tracker.infrastructure.db.engine import create_db_engine, database_path
from card_market_tracker.infrastructure.db.source_health import SqlSourceHealthStore
from card_market_tracker.infrastructure.http import SourceClient
from card_market_tracker.infrastructure.logging import ErrorCategory
from card_market_tracker.infrastructure.sources.health import SourceHealth

BUDGETS = """
[sources.{id}.budgets.scheduled]
max_requests = 10
max_duration_seconds = 60
[sources.{id}.budgets.manual]
max_requests = 10
max_duration_seconds = 60
"""


def config(*, enabled: bool = True, source: str = "tcgdex", grace: int = 35) -> str:
    return (
        f"[scheduler]\nmax_concurrent_runs = 2\nshutdown_grace_seconds = {grace}\n"
        + BUDGETS.format(id=source)
        + f'[sources.{source}.schedule]\nkind = "daily"\nat = "04:00"\n'
        + f"jitter_seconds = 0\nenabled = {str(enabled).lower()}\n"
    )


@pytest.fixture
def data(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    data = tmp_path / "data"
    data.mkdir()
    write(tmp_path, monkeypatch, config())
    return data


def write(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, content: str) -> None:
    path = tmp_path / "sources.toml"
    path.write_text(content, encoding="utf-8")
    monkeypatch.setenv("CMT_SOURCES_FILE", str(path))


def upgrade(data: Path) -> None:
    engine = create_db_engine(database_path(data))
    try:
        migrate.upgrade(engine)
    finally:
        engine.dispose()


def store_health(data: Path, health: SourceHealth) -> None:
    engine = create_db_engine(database_path(data))
    try:
        SqlSourceHealthStore(engine).save(health)
    finally:
        engine.dispose()


def read_health(data: Path, source: str = "tcgdex") -> SourceHealth:
    engine = create_db_engine(database_path(data))
    try:
        return SqlSourceHealthStore(engine).get(source)
    finally:
        engine.dispose()


def no_client(_source: str) -> SourceClient:
    raise AssertionError("no request expected")


def serve(
    data: Path,
    wait: Callable[[float], object],
    stop: threading.Event,
    **kwargs: Any,
) -> int:
    return cli_run.serve(
        Settings(data_dir=data, _env_file=None),
        client_factory=no_client,
        stop_event=stop,
        wait=wait,
        **kwargs,
    )


def events(caplog: pytest.LogCaptureFixture, name: str) -> list[dict[str, Any]]:
    return [vars(r) for r in caplog.records if r.getMessage() == name]


def stop_after(stop: threading.Event, calls: int) -> Callable[[float], bool]:
    count = [0]

    def wait(_seconds: float) -> bool:
        count[0] += 1
        if count[0] >= calls:
            stop.set()
        return stop.is_set()

    return wait


def test_ready_after_the_checks_and_stops_cleanly(
    data: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)
    upgrade(data)
    stop = threading.Event()
    assert serve(data, stop_after(stop, 1), stop) == 0
    (ready,) = events(caplog, "scheduler.ready")
    assert ready["sources"] == ["tcgdex"]
    assert events(caplog, "schedule.planned")
    assert events(caplog, "scheduler.stopped")[0]["ready"] is True
    assert not events(caplog, "scheduler.not_ready")


@pytest.mark.parametrize("enabled", [False, True])
def test_disabled_schedule_never_runs(
    tmp_path: Path,
    data: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    enabled: bool,
) -> None:
    """AC-11: a schedule with `enabled = false` is never started, even with a missed due
    time; the same setup with `enabled = true` runs (control)."""
    caplog.set_level(logging.INFO)
    write(tmp_path, monkeypatch, config(enabled=enabled))
    upgrade(data)
    long_ago = datetime.now(UTC) - timedelta(days=2)
    store_health(
        data,
        SourceHealth(
            "tcgdex", last_started_at=long_ago, last_finished_at=long_ago, updated_at=long_ago
        ),
    )
    runs: list[str] = []

    def recording_job(*_args: object) -> Callable[[str, threading.Event], object]:
        return lambda run_id, _stop: runs.append(run_id)

    monkeypatch.setitem(cli_run.ADAPTERS, "tcgdex", recording_job)
    stop = threading.Event()
    start = datetime.now(UTC)
    hours = iter(range(10**6))  # one fake hour per clock reading: two days pass quickly
    clock = lambda: start + timedelta(hours=next(hours))  # noqa: E731

    def bounded_wait(_seconds: float) -> bool:
        time.sleep(0.01)  # let a submitted run execute
        if clock() >= start + timedelta(days=2):
            stop.set()
        return stop.is_set()

    assert serve(data, bounded_wait, stop, clock=clock) == 0
    if enabled:
        assert runs, "control: the enabled schedule runs"
    else:
        assert runs == []
        assert events(caplog, "scheduler.ready")[0]["sources"] == []
        assert events(caplog, "schedule.disabled")[0]["source"] == "tcgdex"


def test_a_crashing_loop_still_stops_the_runs_and_exits_1(
    data: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    upgrade(data)

    def broken(_self: object) -> None:
        raise RuntimeError("health read failed")

    monkeypatch.setattr(cli_run.Scheduler, "run", broken)
    stop = threading.Event()
    assert serve(data, stop_after(stop, 1), stop) == 1
    assert events(caplog, "scheduler.loop.crashed")
    assert stop.is_set()  # close() ran: the stop event reached every run


def test_not_ready_until_the_database_is_upgraded(
    data: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """A failed check never exits: it waits, and the Owner fixes it from outside."""
    caplog.set_level(logging.INFO)
    stop = threading.Event()
    waits: list[float] = []

    def wait(seconds: float) -> bool:
        waits.append(seconds)
        if len(waits) == 1:
            upgrade(data)  # the Owner runs `cmt db upgrade`
        else:
            stop.set()
        return stop.is_set()

    assert serve(data, wait, stop) == 0
    (not_ready,) = events(caplog, "scheduler.not_ready")
    assert "cmt db upgrade" in not_ready["reason"]
    assert not_ready["error_category"] is ErrorCategory.STORAGE_ERROR
    assert waits[0] == 60.0
    assert events(caplog, "scheduler.ready")


def test_not_ready_logged_every_five_minutes_and_stoppable(
    data: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)
    stop = threading.Event()
    ticks = [0.0]

    def wait(seconds: float) -> bool:
        ticks[0] += seconds
        if ticks[0] >= 600:
            stop.set()
        return stop.is_set()

    assert serve(data, wait, stop, monotonic=lambda: ticks[0]) == 0
    assert len(events(caplog, "scheduler.not_ready")) == 2  # at 0 and 300 s, not every 60 s
    assert events(caplog, "scheduler.stopped")[0]["ready"] is False


def test_enabled_schedule_without_an_adapter_is_a_config_error(
    tmp_path: Path, data: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    write(tmp_path, monkeypatch, config(source="tcgdex-market"))
    upgrade(data)
    stop = threading.Event()
    assert serve(data, stop_after(stop, 1), stop) == 0
    (not_ready,) = events(caplog, "scheduler.not_ready")
    assert not_ready["error_category"] is ErrorCategory.CONFIG_ERROR
    assert "tcgdex-market" in not_ready["reason"]


def test_clock_behind_the_last_health_write_waits_at_most_15_minutes(
    data: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)
    upgrade(data)
    future = datetime.now(UTC) + timedelta(days=1)
    store_health(
        data,
        SourceHealth("tcgdex", last_started_at=future, last_finished_at=future, updated_at=future),
    )
    stop = threading.Event()
    ticks = [0.0]

    def wait(seconds: float) -> bool:
        ticks[0] += seconds
        if ticks[0] > 2000:
            stop.set()
        return stop.is_set()

    assert serve(data, wait, stop, monotonic=lambda: ticks[0]) == 0
    assert len(events(caplog, "scheduler.clock_not_synced")) == 15  # rechecked every 60 s
    assert events(caplog, "scheduler.clock_check_expired")
    assert events(caplog, "scheduler.ready")  # then it goes on


def test_interrupted_run_is_recorded_at_start_up(
    data: Path, caplog: pytest.LogCaptureFixture
) -> None:
    upgrade(data)
    started = datetime.now(UTC) - timedelta(hours=1)
    store_health(data, SourceHealth("tcgdex", last_started_at=started, updated_at=started))
    stop = threading.Event()
    assert serve(data, stop_after(stop, 1), stop) == 0
    health = read_health(data)
    assert health.last_failure_category is ErrorCategory.INTERNAL_ERROR
    assert health.last_finished_at is not None and health.last_finished_at > started
    assert events(caplog, "scheduler.run.interrupted")[0]["reason"] == "interrupted"


def test_writer_lock_held_while_running(data: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """ADR-0006: a CLI write refuses while `cmt run` holds the writer lock."""
    upgrade(data)
    stop = threading.Event()
    seen: list[int] = []

    def wait(_seconds: float) -> bool:
        if not seen:
            os.environ["CMT_DATA_DIR"] = str(data)
            try:
                seen.append(cli.main(["sources", "disable", "tcgdex"]))
            finally:
                del os.environ["CMT_DATA_DIR"]
        stop.set()
        return True

    assert serve(data, wait, stop) == 0
    assert seen == [cli.EXIT_UNHEALTHY]
    assert read_health(data).state.value == "HEALTHY"


def test_forced_shutdown_exits_1_when_a_run_outlives_the_grace(
    tmp_path: Path, data: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    write(tmp_path, monkeypatch, config(grace=1))
    upgrade(data)
    started = datetime.now(UTC) - timedelta(days=2)
    store_health(
        data,
        replace(
            SourceHealth("tcgdex"),
            last_started_at=started,
            last_finished_at=started,
            updated_at=started,
        ),
    )
    release, running = threading.Event(), threading.Event()

    def blocking_job(*_args: object) -> Callable[[str, threading.Event], object]:
        def run(_run_id: str, _stop: threading.Event) -> None:
            running.set()
            release.wait(10)  # ignores the stop event: a stuck run

        return run

    monkeypatch.setitem(cli_run.ADAPTERS, "tcgdex", blocking_job)
    stop = threading.Event()

    def wait(_seconds: float) -> bool:
        if running.wait(0.05):
            stop.set()
        return stop.is_set()

    ticks = iter(range(0, 10_000, 120))  # 2 fake minutes per wake: the missed run comes due
    now = datetime.now(UTC)
    exits: list[int] = []
    try:
        result = serve(
            data,
            wait,
            stop,
            clock=lambda: now + timedelta(seconds=next(ticks)),
            exit_process=exits.append,
        )
    finally:
        release.set()
    assert (result, exits) == (1, [1])
    assert events(caplog, "scheduler.shutdown.forced")


@pytest.mark.skipif(
    sys.platform == "win32", reason="SIGTERM has no handler on Windows (runs in CI)"
)
def test_sigterm_stops_cleanly(tmp_path: Path) -> None:
    data = tmp_path / "data"
    data.mkdir()
    sources = tmp_path / "sources.toml"
    sources.write_text(config(), encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if not k.startswith("CMT_")}
    env.update(CMT_DATA_DIR=str(data), CMT_SOURCES_FILE=str(sources))
    module = [sys.executable, "-m", "card_market_tracker.cli"]
    subprocess.run(
        [*module, "db", "upgrade"],
        env=env,
        cwd=tmp_path,
        check=True,
        capture_output=True,
        timeout=60,
    )
    process = subprocess.Popen(
        [*module, "run"], env=env, cwd=tmp_path, stderr=subprocess.PIPE, text=True
    )
    assert process.stderr is not None
    lines: list[dict[str, Any]] = []
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        # Never block on a silent process: wait for output at most until the deadline.
        readable, _, _ = select.select([process.stderr], [], [], deadline - time.monotonic())
        if not readable:
            break
        line = process.stderr.readline()
        if not line:
            break
        lines.append(json.loads(line))
        if lines[-1]["event"] == "scheduler.ready":
            break
    assert lines and lines[-1]["event"] == "scheduler.ready", lines
    process.send_signal(signal.SIGTERM)
    _, rest = process.communicate(timeout=30)
    assert process.returncode == 0
    messages = [json.loads(line)["event"] for line in rest.splitlines()]
    assert "scheduler.stopped" in messages
