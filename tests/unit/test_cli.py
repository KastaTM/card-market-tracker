"""AC-11 (in process): `cmt --version` and `cmt healthcheck`."""

from __future__ import annotations

import json
from importlib.metadata import entry_points, version
from pathlib import Path

import pytest

from card_market_tracker import cli

TOKEN = "123456:never-print-this-token"


def test_cli_version(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as excinfo:
        cli.main(["--version"])
    assert excinfo.value.code == 0
    assert capsys.readouterr().out.strip() == f"cmt {version('card-market-tracker')}"


def test_cmt_entry_point_declared() -> None:
    (script,) = entry_points(group="console_scripts", name="cmt")
    assert script.value == "card_market_tracker.cli:main"


def test_healthcheck_ok(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("CMT_DATA_DIR", str(tmp_path))
    assert cli.main(["healthcheck"]) == 0
    status = json.loads(capsys.readouterr().out)
    assert status["status"] == "ok"
    assert status["checks"]["data_dir"]["ok"] is True
    assert status["version"] == version("card-market-tracker")
    assert status["run_id"]
    assert list(tmp_path.iterdir()) == []  # the probe file is cleaned up


@pytest.mark.parametrize("kind", ["missing", "file"])
def test_healthcheck_unhealthy_data_dir(
    kind: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    target = tmp_path / "data"
    if kind == "file":
        target.write_text("not a directory", encoding="utf-8")
    monkeypatch.setenv("CMT_DATA_DIR", str(target))
    assert cli.main(["healthcheck"]) == 1
    status = json.loads(capsys.readouterr().out)
    assert status["status"] == "unhealthy"
    assert status["checks"]["data_dir"]["ok"] is False


def test_invalid_config_exit_code(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("CMT_TELEGRAM_CHAT_ID", "not-a-number")
    assert cli.main(["healthcheck"]) == 2
    captured = capsys.readouterr()
    (record,) = [json.loads(line) for line in captured.err.splitlines()]
    assert record["error_category"] == "CONFIG_ERROR"
    assert "telegram_chat_id" in record["fields"]
    assert "not-a-number" not in captured.err


def test_secret_never_in_cli_output(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("CMT_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("CMT_LOG_LEVEL", "DEBUG")
    monkeypatch.setenv("CMT_TELEGRAM_BOT_TOKEN", TOKEN)
    assert cli.main(["healthcheck"]) == 0
    captured = capsys.readouterr()
    assert TOKEN not in captured.out + captured.err


def test_no_command_prints_help(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main([]) == 2
    assert "healthcheck" in capsys.readouterr().out


def test_healthcheck_unwritable_data_dir_in_process(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    def refuse(*args: object, **kwargs: object) -> object:
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(cli.run.tempfile, "NamedTemporaryFile", refuse)
    monkeypatch.setenv("CMT_DATA_DIR", str(tmp_path))
    assert cli.main(["healthcheck"]) == 1
    check = json.loads(capsys.readouterr().out)["checks"]["data_dir"]
    assert check == {
        "ok": False,
        "path": str(tmp_path),
        "detail": "not writable: Permission denied",
    }


def test_unreadable_dotenv_is_config_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / ".env").write_bytes(b"CMT_LOG_LEVEL=\xff\xfe\n")
    assert cli.main(["healthcheck"]) == 2
    (record,) = [json.loads(line) for line in capsys.readouterr().err.splitlines()]
    assert record["error_category"] == "CONFIG_ERROR"
    assert record["event"] == "config.unreadable"


def test_catalog_import_refuses_a_blank_set_id() -> None:
    from card_market_tracker.cli import main

    with pytest.raises(SystemExit) as exit_:
        main(["catalog", "import", "--source", "tcgdex", "--set", "  "])
    assert exit_.value.code == 2
