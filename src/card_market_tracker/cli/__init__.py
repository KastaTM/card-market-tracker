"""`cmt` command line: `--version`, `healthcheck` (P00 AC-11), `db upgrade` / `db current`.

Exit codes: 0 ok, 1 unhealthy or failed, 2 configuration or usage error.
"""

from __future__ import annotations

import argparse
import json
import logging
import tempfile
from collections.abc import Sequence
from importlib.metadata import version
from pathlib import Path

from alembic.util.exc import CommandError as AlembicError
from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError

from card_market_tracker.infrastructure.config import Settings, load_settings
from card_market_tracker.infrastructure.db import migrate
from card_market_tracker.infrastructure.db.engine import create_db_engine, database_path
from card_market_tracker.infrastructure.logging import (
    ErrorCategory,
    configure_logging,
    new_run_id,
)

EXIT_OK, EXIT_UNHEALTHY, EXIT_CONFIG = 0, 1, 2
log = logging.getLogger(__name__)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="cmt", description="Card Market Tracker")
    parser.add_argument(
        "--version", action="version", version=f"cmt {version('card-market-tracker')}"
    )
    commands = parser.add_subparsers(dest="command")
    commands.add_parser("healthcheck", help="print a JSON health status; exit 0 healthy, 1 not")
    db = commands.add_parser("db", help="database migrations")
    db_commands = db.add_subparsers(dest="db_command")
    db_commands.add_parser("upgrade", help="back up an existing database, then migrate to head")
    db_commands.add_parser("current", help="print the current migration revision")
    return parser


def _check_data_dir(path: Path) -> dict[str, object]:
    if not path.is_dir():
        return {"ok": False, "path": str(path), "detail": "missing or not a directory"}
    try:
        with tempfile.NamedTemporaryFile(dir=path, prefix=".cmt-healthcheck-"):
            pass
    except OSError as exc:
        return {"ok": False, "path": str(path), "detail": f"not writable: {exc.strerror}"}
    return {"ok": True, "path": str(path)}


def _healthcheck(settings: Settings, run_id: str) -> int:
    checks = {"data_dir": _check_data_dir(settings.data_dir)}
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
    if args.command is None or (args.command == "db" and args.db_command is None):
        parser.print_help()
        return EXIT_CONFIG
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
    return _healthcheck(settings, run_id)


def _db(subcommand: str, data_dir: Path) -> int:
    path = database_path(data_dir)
    try:
        if subcommand == "current":
            revision = None
            if path.exists():  # reading never creates the database
                engine = create_db_engine(path)
                try:
                    revision = migrate.current_revision(engine)
                finally:
                    engine.dispose()
            print(json.dumps({"revision": revision}))
            return EXIT_OK
        if not data_dir.is_dir():
            raise OSError(f"data dir {data_dir} is missing or not a directory")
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
    except (migrate.BackupError, OSError, SQLAlchemyError, AlembicError) as exc:
        log.error(
            f"db.{subcommand}.failed",
            extra={"error_category": ErrorCategory.STORAGE_ERROR, "error": str(exc)},
        )
        return EXIT_UNHEALTHY
    log.info("db.upgrade.completed", extra={"revision": revision})
    print(json.dumps({"status": "ok", "revision": revision, "backup": backup and str(backup)}))
    return EXIT_OK
