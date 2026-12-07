"""Settings from the environment and an optional `.env` file (context §9, AC-08).

Every variable uses the `CMT_` prefix. Secrets are `SecretStr`, so they never
appear in `repr`, `str`, JSON dumps or logs. Agents never read `.env`.
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import SecretStr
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
    log_level: LogLevel = "INFO"
    telegram_bot_token: SecretStr | None = None
    telegram_chat_id: int | None = None


def load_settings() -> Settings:
    """Load settings; raises `pydantic.ValidationError` on invalid values."""
    return Settings()
