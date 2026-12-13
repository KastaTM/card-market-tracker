"""INC-02-03a: `cmt sources status` and `cmt sources enable|disable <id>` (ADR-0005)."""

from __future__ import annotations

import json
import logging
import subprocess
import sys
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from card_market_tracker import cli
from card_market_tracker.infrastructure.db import migrate
from card_market_tracker.infrastructure.db.engine import create_db_engine, database_path
from card_market_tracker.infrastructure.db.source_health import SqlSourceHealthStore
from card_market_tracker.infrastructure.logging import ErrorCategory
from card_market_tracker.infrastructure.sources.health import HealthState, SourceHealth

NOW = datetime(2026, 12, 12, 4, 0, tzinfo=UTC)
CONFIG = """
[sources.tcgdex.budgets.scheduled]
max_requests = 2000
max_duration_seconds = 2700
[sources.tcgdex.budgets.manual]
max_requests = 50000
max_duration_seconds = 50400

[sources.market-x.budgets.scheduled]
max_requests = 100
max_duration_seconds = 600
[sources.market-x.budgets.manual]
max_requests = 100
max_duration_seconds = 600
[sources.market-x.schedule]
kind = "interval"
every_seconds = 3600
jitter_seconds = 60
enabled = false
"""


@pytest.fixture
def data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    data = tmp_path / "data"
    data.mkdir()
    monkeypatch.setenv("CMT_DATA_DIR", str(data))
    config = tmp_path / "sources.toml"
    config.write_text(CONFIG, encoding="utf-8")
    monkeypatch.setenv("CMT_SOURCES_FILE", str(config))
    engine = create_db_engine(database_path(data))
    migrate.upgrade(engine)
    engine.dispose()
    return data


def _health(data: Path, source_id: str) -> SourceHealth:
    engine = create_db_engine(database_path(data))
    try:
        return SqlSourceHealthStore(engine).get(source_id)
    finally:
        engine.dispose()


def _status(capsys: pytest.CaptureFixture[str]) -> dict[str, dict[str, Any]]:
    assert cli.main(["sources", "status"]) == cli.EXIT_OK
    payload = json.loads(capsys.readouterr().out)
    return {row["source_id"]: row for row in payload["sources"]}


def test_cli_sources_status(data_dir: Path, capsys: pytest.CaptureFixture[str]) -> None:
    engine = create_db_engine(database_path(data_dir))
    SqlSourceHealthStore(engine).save(
        SourceHealth(
            "tcgdex",
            state=HealthState.DEGRADED,
            consecutive_failures=1,
            last_failure_at=NOW,
            last_failure_category=ErrorCategory.NETWORK_ERROR,
            state_changed_at=NOW,
            updated_at=NOW,
        )
    )
    engine.dispose()

    rows = _status(capsys)

    assert sorted(rows) == ["market-x", "tcgdex"]
    tcgdex = rows["tcgdex"]
    assert tcgdex["state"] == "DEGRADED"
    assert tcgdex["consecutive_failures"] == 1
    assert tcgdex["last_failure_category"] == "NETWORK_ERROR"
    assert tcgdex["last_failure_at"] == "2026-12-12T04:00:00+00:00"
    assert tcgdex["schedule_enabled"] is None  # no schedule block yet
    market = rows["market-x"]  # no row yet: HEALTHY; schedule flag is a separate field
    assert (market["state"], market["consecutive_failures"]) == ("HEALTHY", 0)
    assert market["schedule_enabled"] is False
    assert market["last_started_at"] is None


def test_cli_disable_then_enable(
    data_dir: Path, capsys: pytest.CaptureFixture[str], caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)
    assert cli.main(["sources", "disable", "tcgdex"]) == cli.EXIT_OK
    health = _health(data_dir, "tcgdex")
    assert (health.state, health.disabled_reason) == (HealthState.DISABLED, "OWNER")
    assert json.loads(capsys.readouterr().out)["state"] == "DISABLED"
    assert _status(capsys)["tcgdex"]["disabled_reason"] == "OWNER"

    engine = create_db_engine(database_path(data_dir))
    store = SqlSourceHealthStore(engine)
    store.save(replace(store.get("tcgdex"), next_allowed_at=NOW))
    engine.dispose()

    assert cli.main(["sources", "enable", "tcgdex"]) == cli.EXIT_OK
    health = _health(data_dir, "tcgdex")
    assert (health.state, health.consecutive_failures) == (HealthState.HEALTHY, 0)
    assert health.disabled_reason is None and health.next_allowed_at is None
    events = [r.getMessage() for r in caplog.records if r.getMessage().startswith("system.")]
    assert events == ["system.SOURCE_DISABLED", "system.SOURCE_ENABLED"]


def test_cli_disable_twice_is_idempotent(
    data_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["sources", "disable", "tcgdex"]) == cli.EXIT_OK
    first = _health(data_dir, "tcgdex")
    assert cli.main(["sources", "disable", "tcgdex"]) == cli.EXIT_OK
    assert _health(data_dir, "tcgdex") == first


def test_cli_unknown_source_is_usage_error(data_dir: Path) -> None:
    assert cli.main(["sources", "disable", "nope"]) == cli.EXIT_CONFIG
    assert _health(data_dir, "nope") == SourceHealth("nope")


def test_cli_sources_missing_config_is_config_error(
    data_dir: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CMT_SOURCES_FILE", str(tmp_path / "absent.toml"))
    assert cli.main(["sources", "status"]) == cli.EXIT_CONFIG
    assert cli.main(["sources", "enable", "tcgdex"]) == cli.EXIT_CONFIG


def test_cli_sources_needs_migrated_database(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data = tmp_path / "empty"
    data.mkdir()
    monkeypatch.setenv("CMT_DATA_DIR", str(data))
    config = tmp_path / "sources.toml"
    config.write_text(CONFIG, encoding="utf-8")
    monkeypatch.setenv("CMT_SOURCES_FILE", str(config))
    assert cli.main(["sources", "status"]) == cli.EXIT_UNHEALTHY
    assert not database_path(data).exists()


def test_cli_sources_without_subcommand_is_usage_error() -> None:
    assert cli.main(["sources"]) == cli.EXIT_CONFIG


def test_cli_sources_status_subprocess(data_dir: Path, tmp_path: Path) -> None:
    result = subprocess.run(
        [sys.executable, "-m", "card_market_tracker.cli", "sources", "status"],
        capture_output=True,
        text=True,
        check=False,
        cwd=tmp_path,
    )
    assert result.returncode == 0, result.stderr
    assert {row["source_id"] for row in json.loads(result.stdout)["sources"]} == {
        "market-x",
        "tcgdex",
    }
