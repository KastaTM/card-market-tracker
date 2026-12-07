"""`cmt` command line (AC-11): `cmt --version`, `cmt healthcheck`.

Exit codes: 0 healthy, 1 unhealthy, 2 configuration or usage error.
"""

from __future__ import annotations

import argparse
import json
import logging
import tempfile
from collections.abc import Sequence
from importlib.metadata import version
from pathlib import Path

from pydantic import ValidationError

from card_market_tracker.infrastructure.config import Settings, load_settings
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
    if args.command is None:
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
    return _healthcheck(settings, run_id)
