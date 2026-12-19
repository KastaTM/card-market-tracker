"""`cmt run`: the long-running scheduler and the container `CMD` (ADR-0006, P02 AC-11).

Start-up checks, in order, before the writer lock is held or anything is scheduled:
config valid (every enabled schedule has an adapter), data dir writable, clock looks
synced, database at the Alembic head, writer lock taken. A failed check never exits,
because `restart: unless-stopped` would loop: the process stays in a not-ready wait,
logs `scheduler.not_ready` at ERROR every 5 minutes and rechecks every 60 s, so the
Owner can fix the cause from outside (e.g. `cmt db upgrade`). Once ready it logs
`scheduler.ready`. SIGTERM or SIGINT stops it: running runs get
`shutdown_grace_seconds`, then the process exits 0, or 1 through `os._exit` if a run
is still busy (a plain exit would join the worker threads and hang).
"""

from __future__ import annotations

import logging
import os
import sqlite3
import tempfile
import threading
import time
from collections.abc import Callable
from contextlib import ExitStack
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import Engine
from sqlalchemy.exc import SQLAlchemyError

from card_market_tracker.infrastructure.config import Settings
from card_market_tracker.infrastructure.db import backup, migrate
from card_market_tracker.infrastructure.db.engine import create_db_engine, database_path
from card_market_tracker.infrastructure.db.schedule_state import SqlScheduleStateStore
from card_market_tracker.infrastructure.db.source_health import SqlSourceHealthStore
from card_market_tracker.infrastructure.db.unit_of_work import SqlUnitOfWork
from card_market_tracker.infrastructure.db.write_lock import StorageLockError, writer_lock
from card_market_tracker.infrastructure.http import SourceClient
from card_market_tracker.infrastructure.logging import ErrorCategory
from card_market_tracker.infrastructure.sources.authorities import CATALOG_AUTHORITIES
from card_market_tracker.infrastructure.sources.config import (
    Budget,
    SourcesConfig,
    SourcesConfigError,
    load_sources_config,
)
from card_market_tracker.infrastructure.sources.framework import Runner, stop_on_signals
from card_market_tracker.infrastructure.sources.scheduler import (
    Job,
    MaintenanceJob,
    Scheduler,
    record_interrupted,
)
from card_market_tracker.infrastructure.sources.tcgdex.adapter import TcgdexAdapter
from card_market_tracker.normalization.catalog_service import CatalogService

log = logging.getLogger(__name__)

RECHECK_SECONDS = 60.0
NOT_READY_LOG_SECONDS = 300.0
CLOCK_WAIT_SECONDS = 900.0

ClientFactory = Callable[[str], SourceClient]
RunFunction = Callable[[str, threading.Event], object]


def _tcgdex_job(
    budget: Budget, engine: Engine, runner: Runner, client: ClientFactory
) -> RunFunction:
    """The scheduled TCGdex catalog resync: the delta, which skips unchanged sets (OD-10)."""

    def run(run_id: str, stop_event: threading.Event) -> object:
        adapter = TcgdexAdapter(CatalogService(CATALOG_AUTHORITIES), delta=True)
        return runner.run(
            adapter,
            client_factory=lambda: client(adapter.source_id),
            budget=budget,
            uow=SqlUnitOfWork(engine),
            stop_event=stop_event,
            run_id=run_id,
        )

    return run


# Sources the scheduler can start. An enabled schedule for any other source is a
# config error: the market schedule ships disabled; `tcgdex-market` runs only through
# `cmt market fetch` until the Owner decides its cadence (docs/sources/tcgdex-market.md).
ADAPTERS: dict[str, Callable[[Budget, Engine, Runner, ClientFactory], RunFunction]] = {
    "tcgdex": _tcgdex_job,
}


BACKUP_JOB = "maintenance.backup"  # its key in `schedule_state`; no source ID has a dot


def _maintenance_jobs(settings: Settings, config: SourcesConfig) -> list[MaintenanceJob]:
    task = config.maintenance.backup
    if task is None or not task.schedule.enabled:
        log.warning("schedule.disabled", extra={"job": BACKUP_JOB})  # nobody protects the history
        return []
    database, folder = database_path(settings.data_dir), settings.backups_path
    return [
        MaintenanceJob(
            BACKUP_JOB,
            task.schedule,
            run=lambda _run_id, now: backup.run_backup(database, folder, now).resumable,
            completed_since=lambda moment, now: backup.completed_since(folder, moment, now),
            not_started=lambda error: backup.log_failure(f"attempt not counted: {error}"),
        )
    ]


def check_data_dir(path: Path) -> dict[str, object]:
    if not path.is_dir():
        return {"ok": False, "path": str(path), "detail": "missing or not a directory"}
    try:
        with tempfile.NamedTemporaryFile(dir=path, prefix=".cmt-healthcheck-"):
            pass
    except OSError as exc:
        return {"ok": False, "path": str(path), "detail": f"not writable: {exc.strerror}"}
    return {"ok": True, "path": str(path)}


def _load_config() -> SourcesConfig:
    config = load_sources_config()
    unknown = sorted(
        source_id
        for source_id, source in config.sources.items()
        if source.schedule is not None and source.schedule.enabled and source_id not in ADAPTERS
    )
    if unknown:
        raise SourcesConfigError(f"enabled schedule with no adapter: {unknown}")
    return config


def _latest_health_write(path: Path) -> datetime | None:
    """The latest `source_health.updated_at`, or None before the first `cmt db upgrade`."""
    if not path.exists():
        return None
    engine = create_db_engine(path)
    try:
        times = [h.updated_at for h in SqlSourceHealthStore(engine).all() if h.updated_at]
    except (sqlite3.Error, SQLAlchemyError):  # no `source_health` table yet: the check passes
        return None
    finally:
        engine.dispose()
    return max(times, default=None)


class _Startup:
    """The start-up checks and the not-ready wait."""

    def __init__(
        self,
        settings: Settings,
        stop_event: threading.Event,
        *,
        clock: Callable[[], datetime],
        monotonic: Callable[[], float],
        wait: Callable[[float], object],
    ) -> None:
        self._settings, self._stop = settings, stop_event
        self._clock, self._monotonic, self._wait = clock, monotonic, wait
        self._clock_wait_started: float | None = None
        self._clock_expired = False

    def _clock_reason(self, path: Path) -> str | None:
        if self._clock_expired:
            return None
        latest = _latest_health_write(path)
        now = self._clock()
        if latest is None or now >= latest:
            return None
        # Monotonic: the wall clock is exactly what cannot be trusted here.
        started = self._clock_wait_started
        if started is None:
            started = self._clock_wait_started = self._monotonic()
        if self._monotonic() - started >= CLOCK_WAIT_SECONDS:
            self._clock_expired = True
            log.error(
                "scheduler.clock_check_expired",
                extra={"now": now.isoformat(), "latest_health_write": latest.isoformat()},
            )
            return None
        log.warning(
            "scheduler.clock_not_synced",
            extra={"now": now.isoformat(), "latest_health_write": latest.isoformat()},
        )
        return "clock not synced"

    def _check(self, stack: ExitStack) -> tuple[SourcesConfig | None, str | None]:
        try:
            config = _load_config()
        except SourcesConfigError as exc:
            return None, f"config: {exc}"
        data = check_data_dir(self._settings.data_dir)
        if not data["ok"]:
            return None, f"data dir: {data['detail']}"
        path = database_path(self._settings.data_dir)
        clock = self._clock_reason(path)
        if clock is not None:
            return None, clock
        try:
            current = migrate.read_revision(path) if path.exists() else None
        except (sqlite3.Error, SQLAlchemyError) as exc:
            return None, f"database: {exc}"
        if current != migrate.head_revision():
            return None, "database is not at the latest migration: run `cmt db upgrade`"
        try:
            stack.enter_context(writer_lock(self._settings.data_dir))
        except (StorageLockError, OSError) as exc:
            return None, f"writer lock: {exc}"
        return config, None

    def wait_until_ready(self, stack: ExitStack) -> SourcesConfig | None:
        """The valid config once every check passes; None if stopped while waiting."""
        logged: tuple[str, float] | None = None
        while not self._stop.is_set():
            config, reason = self._check(stack)
            if config is not None:
                return config
            assert reason is not None
            now = self._monotonic()
            if logged is None or logged[0] != reason or now - logged[1] >= NOT_READY_LOG_SECONDS:
                log.error(
                    "scheduler.not_ready",
                    extra={"error_category": _category(reason), "reason": reason},
                )
                logged = (reason, now)
            self._wait(RECHECK_SECONDS)
        return None


def _category(reason: str) -> ErrorCategory:
    return (
        ErrorCategory.CONFIG_ERROR if reason.startswith("config") else ErrorCategory.STORAGE_ERROR
    )


def _utc_now() -> datetime:
    return datetime.now(UTC)


def serve(
    settings: Settings,
    *,
    client_factory: ClientFactory,
    stop_event: threading.Event | None = None,
    clock: Callable[[], datetime] = _utc_now,
    monotonic: Callable[[], float] = time.monotonic,
    wait: Callable[[float], object] | None = None,
    exit_process: Callable[[int], object] = os._exit,
) -> int:
    stop = stop_event or threading.Event()
    wait = wait or stop.wait
    with ExitStack() as stack:
        stack.enter_context(stop_on_signals(stop))
        startup = _Startup(settings, stop, clock=clock, monotonic=monotonic, wait=wait)
        config = startup.wait_until_ready(stack)
        if config is None:
            log.info("scheduler.stopped", extra={"ready": False})
            return 0
        engine = create_db_engine(database_path(settings.data_dir))
        stack.callback(engine.dispose)
        store = SqlSourceHealthStore(engine)
        try:
            record_interrupted(store, sorted(config.sources), clock())
        except (sqlite3.Error, SQLAlchemyError, StorageLockError) as exc:
            # Not fatal: the next start-up checks again; exiting would loop on restart.
            log.error(
                "scheduler.interrupted_check_failed",
                extra={"error_category": ErrorCategory.STORAGE_ERROR, "error": str(exc)},
            )
        runner = Runner(store, clock=clock)
        jobs = []
        for source_id, source in sorted(config.sources.items()):
            schedule = source.schedule
            if schedule is None or not schedule.enabled:
                log.info("schedule.disabled", extra={"source": source_id})
                continue
            factory = ADAPTERS[source_id]
            run = factory(source.budgets.scheduled, engine, runner, client_factory)
            jobs.append(Job(source_id, schedule, run))
        maintenance = _maintenance_jobs(settings, config)
        scheduler = Scheduler(
            jobs,
            health=store.get,
            max_concurrent_runs=config.scheduler.max_concurrent_runs,
            stop_event=stop,
            clock=clock,
            wait=wait,
            maintenance=maintenance,
            schedule_state=SqlScheduleStateStore(engine),
        )
        log.info(
            "scheduler.ready",
            extra={
                "sources": [job.source_id for job in jobs],
                "maintenance": [job.job_id for job in maintenance],
                "max_concurrent_runs": config.scheduler.max_concurrent_runs,
            },
        )
        crashed = False
        try:
            scheduler.run()
        except Exception as exc:  # e.g. a health read failing: still stop the runs
            crashed = True
            log.error(
                "scheduler.loop.crashed",
                extra={"error_category": ErrorCategory.INTERNAL_ERROR, "error": str(exc)},
            )
        log.info("scheduler.stopping")
        finished = scheduler.close(config.scheduler.shutdown_grace_seconds)
        if not finished:
            log.error(
                "scheduler.shutdown.forced",
                extra={"grace_seconds": config.scheduler.shutdown_grace_seconds},
            )
            for handler in logging.getLogger().handlers:
                handler.flush()
            exit_process(1)
            return 1
        log.info("scheduler.stopped", extra={"ready": True})
        return 1 if crashed else 0
