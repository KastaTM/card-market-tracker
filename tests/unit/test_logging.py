"""AC-09: JSON log lines, UTC timestamps, run_id, closed error categories."""

from __future__ import annotations

import io
import json
import logging
from datetime import datetime
from typing import Any

import pytest
from pydantic import SecretStr

from card_market_tracker.infrastructure import logging as cmt_logging
from card_market_tracker.infrastructure.logging import ErrorCategory


@pytest.fixture
def stream() -> io.StringIO:
    buffer = io.StringIO()
    cmt_logging.configure_logging("DEBUG", stream=buffer)
    return buffer


def _records(stream: io.StringIO) -> list[dict[str, Any]]:
    return [json.loads(line) for line in stream.getvalue().splitlines()]


def test_log_format(stream: io.StringIO) -> None:
    cmt_logging.new_run_id()
    logging.getLogger("cmt.test").info("something.happened", extra={"items": 3})
    (record,) = _records(stream)
    assert {"ts", "level", "logger", "event", "run_id"} <= set(record)
    ts = datetime.fromisoformat(record["ts"])
    assert ts.utcoffset() is not None and ts.utcoffset().total_seconds() == 0  # type: ignore[union-attr]
    assert record["level"] == "INFO"
    assert record["logger"] == "cmt.test"
    assert record["event"] == "something.happened"
    assert record["items"] == 3
    assert "error_category" not in record


def test_run_id_propagates(stream: io.StringIO) -> None:
    run_id = cmt_logging.new_run_id()
    logging.getLogger("a").info("one")
    logging.getLogger("b.c").warning("two")
    assert {r["run_id"] for r in _records(stream)} == {run_id}
    assert cmt_logging.new_run_id() != run_id


def test_error_carries_given_category(stream: io.StringIO) -> None:
    logging.getLogger("x").error(
        "config.invalid", extra={"error_category": ErrorCategory.CONFIG_ERROR}
    )
    assert _records(stream)[0]["error_category"] == "CONFIG_ERROR"


@pytest.mark.parametrize("category", [None, "MADE_UP"])
def test_error_without_valid_category_is_internal(
    category: str | None, stream: io.StringIO
) -> None:
    extra = {} if category is None else {"error_category": category}
    logging.getLogger("x").error("boom", extra=extra)
    assert _records(stream)[0]["error_category"] == "INTERNAL_ERROR"


def test_exception_is_serialised(stream: io.StringIO) -> None:
    try:
        raise ValueError("bad input")
    except ValueError:
        logging.getLogger("x").exception("failed")
    record = _records(stream)[0]
    assert "ValueError: bad input" in record["exc_info"]
    assert record["error_category"] == "INTERNAL_ERROR"


def test_secrets_never_logged(stream: io.StringIO) -> None:
    secret = SecretStr("123456:super-secret-token")
    logging.getLogger("x").info("settings.loaded", extra={"token": secret})
    logging.getLogger("x").info("value %s", secret)
    assert "super-secret-token" not in stream.getvalue()


def test_error_category_enum_is_documented() -> None:
    from pathlib import Path

    architecture = (Path(__file__).resolve().parents[2] / "docs" / "ARCHITECTURE.md").read_text(
        encoding="utf-8"
    )
    for category in ErrorCategory:
        assert f"`{category.value}`" in architecture, category
