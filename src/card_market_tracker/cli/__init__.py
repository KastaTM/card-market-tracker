"""`cmt` command line: `--version`, `healthcheck` (P00 AC-11), `db upgrade` / `db current`,
`catalog import` (P01 AC-13), `sources status|enable|disable` (P02 AC-07, ADR-0005),
`run`, the long-running scheduler (P02 AC-11, ADR-0006; `cli/run.py`).

Exit codes: 0 ok, 1 unhealthy or failed, 2 configuration or usage error.
"""

from __future__ import annotations

import argparse
import json
import logging
import sqlite3
import threading
from collections.abc import Sequence
from contextlib import ExitStack
from dataclasses import asdict
from datetime import UTC, datetime
from importlib.metadata import version
from pathlib import Path

from alembic.util.exc import CommandError as AlembicError
from pydantic import TypeAdapter, ValidationError
from sqlalchemy.exc import SQLAlchemyError

from card_market_tracker.cli import run
from card_market_tracker.cli.run import check_data_dir
from card_market_tracker.infrastructure.config import Settings, load_settings
from card_market_tracker.infrastructure.db import migrate
from card_market_tracker.infrastructure.db.engine import create_db_engine, database_path
from card_market_tracker.infrastructure.db.source_health import SqlSourceHealthStore
from card_market_tracker.infrastructure.db.unit_of_work import SqlUnitOfWork
from card_market_tracker.infrastructure.db.write_lock import StorageLockError, writer_lock
from card_market_tracker.infrastructure.http import HOST_LIMITER, SourceClient
from card_market_tracker.infrastructure.logging import (
    ErrorCategory,
    configure_logging,
    current_run_id,
    new_run_id,
)
from card_market_tracker.infrastructure.sources.authorities import CATALOG_AUTHORITIES
from card_market_tracker.infrastructure.sources.catalog_import import CatalogImportError
from card_market_tracker.infrastructure.sources.config import (
    Budget,
    SourcesConfigError,
    load_sources_config,
)
from card_market_tracker.infrastructure.sources.curated_sealed.importer import (
    CuratedSealedImporter,
    SealedImportCounts,
)
from card_market_tracker.infrastructure.sources.framework import (
    Runner,
    log_system_events,
    stop_on_signals,
)
from card_market_tracker.infrastructure.sources.health import (
    DisabledReason,
    SourceHealth,
    disable,
    enable,
)
from card_market_tracker.infrastructure.sources.outcomes import RunOutcome
from card_market_tracker.infrastructure.sources.tcgdex.adapter import TcgdexAdapter
from card_market_tracker.infrastructure.sources.tcgdex.contract import TcgdexId
from card_market_tracker.infrastructure.sources.tcgdex.importer import tcgdex_policy
from card_market_tracker.infrastructure.sources.tcgdex.market import (
    MARKET_SOURCE,
    TcgdexMarketAdapter,
)
from card_market_tracker.normalization.catalog_service import CatalogService

EXIT_OK, EXIT_UNHEALTHY, EXIT_CONFIG = 0, 1, 2
log = logging.getLogger(__name__)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="cmt", description="Card Market Tracker")
    parser.add_argument(
        "--version", action="version", version=f"cmt {version('card-market-tracker')}"
    )
    commands = parser.add_subparsers(dest="command")
    commands.add_parser("run", help="run the scheduler until SIGTERM (container CMD)")
    commands.add_parser("healthcheck", help="print a JSON health status; exit 0 healthy, 1 not")
    db = commands.add_parser("db", help="database migrations")
    db_commands = db.add_subparsers(dest="db_command")
    db_commands.add_parser("upgrade", help="back up an existing database, then migrate to head")
    db_commands.add_parser("current", help="print the current migration revision")
    catalog = commands.add_parser("catalog", help="canonical catalog")
    catalog_commands = catalog.add_subparsers(dest="catalog_command")
    importer = catalog_commands.add_parser("import", help="import catalog entries from a source")
    importer.add_argument("--source", required=True, choices=sorted(SOURCES))
    importer.add_argument(
        "--set", dest="set_id", type=_set_id, help="one source set ID (default: every set)"
    )
    market = commands.add_parser("market", help="market prices (not stored before P3)")
    market_commands = market.add_subparsers(dest="market_command")
    fetch = market_commands.add_parser("fetch", help="fetch, map and normalize market prices")
    fetch.add_argument("--source", required=True, choices=sorted(MARKET_SOURCES))
    fetch.add_argument(
        "--set", dest="set_id", type=_set_id, help="one set code (default: the source's watchlist)"
    )
    sources = commands.add_parser("sources", help="source health (config/sources.toml)")
    sources_commands = sources.add_subparsers(dest="sources_command")
    sources_commands.add_parser("status", help="print the health of every configured source")
    for name, text in (("enable", "leave DISABLED"), ("disable", "mark DISABLED (reason OWNER)")):
        sources_commands.add_parser(name, help=text).add_argument("source_id")
    return parser


def _set_id(value: str) -> str:
    if not value.strip():
        raise argparse.ArgumentTypeError("must not be blank")
    return value.strip()


def _healthcheck(settings: Settings, run_id: str) -> int:
    checks = {"data_dir": check_data_dir(settings.data_dir)}
    healthy = all(check["ok"] for check in checks.values())
    status = {
        "status": "ok" if healthy else "unhealthy",
        "version": version("card-market-tracker"),
        "run_id": run_id,
        "checks": checks,
    }
    print(json.dumps(status))
    if healthy:
        log.info("healthcheck.completed", extra={"status": "ok"})
        return EXIT_OK
    log.error(
        "healthcheck.failed",
        extra={"error_category": ErrorCategory.HEALTHCHECK_FAILED, "checks": checks},
    )
    return EXIT_UNHEALTHY


def main(argv: Sequence[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    if (
        args.command is None
        or (args.command == "db" and args.db_command is None)
        or (args.command == "catalog" and args.catalog_command is None)
        or (args.command == "sources" and args.sources_command is None)
        or (args.command == "market" and args.market_command is None)
    ):
        parser.print_help()
        return EXIT_CONFIG
    if args.command == "catalog" and args.source != "tcgdex" and args.set_id is not None:
        parser.error("--set applies only to --source tcgdex")
    run_id = new_run_id()
    try:
        settings = load_settings()
    except ValidationError as exc:
        configure_logging("INFO")
        fields = sorted({".".join(map(str, e["loc"])) for e in exc.errors(include_input=False)})
        log.error(
            "config.invalid",
            extra={"error_category": ErrorCategory.CONFIG_ERROR, "fields": fields},
        )
        return EXIT_CONFIG
    except (OSError, UnicodeDecodeError) as exc:  # e.g. unreadable or non-UTF-8 .env
        configure_logging("INFO")
        log.error(
            "config.unreadable",
            extra={"error_category": ErrorCategory.CONFIG_ERROR, "error": type(exc).__name__},
        )
        return EXIT_CONFIG
    configure_logging(settings.log_level)
    log.debug(
        "config.loaded",
        extra={
            "data_dir": str(settings.data_dir),
            "telegram_configured": settings.telegram_bot_token is not None,
        },
    )
    if args.command == "db":
        return _db(args.db_command, settings.data_dir)
    if args.command == "catalog":
        return _catalog_import(args.source, args.set_id, settings.data_dir)
    if args.command == "sources":
        return _sources(args.sources_command, getattr(args, "source_id", None), settings.data_dir)
    if args.command == "market":
        return _market_fetch(args.source, args.set_id, settings.data_dir)
    if args.command == "run":
        return run.serve(settings, client_factory=lambda source: source_client(source))
    return _healthcheck(settings, run_id)


def _db(subcommand: str, data_dir: Path) -> int:
    path = database_path(data_dir)
    try:
        if subcommand == "current":
            print(json.dumps({"revision": migrate.read_revision(path)}))
            return EXIT_OK
        if not data_dir.is_dir():
            raise OSError(f"data dir {data_dir} is missing or not a directory")
        with writer_lock(data_dir):
            backup = None
            if path.exists() and path.stat().st_size > 0:
                backup = migrate.backup_database(path, data_dir / "backups")
                log.info("db.backup.completed", extra={"backup": str(backup)})
            engine = create_db_engine(path)
            try:
                migrate.upgrade(engine)
                revision = migrate.current_revision(engine)
            finally:
                engine.dispose()
    except (
        migrate.BackupError,
        StorageLockError,
        OSError,
        sqlite3.Error,
        SQLAlchemyError,
        AlembicError,
    ) as exc:
        log.error(
            f"db.{subcommand}.failed",
            extra={"error_category": ErrorCategory.STORAGE_ERROR, "error": str(exc)},
        )
        return EXIT_UNHEALTHY
    log.info("db.upgrade.completed", extra={"revision": revision})
    print(json.dumps({"status": "ok", "revision": revision, "backup": backup and str(backup)}))
    return EXIT_OK


SOURCES = ("curated-sealed", "tcgdex")
CURATED_SEALED_DIR = Path("catalog", "sealed")  # under the data dir


def source_client(source: str) -> SourceClient:
    """The HTTP client for `source` (tests replace this to use a mock transport)."""
    purpose = "personal price tracking" if source in MARKET_SOURCES else "personal catalog sync"
    user_agent = f"card-market-tracker/{version('card-market-tracker')} ({purpose})"
    return SourceClient(tcgdex_policy(user_agent, source), limiter=HOST_LIMITER)


def _not_at_head(path: Path) -> str | None:
    """Why the database cannot be used yet, or None when it is at the latest migration."""
    try:
        current = migrate.read_revision(path) if path.exists() else None
    except (sqlite3.Error, SQLAlchemyError) as exc:
        return str(exc)
    if current is None or current != migrate.head_revision():
        return "database is not at the latest migration: run `cmt db upgrade`"
    return None


def _sources(subcommand: str, source_id: str | None, data_dir: Path) -> int:
    try:
        configured = load_sources_config().sources
    except SourcesConfigError as exc:
        log.error(
            "config.invalid",
            extra={"error_category": ErrorCategory.CONFIG_ERROR, "error": str(exc)},
        )
        return EXIT_CONFIG
    if source_id is not None and source_id not in configured:
        log.error(
            "sources.unknown",
            extra={"error_category": ErrorCategory.CONFIG_ERROR, "source": source_id},
        )
        return EXIT_CONFIG
    path = database_path(data_dir)
    error = _not_at_head(path)
    if error is not None:
        log.error(
            f"sources.{subcommand}.failed",
            extra={"error_category": ErrorCategory.STORAGE_ERROR, "error": error},
        )
        return EXIT_UNHEALTHY
    engine = create_db_engine(path)
    try:
        store = SqlSourceHealthStore(engine)
        if subcommand == "status":
            rows = []
            for configured_id, config in sorted(configured.items()):
                schedule = config.schedule
                rows.append(
                    {
                        **_health_json(store.get(configured_id)),
                        "schedule_enabled": None if schedule is None else schedule.enabled,
                    }
                )
            print(json.dumps({"sources": rows}))
            return EXIT_OK
        assert source_id is not None
        now = datetime.now(UTC)
        with writer_lock(data_dir):  # ADR-0006: a write command refuses while `cmt run` runs
            if subcommand == "enable":
                _, transition = store.update(source_id, lambda health: enable(health, now))
            else:
                change = lambda health: disable(health, DisabledReason.OWNER, now)  # noqa: E731
                _, transition = store.update(source_id, change)
        log_system_events(transition.events, transition.health, current_run_id())
    except (StorageLockError, sqlite3.Error, SQLAlchemyError, OSError, ValueError) as exc:
        log.error(
            f"sources.{subcommand}.failed",
            extra={"error_category": ErrorCategory.STORAGE_ERROR, "error": str(exc)},
        )
        return EXIT_UNHEALTHY
    finally:
        engine.dispose()
    print(json.dumps({"status": "ok", **_health_json(transition.health)}))
    return EXIT_OK


def _health_json(health: SourceHealth) -> dict[str, object]:
    return {
        key: value.isoformat() if isinstance(value, datetime) else value
        for key, value in asdict(health).items()
    }


MARKET_SOURCES = (MARKET_SOURCE,)
_TCGDEX_ID: TypeAdapter[str] = TypeAdapter(TcgdexId)


def _market_fetch(source: str, set_id: str | None, data_dir: Path) -> int:
    """`market fetch` through the runner with the manual budget (P02 AC-10): validates, maps
    and normalizes prices into observations, which are counted, never stored (P3)."""
    budget = _manual_budget(source)
    if budget is None:
        return EXIT_CONFIG
    listed = [set_id] if set_id else load_sources_config().sources[source].watchlist
    try:  # each code goes into a URL path: the TCGdex ID rules apply; duplicates fetch once
        set_ids = tuple(dict.fromkeys(_TCGDEX_ID.validate_python(code) for code in listed))
    except ValidationError:
        log.error(
            "config.invalid",
            extra={"error_category": ErrorCategory.CONFIG_ERROR, "error": "invalid set code"},
        )
        return EXIT_CONFIG
    if not set_ids:
        log.error(
            "config.invalid",
            extra={
                "error_category": ErrorCategory.CONFIG_ERROR,
                "error": f"no --set and an empty watchlist for {source}",
            },
        )
        return EXIT_CONFIG
    path = database_path(data_dir)
    error = _not_at_head(path)
    if error is not None:
        log.error(
            "market.fetch.failed",
            extra={"error_category": ErrorCategory.STORAGE_ERROR, "source": source, "error": error},
        )
        return EXIT_UNHEALTHY
    engine = create_db_engine(path)
    adapter = TcgdexMarketAdapter(CatalogService(CATALOG_AUTHORITIES), set_ids=set_ids)
    stop_event = threading.Event()
    try:
        with writer_lock(data_dir), stop_on_signals(stop_event):  # candidates are writes
            report = Runner(SqlSourceHealthStore(engine)).run(
                adapter,
                client_factory=lambda: source_client(source),
                budget=budget,
                uow=SqlUnitOfWork(engine),
                stop_event=stop_event,
            )
    except (StorageLockError, OSError) as exc:
        log.error(
            "market.fetch.failed",
            extra={
                "error_category": ErrorCategory.STORAGE_ERROR,
                "source": source,
                "error": str(exc),
            },
        )
        return EXIT_UNHEALTHY
    finally:
        engine.dispose()
    summary = {"source": source, "sets": list(set_ids), **asdict(adapter.counts)}
    if report.outcome is RunOutcome.SUCCEEDED:
        log.info("market.fetch.completed", extra={"counts": asdict(adapter.counts)})
        print(json.dumps({"status": "ok", **summary}))
        return EXIT_OK
    extra: dict[str, object] = {"source": source, "outcome": report.outcome.value}
    if report.outcome is RunOutcome.SKIPPED_DISABLED:
        extra["hint"] = f"the source is DISABLED: `cmt sources enable {source}`"
    elif report.category is not None:
        extra["error_category"] = report.category
    log.error("market.fetch.failed", extra={**extra, "counts": asdict(adapter.counts)})
    print(json.dumps({"status": "failed", **summary, "outcome": report.outcome.value}))
    return EXIT_UNHEALTHY


def _manual_budget(source: str) -> Budget | None:
    """The source's manual budget from `config/sources.toml` (ADR-0005), or None after
    logging a `CONFIG_ERROR`: the command then exits 2 before any request (ADR-0006)."""
    try:
        configured = load_sources_config().sources
    except SourcesConfigError as exc:
        log.error(
            "config.invalid",
            extra={"error_category": ErrorCategory.CONFIG_ERROR, "error": str(exc)},
        )
        return None
    if source not in configured:
        log.error(
            "config.invalid",
            extra={
                "error_category": ErrorCategory.CONFIG_ERROR,
                "error": f"no [sources.{source}] table in the sources file",
            },
        )
        return None
    return configured[source].budgets.manual


def _catalog_import(source: str, set_id: str | None, data_dir: Path) -> int:
    budget = None
    if source == "tcgdex":  # the curated file makes no requests: no budget, no health
        budget = _manual_budget(source)
        if budget is None:
            return EXIT_CONFIG
    path = database_path(data_dir)
    error = _not_at_head(path)
    if error is not None:
        log.error(
            "catalog.import.failed",
            extra={"error_category": ErrorCategory.STORAGE_ERROR, "source": source, "error": error},
        )
        return EXIT_UNHEALTHY
    with ExitStack() as stack:
        try:
            stack.enter_context(writer_lock(data_dir))  # ADR-0006: one writer process
        except (StorageLockError, OSError) as exc:
            log.error(
                "catalog.import.failed",
                extra={
                    "error_category": ErrorCategory.STORAGE_ERROR,
                    "source": source,
                    "error": str(exc),
                },
            )
            return EXIT_UNHEALTHY
        if budget is not None:
            return _run_tcgdex_import(set_id, budget, path)
        return _run_sealed_import(data_dir, path)


def _run_tcgdex_import(set_id: str | None, budget: Budget, path: Path) -> int:
    """`catalog import --source tcgdex` through the runner (ADR-0005; closes TD-013)."""
    source = TcgdexAdapter.source_id
    engine = create_db_engine(path)
    adapter = TcgdexAdapter(CatalogService(CATALOG_AUTHORITIES), set_id=set_id)
    stop_event = threading.Event()
    try:
        with stop_on_signals(stop_event):
            report = Runner(SqlSourceHealthStore(engine)).run(
                adapter,
                client_factory=lambda: source_client(source),
                budget=budget,
                uow=SqlUnitOfWork(engine),
                stop_event=stop_event,
            )
    finally:
        engine.dispose()
    if report.outcome is RunOutcome.SUCCEEDED:
        print(json.dumps({"status": "ok", "source": source, **asdict(adapter.counts)}))
        return EXIT_OK
    extra: dict[str, object] = {"source": source, "outcome": report.outcome.value}
    if report.outcome is RunOutcome.SKIPPED_DISABLED:
        extra["hint"] = f"the source is DISABLED: `cmt sources enable {source}`"
    elif report.outcome is RunOutcome.FAILED:
        extra["error_category"] = report.category
        extra["set_id"] = adapter.current_set
        if adapter.error is not None:
            extra["error"] = str(adapter.error)
    log.error("catalog.import.failed", extra=extra)
    return EXIT_UNHEALTHY


def _run_sealed_import(data_dir: Path, path: Path) -> int:
    source = "curated-sealed"
    engine = create_db_engine(path)
    service = CatalogService(CATALOG_AUTHORITIES)
    counts: SealedImportCounts
    try:
        directory = data_dir / CURATED_SEALED_DIR
        counts = CuratedSealedImporter(directory, SqlUnitOfWork(engine), service).run()
    except CatalogImportError as exc:
        log.error(
            "catalog.import.failed",
            extra={
                "error_category": exc.category,
                "source": source,
                "set_id": exc.set_id,
                "error": str(exc),
            },
        )
        return EXIT_UNHEALTHY
    except (StorageLockError, sqlite3.Error, SQLAlchemyError) as exc:
        log.error(
            "catalog.import.failed",
            extra={
                "error_category": ErrorCategory.STORAGE_ERROR,
                "source": source,
                "error": str(exc),
            },
        )
        return EXIT_UNHEALTHY
    finally:
        engine.dispose()
    print(json.dumps({"status": "ok", "source": source, **asdict(counts)}))
    return EXIT_OK
