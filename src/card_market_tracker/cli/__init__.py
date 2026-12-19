"""`cmt` command line: `--version`, `healthcheck` (P00 AC-11), `db upgrade` / `db current`,
`catalog import` (P01 AC-13), `sources status|enable|disable` (P02 AC-07, ADR-0005),
`backup create|verify` (P03 AC-08), `run`, the long-running scheduler (P02 AC-11,
ADR-0006; `cli/run.py`).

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
from datetime import UTC, date, datetime
from importlib.metadata import version
from pathlib import Path

from alembic.util.exc import CommandError as AlembicError
from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError

from card_market_tracker.catalog.money import Money
from card_market_tracker.cli import run
from card_market_tracker.cli.run import check_data_dir
from card_market_tracker.infrastructure.config import Settings, load_settings
from card_market_tracker.infrastructure.db import backup, migrate
from card_market_tracker.infrastructure.db.engine import create_db_engine, database_path
from card_market_tracker.infrastructure.db.observations import read_history
from card_market_tracker.infrastructure.db.source_health import SqlSourceHealthStore
from card_market_tracker.infrastructure.db.unit_of_work import SqlUnitOfWork, read_unit_state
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
    SOURCE_HOSTS,
    DisabledReason,
    SourceHealth,
    disable,
    enable,
    host_hold,
    release,
    siblings_of,
)
from card_market_tracker.infrastructure.sources.outcomes import RunOutcome
from card_market_tracker.infrastructure.sources.tcgdex.adapter import TcgdexAdapter
from card_market_tracker.infrastructure.sources.tcgdex.contract import valid_set_codes
from card_market_tracker.infrastructure.sources.tcgdex.importer import tcgdex_policy
from card_market_tracker.infrastructure.sources.tcgdex.market import (
    MARKET_SOURCE,
    TcgdexMarketAdapter,
    missing_sets,
)
from card_market_tracker.normalization.catalog_service import CatalogService
from card_market_tracker.observations.history import HistoryFilter, ProductSeries
from card_market_tracker.observations.market import check_window_days
from card_market_tracker.observations.prices import PriceType
from card_market_tracker.observations.store import StoredObservation, UnknownProductError

EXIT_OK, EXIT_UNHEALTHY, EXIT_CONFIG = 0, 1, 2
log = logging.getLogger(__name__)


def utc_now() -> datetime:
    """The clock of the source commands (tests replace it)."""
    return datetime.now(UTC)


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
    backups = commands.add_parser("backup", help="backups of the database")
    backup_commands = backups.add_subparsers(dest="backup_command")
    backup_commands.add_parser("create", help="make a verified backup, then rotate the old ones")
    verify = backup_commands.add_parser("verify", help="check a backup file; changes nothing")
    verify.add_argument("file", type=Path)
    catalog = commands.add_parser("catalog", help="canonical catalog")
    catalog_commands = catalog.add_subparsers(dest="catalog_command")
    importer = catalog_commands.add_parser("import", help="import catalog entries from a source")
    importer.add_argument("--source", required=True, choices=sorted(SOURCES))
    importer.add_argument(
        "--set", dest="set_id", type=_set_id, help="one source set ID (default: every set)"
    )
    _add_budget_flags(importer)
    market = commands.add_parser("market", help="market prices")
    market_commands = market.add_subparsers(dest="market_command")
    fetch = market_commands.add_parser("fetch", help="fetch, map and store market prices")
    fetch.add_argument("--source", required=True, choices=sorted(MARKET_SOURCES))
    fetch.add_argument(
        "--set", dest="set_id", type=_set_id, help="one set code (default: the source's watchlist)"
    )
    _add_budget_flags(fetch)
    history = commands.add_parser("history", help="stored price history (read only)")
    history_commands = history.add_subparsers(dest="history_command")
    show = history_commands.add_parser("show", help="print a product's prices as JSON")
    show.add_argument("--product", dest="product_id", type=_positive_int, required=True)
    show.add_argument("--price-type", type=PriceType, choices=list(PriceType))
    show.add_argument(
        "--window", type=_window, help="days a price covers, or `none` (default: every window)"
    )
    show.add_argument("--from", dest="first_day", type=_day, help="first UTC day, YYYY-MM-DD")
    show.add_argument("--to", dest="last_day", type=_day, help="last UTC day, included")
    show.add_argument("--include-anomalies", action="store_true", help="also return flagged prices")
    sources = commands.add_parser("sources", help="source health (config/sources.toml)")
    sources_commands = sources.add_subparsers(dest="sources_command")
    sources_commands.add_parser("status", help="print the health of every configured source")
    for name, text in (("enable", "leave DISABLED"), ("disable", "mark DISABLED (reason OWNER)")):
        sources_commands.add_parser(name, help=text).add_argument("source_id")
    return parser


def _add_budget_flags(parser: argparse.ArgumentParser) -> None:
    """One run's budget instead of the manual one of config/sources.toml (ADR-0005)."""
    parser.add_argument("--max-requests", type=_positive_int, help="request budget of this run")
    parser.add_argument(
        "--max-duration", type=_positive_int, help="time budget of this run, in seconds"
    )


def _set_id(value: str) -> str:
    if not value.strip():
        raise argparse.ArgumentTypeError("must not be blank")
    return value.strip()


def _positive_int(value: str) -> int:
    if not (value.isascii() and value.isdigit() and 0 < int(value) < 2**63):  # SQLite INTEGER
        raise argparse.ArgumentTypeError("must be a positive integer")
    return int(value)


def _window(value: str) -> frozenset[int | None]:
    window = None if value == "none" else _positive_int(value)
    try:
        check_window_days(window)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc
    return frozenset({window})


def _day(value: str) -> date:
    try:
        day = date.fromisoformat(value)
    except ValueError:
        day = None
    if day is None or day.isoformat() != value:  # `20261101` is ISO 8601 too
        raise argparse.ArgumentTypeError("must be a date, YYYY-MM-DD")
    return day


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
        or (args.command == "backup" and args.backup_command is None)
        or (args.command == "catalog" and args.catalog_command is None)
        or (args.command == "sources" and args.sources_command is None)
        or (args.command == "market" and args.market_command is None)
        or (args.command == "history" and args.history_command is None)
    ):
        parser.print_help()
        return EXIT_CONFIG
    if args.command == "catalog" and args.source != "tcgdex" and args.set_id is not None:
        parser.error("--set applies only to --source tcgdex")
    if args.command == "catalog" and args.source != "tcgdex" and _budget_flags(args):
        parser.error("--max-requests and --max-duration apply only to --source tcgdex")
    wanted = None
    if args.command == "history":
        try:
            wanted = HistoryFilter(
                price_type=args.price_type,
                windows=args.window,
                first_day=args.first_day,
                last_day=args.last_day,
                include_anomalies=args.include_anomalies,
            )
        except ValueError as exc:
            parser.error(str(exc))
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
        return _db(args.db_command, settings)
    if args.command == "backup":
        if args.backup_command == "create":
            return _backup_create(settings)
        return _backup_verify(args.file)
    if args.command == "catalog":
        return _catalog_import(args.source, args.set_id, settings.data_dir, _budget_flags(args))
    if args.command == "sources":
        return _sources(args.sources_command, getattr(args, "source_id", None), settings.data_dir)
    if args.command == "market":
        return _market_fetch(args.source, args.set_id, settings.data_dir, _budget_flags(args))
    if wanted is not None:
        return _history_show(args.product_id, wanted, settings.data_dir)
    if args.command == "run":
        return run.serve(settings, client_factory=lambda source: source_client(source))
    return _healthcheck(settings, run_id)


def _budget_flags(args: argparse.Namespace) -> dict[str, int]:
    """The fields of `Budget` given on the command line."""
    flags = {"max_requests": args.max_requests, "max_duration_seconds": args.max_duration}
    return {name: value for name, value in flags.items() if value is not None}


def _db(subcommand: str, settings: Settings) -> int:
    data_dir, folder = settings.data_dir, settings.backups_path
    path = database_path(data_dir)
    try:
        if subcommand == "current":
            print(json.dumps({"revision": migrate.read_revision(path)}))
            return EXIT_OK
        if not data_dir.is_dir():
            raise OSError(f"data dir {data_dir} is missing or not a directory")
        with writer_lock(data_dir):
            copy = None
            if path.exists() and path.stat().st_size > 0:
                with backup.backup_lock(folder):  # rotation deletes pre-migration copies
                    copy = migrate.backup_database(path, folder)
                log.info("db.backup.completed", extra={"backup": str(copy)})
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
    print(json.dumps({"status": "ok", "revision": revision, "backup": copy and str(copy)}))
    return EXIT_OK


def _backup_create(settings: Settings) -> int:
    """Takes the backup lock, not the writer lock: it works while `cmt run` runs."""
    database = database_path(settings.data_dir)
    result = backup.run_backup(database, settings.backups_path, datetime.now(UTC)).result
    if result is None:
        return EXIT_UNHEALTHY
    print(
        json.dumps(
            {
                "status": "ok",
                "file": str(result.path),
                "size_bytes": result.size_bytes,
                "row_counts": result.row_counts,
                "removed": result.removed,
            }
        )
    )
    return EXIT_OK


def _backup_verify(path: Path) -> int:
    try:
        info = backup.verify_copy(path)
    except (migrate.BackupError, sqlite3.Error, OSError) as exc:
        log.error(
            "backup.verify.failed",
            extra={
                "error_category": ErrorCategory.STORAGE_ERROR,
                "file": str(path),
                "error": str(exc),
            },
        )
        return EXIT_UNHEALTHY
    print(json.dumps({"status": "ok", "file": str(path), **asdict(info)}))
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
                health = store.get(configured_id)
                siblings = [store.get(sibling) for sibling in siblings_of(configured_id)]
                hold = host_hold([health, *siblings], utc_now())
                blocked = hold is not None and hold.until is None
                rows.append(
                    {
                        **_health_json(health),
                        "schedule_enabled": None if schedule is None else schedule.enabled,
                        "host": SOURCE_HOSTS.get(configured_id),
                        "host_blocked_by": hold.blocked_by if hold and blocked else None,
                    }
                )
            print(json.dumps({"sources": rows}))
            return EXIT_OK
        assert source_id is not None
        now = utc_now()
        with writer_lock(data_dir):  # ADR-0006: a write command refuses while `cmt run` runs
            if subcommand == "enable":
                # The Owner's explicit release of the host (ADR-0010 section 1): the deferrals of
                # its other sources end too; a block is lifted only on the source named.
                for sibling in siblings_of(source_id):
                    store.update(sibling, lambda health: release(health, now))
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


def _history_show(product_id: int, wanted: HistoryFilter, data_dir: Path) -> int:
    """`history show` (P03 AC-07). Takes no lock, so it works while `cmt run` runs."""
    path = database_path(data_dir)
    error = _not_at_head(path)
    if error is not None:
        return _history_failed(error)
    engine = create_db_engine(path)
    try:
        with read_history(engine) as history:
            found = history.prices(product_id, wanted, datetime.now(UTC))
    except UnknownProductError:
        log.error(
            "history.unknown_product",
            extra={"error_category": ErrorCategory.CONFIG_ERROR, "product_id": product_id},
        )
        return EXIT_CONFIG
    except (sqlite3.Error, SQLAlchemyError, OSError) as exc:
        return _history_failed(str(exc))
    finally:
        engine.dispose()
    first, last = wanted.first_day, wanted.last_day
    print(
        json.dumps(
            {
                "product_id": product_id,
                "from": None if first is None else first.isoformat(),
                "to": None if last is None else last.isoformat(),
                "include_anomalies": wanted.include_anomalies,
                "series": [_series_json(series) for series in found],
            }
        )
    )
    return EXIT_OK


def _history_failed(error: str) -> int:
    log.error(
        "history.show.failed",
        extra={"error_category": ErrorCategory.STORAGE_ERROR, "error": error},
    )
    return EXIT_UNHEALTHY


def _series_json(series: ProductSeries) -> dict[str, object]:
    latest = series.latest
    return {
        "source": series.key.source,
        "price_type": series.key.price_type.value,
        "window_days": series.key.window_days,
        "latest": None
        if latest is None
        else {
            **_value_json(latest.observation),
            "age_seconds": int(latest.age.total_seconds()),
        },
        "values": [_value_json(value) for value in series.values],
    }


def _value_json(value: StoredObservation) -> dict[str, object]:
    money, verdict = value.money, value.verdict
    reference = None
    if verdict.reference_minor is not None:
        reference = Money.from_minor_units(verdict.reference_minor, money.currency)
    return {
        "day": value.day.isoformat(),
        "amount": f"{money.amount:f}",
        "currency": money.currency,
        "vat": value.vat.value,
        "observed_at": value.observed_at.isoformat(),
        "fetched_at": value.fetched_at.isoformat(),
        "language_agnostic": value.language_agnostic,
        "anomaly_reason": None if verdict.reason is None else verdict.reason.value,
        "reference": None if reference is None else f"{reference.amount:f}",
        "lasting_move": verdict.lasting_move,
    }


MARKET_SOURCES = (MARKET_SOURCE,)


def _market_fetch(source: str, set_id: str | None, data_dir: Path, flags: dict[str, int]) -> int:
    """`market fetch` through the runner with the manual budget: validates and maps prices
    (P02 AC-10) and stores them as daily snapshots (P03 AC-05). Sets already fetched today
    (UTC) are skipped without a request (ADR-0010 section 2); no flag bypasses that."""
    budget = _manual_budget(source, flags)
    if budget is None:
        return EXIT_CONFIG
    listed = [set_id] if set_id else load_sources_config().sources[source].watchlist
    set_ids = tuple(dict.fromkeys(listed))  # duplicates fetch once
    if not valid_set_codes(set_ids):  # each code goes into a URL path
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
    adapter = TcgdexMarketAdapter(
        CatalogService(CATALOG_AUTHORITIES), set_ids=set_ids, clock=utc_now
    )
    stop_event = threading.Event()
    try:
        with writer_lock(data_dir), stop_on_signals(stop_event):
            if not missing_sets(read_unit_state(engine, source), set_ids, utc_now().date()):
                log.info("market.fetch.skipped", extra={"source": source, "sets": list(set_ids)})
                print(json.dumps({"status": "skipped", "source": source, "sets": list(set_ids)}))
                return EXIT_OK
            report = Runner(SqlSourceHealthStore(engine), clock=utc_now).run(
                adapter,
                client_factory=lambda: source_client(source),
                budget=budget,
                uow=SqlUnitOfWork(engine),
                stop_event=stop_event,
            )
    except (StorageLockError, sqlite3.Error, SQLAlchemyError, OSError) as exc:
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


def _manual_budget(source: str, flags: dict[str, int]) -> Budget | None:
    """The source's manual budget from `config/sources.toml` (ADR-0005), with the values
    given on the command line instead of the configured ones, or None after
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
    return configured[source].budgets.manual.model_copy(update=flags)


def _catalog_import(source: str, set_id: str | None, data_dir: Path, flags: dict[str, int]) -> int:
    budget = None
    if source == "tcgdex":  # the curated file makes no requests: no budget, no health
        budget = _manual_budget(source, flags)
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
            report = Runner(SqlSourceHealthStore(engine), clock=utc_now).run(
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
