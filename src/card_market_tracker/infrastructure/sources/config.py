"""`config/sources.toml`: per-source budgets and schedules (ADR-0005 budgets, ADR-0006), and
the schedule of the backup job (ADR-0010).

One file is the single source of truth for the CLI and the scheduler; the source
documents only describe it. Resolved against the working directory (the repo root
in development, `/app` in the image); `CMT_SOURCES_FILE` overrides the path. A
missing or invalid file is `SourcesConfigError`, which commands report as
`CONFIG_ERROR` (exit 2) before any request.
"""

from __future__ import annotations

import os
import re
import tomllib
from pathlib import Path
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

SOURCES_FILE = Path("config", "sources.toml")
_SOURCE_ID = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")  # matches docs/sources/<id>.md
_HH_MM = r"^([01][0-9]|2[0-3]):[0-5][0-9]$"


class SourcesConfigError(Exception):
    """The sources file is missing or invalid."""


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


class Budget(_Strict):
    max_requests: Annotated[int, Field(gt=0)]
    max_duration_seconds: Annotated[int, Field(gt=0)]


class Budgets(_Strict):
    scheduled: Budget
    manual: Budget


MAX_JITTER_SECONDS = 900  # ADR-0006: at most 15 minutes and a quarter of the interval
DAY_SECONDS = 86_400


class Schedule(_Strict):
    """A source's schedule (ADR-0006), used by `cmt run`. `enabled = false` only stops the
    scheduler from starting the source; health and manual runs are unchanged."""

    kind: Literal["daily", "interval"]
    at: Annotated[str, Field(pattern=_HH_MM)] | None = None
    every_seconds: Annotated[int, Field(ge=900)] | None = None
    jitter_seconds: Annotated[int, Field(ge=0)]
    enabled: bool

    @model_validator(mode="after")
    def _kind_fields(self) -> Self:
        if self.kind == "daily" and (self.at is None or self.every_seconds is not None):
            raise ValueError("a daily schedule has `at` and no `every_seconds`")
        if self.kind == "interval" and (self.every_seconds is None or self.at is not None):
            raise ValueError("an interval schedule has `every_seconds` and no `at`")
        period = DAY_SECONDS if self.every_seconds is None else self.every_seconds
        if self.jitter_seconds > min(MAX_JITTER_SECONDS, period // 4):
            raise ValueError("jitter_seconds is above 15 minutes or a quarter of the interval")
        return self


class SourceConfig(_Strict):
    budgets: Budgets
    schedule: Schedule | None = None
    # Set codes a market source fetches when no `--set` is given (P02 INC-02-06).
    watchlist: list[Annotated[str, Field(min_length=1)]] = Field(default_factory=list)


class SchedulerConfig(_Strict):
    max_concurrent_runs: Annotated[int, Field(ge=1, le=4)] = 2
    shutdown_grace_seconds: Annotated[int, Field(gt=0)] = 35


class MaintenanceTask(_Strict):
    schedule: Schedule


class MaintenanceConfig(_Strict):
    """Scheduled jobs that are not sources (ADR-0010 section 5). Only `cmt run` reads them."""

    backup: MaintenanceTask | None = None


class SourcesConfig(_Strict):
    scheduler: SchedulerConfig = SchedulerConfig()
    maintenance: MaintenanceConfig = MaintenanceConfig()
    sources: Annotated[dict[str, SourceConfig], Field(min_length=1)]

    @model_validator(mode="after")
    def _source_ids(self) -> Self:
        bad = sorted(source_id for source_id in self.sources if not _SOURCE_ID.match(source_id))
        if bad:
            raise ValueError(f"invalid source ids: {bad}")
        return self


def sources_file_path() -> Path:
    override = os.environ.get("CMT_SOURCES_FILE")
    return Path(override) if override else SOURCES_FILE


def load_sources_config(path: Path | None = None) -> SourcesConfig:
    path = sources_file_path() if path is None else path
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as error:
        raise SourcesConfigError(f"sources file missing: {path}") from error
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as error:
        raise SourcesConfigError(f"sources file unreadable: {path}: {error}") from error
    try:
        return SourcesConfig.model_validate(raw)
    except ValidationError as error:
        fields = sorted(
            {".".join(map(str, e["loc"])) or "sources" for e in error.errors(include_input=False)}
        )
        raise SourcesConfigError(f"sources file invalid: {path}: {fields}") from error
