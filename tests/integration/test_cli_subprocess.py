"""AC-08 / AC-09 / AC-11 end to end: the CLI as a separate process."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from importlib.metadata import version
from pathlib import Path

TOKEN = "123456:subprocess-secret-token"


def _cmt(*args: str, env: dict[str, str], cwd: Path) -> subprocess.CompletedProcess[str]:
    clean = {k: v for k, v in os.environ.items() if not k.startswith("CMT_")}
    return subprocess.run(
        [sys.executable, "-m", "card_market_tracker.cli", *args],
        env={**clean, **env},
        cwd=cwd,
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )


def test_cli_version_subprocess(tmp_path: Path) -> None:
    result = _cmt("--version", env={}, cwd=tmp_path)
    assert result.returncode == 0
    assert result.stdout.strip() == f"cmt {version('card-market-tracker')}"


def test_healthcheck_ok_subprocess(tmp_path: Path) -> None:
    env = {"CMT_DATA_DIR": str(tmp_path), "CMT_LOG_LEVEL": "DEBUG", "CMT_TELEGRAM_BOT_TOKEN": TOKEN}
    result = _cmt("healthcheck", env=env, cwd=tmp_path)
    assert result.returncode == 0, result.stderr
    status = json.loads(result.stdout)
    assert status["status"] == "ok"
    logs = [json.loads(line) for line in result.stderr.splitlines()]
    assert logs, "expected at least one log line"
    assert {r["run_id"] for r in logs} == {status["run_id"]}
    assert TOKEN not in result.stdout + result.stderr


def test_healthcheck_unwritable_data_dir(tmp_path: Path) -> None:
    blocker = tmp_path / "data"
    blocker.write_text("a file where the data directory should be", encoding="utf-8")
    result = _cmt("healthcheck", env={"CMT_DATA_DIR": str(blocker)}, cwd=tmp_path)
    assert result.returncode == 1
    assert json.loads(result.stdout)["status"] == "unhealthy"


def test_invalid_config_exit_code_subprocess(tmp_path: Path) -> None:
    result = _cmt("healthcheck", env={"CMT_LOG_LEVEL": "LOUD"}, cwd=tmp_path)
    assert result.returncode == 2
    (record,) = [json.loads(line) for line in result.stderr.splitlines()]
    assert record["error_category"] == "CONFIG_ERROR"


def test_each_invocation_gets_a_new_run_id(tmp_path: Path) -> None:
    env = {"CMT_DATA_DIR": str(tmp_path)}
    first = json.loads(_cmt("healthcheck", env=env, cwd=tmp_path).stdout)["run_id"]
    second = json.loads(_cmt("healthcheck", env=env, cwd=tmp_path).stdout)["run_id"]
    assert first != second
