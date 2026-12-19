"""AC-08: settings from environment / .env, secrets as SecretStr."""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import SecretStr, ValidationError

from card_market_tracker.infrastructure.config import Settings, load_settings

TOKEN = "123456:fake-telegram-token-for-tests"


def test_defaults_without_environment() -> None:
    settings = load_settings()
    assert settings.data_dir == Path("data")
    assert settings.log_level == "INFO"
    assert settings.telegram_bot_token is None


def test_reads_prefixed_environment(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("CMT_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("CMT_LOG_LEVEL", "DEBUG")
    monkeypatch.setenv("CMT_TELEGRAM_BOT_TOKEN", TOKEN)
    monkeypatch.setenv("CMT_TELEGRAM_CHAT_ID", "42")
    settings = load_settings()
    assert settings.data_dir == tmp_path
    assert settings.log_level == "DEBUG"
    assert isinstance(settings.telegram_bot_token, SecretStr)
    assert settings.telegram_bot_token.get_secret_value() == TOKEN
    assert settings.telegram_chat_id == 42


def test_backups_go_beside_the_data_unless_set(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("CMT_DATA_DIR", str(tmp_path))
    assert load_settings().backups_path == tmp_path / "backups"
    monkeypatch.setenv("CMT_BACKUP_DIR", " ")  # blank is unset, not the working directory
    assert load_settings().backups_path == tmp_path / "backups"
    monkeypatch.setenv("CMT_BACKUP_DIR", str(tmp_path / "other"))
    assert load_settings().backups_path == tmp_path / "other"


def test_reads_dotenv_in_working_directory(tmp_path: Path) -> None:
    (tmp_path / ".env").write_text("CMT_LOG_LEVEL=WARNING\n", encoding="utf-8")
    assert load_settings().log_level == "WARNING"


def test_secret_hidden_in_repr_and_dump(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CMT_TELEGRAM_BOT_TOKEN", TOKEN)
    settings = load_settings()
    assert TOKEN not in repr(settings)
    assert TOKEN not in str(settings)
    assert TOKEN not in settings.model_dump_json()


@pytest.mark.parametrize(
    ("key", "value"), [("CMT_LOG_LEVEL", "LOUD"), ("CMT_TELEGRAM_CHAT_ID", "not-a-number")]
)
def test_invalid_value_raises(key: str, value: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(key, value)
    with pytest.raises(ValidationError):
        load_settings()


def test_settings_are_immutable() -> None:
    settings = Settings()
    with pytest.raises(ValidationError):
        settings.log_level = "DEBUG"  # type: ignore[misc]
