"""Settings from the environment and an optional `.env` file (context §9, AC-08).

Every variable uses the `CMT_` prefix. Secrets are `SecretStr`, so they never
appear in `repr`, `str`, JSON dumps or logs. Agents never read `.env`.
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR"]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="CMT_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        frozen=True,
    )

    data_dir: Path = Path("data")
    backup_dir: Path | None = None  # unset: `backups_path`
    log_level: LogLevel = "INFO"
    telegram_bot_token: SecretStr | None = None
    telegram_chat_id: int | None = None

    @field_validator("backup_dir", mode="before")
    @classmethod
    def _blank_is_unset(cls, value: object) -> object:
        """`CMT_BACKUP_DIR=` is not the working directory."""
        return None if isinstance(value, str) and not value.strip() else value

    @property
    def backups_path(self) -> Path:
        return self.data_dir / "backups" if self.backup_dir is None else self.backup_dir


def load_settings() -> Settings:
    """Load settings; raises `pydantic.ValidationError` on invalid values."""
    return Settings()
