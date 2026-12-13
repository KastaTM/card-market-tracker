"""Structured JSON logging with a per-run `run_id` (context §6.6, AC-09).

Every record is one JSON line: `ts` (UTC, ISO-8601), `level`, `logger`,
`event`, `run_id`, plus any `extra` fields. Records at ERROR or above always
carry an `error_category` from the closed `ErrorCategory` enum, documented in
docs/ARCHITECTURE.md.
"""

from __future__ import annotations

import json
import logging
import sys
import uuid
from contextvars import ContextVar
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, TextIO


class ErrorCategory(StrEnum):
    CONFIG_ERROR = "CONFIG_ERROR"
    NETWORK_ERROR = "NETWORK_ERROR"
    SOURCE_UNAVAILABLE = "SOURCE_UNAVAILABLE"
    RATE_LIMITED = "RATE_LIMITED"
    ACCESS_BLOCKED = "ACCESS_BLOCKED"
    INVALID_PAYLOAD = "INVALID_PAYLOAD"
    SCHEMA_CHANGED = "SCHEMA_CHANGED"
    EMPTY_RESULT = "EMPTY_RESULT"
    BUDGET_EXCEEDED = "BUDGET_EXCEEDED"
    STORAGE_ERROR = "STORAGE_ERROR"
    ALERT_DELIVERY_FAILED = "ALERT_DELIVERY_FAILED"
    HEALTHCHECK_FAILED = "HEALTHCHECK_FAILED"
    INTERNAL_ERROR = "INTERNAL_ERROR"


_RUN_ID: ContextVar[str] = ContextVar("cmt_run_id", default="unset")
_RESERVED = frozenset(vars(logging.makeLogRecord({}))) | {"message", "asctime", "taskName"}
_HANDLER_MARK = "_cmt_json_handler"
_CATEGORY_VALUES = frozenset(c.value for c in ErrorCategory)


def new_run_id() -> str:
    """Start a new run: every following record in this context carries this id."""
    run_id = uuid.uuid4().hex
    _RUN_ID.set(run_id)
    return run_id


def current_run_id() -> str:
    return _RUN_ID.get()


def _category(raw: object, levelno: int) -> str | None:
    if isinstance(raw, str) and raw in _CATEGORY_VALUES:
        return raw
    return ErrorCategory.INTERNAL_ERROR.value if levelno >= logging.ERROR else None


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        data: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "event": record.getMessage(),
            "run_id": _RUN_ID.get(),
        }
        for key, value in vars(record).items():
            if key not in _RESERVED and key != "error_category" and not key.startswith("_"):
                data[key] = value
        category = _category(vars(record).get("error_category"), record.levelno)
        if category is not None:
            data["error_category"] = category
        if record.exc_info:
            data["exc_info"] = self.formatException(record.exc_info)
        return json.dumps(data, default=str, ensure_ascii=False)


def configure_logging(level: str, stream: TextIO | None = None) -> None:
    """Send JSON lines to `stream` (stderr by default); replaces a previous CMT handler."""
    root = logging.getLogger()
    for handler in [h for h in root.handlers if getattr(h, _HANDLER_MARK, False)]:
        root.removeHandler(handler)
    handler = logging.StreamHandler(stream or sys.stderr)
    handler.setFormatter(JsonFormatter())
    setattr(handler, _HANDLER_MARK, True)
    root.addHandler(handler)
    root.setLevel(level)
    # `httpx`/`httpcore` log full URLs and headers below WARNING (ARCHITECTURE logging rule).
    for name in ("httpx", "httpcore"):
        logging.getLogger(name).setLevel(logging.WARNING)
