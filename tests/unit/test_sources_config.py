"""INC-02-03a: `config/sources.toml` (ADR-0005 budgets, ADR-0006 one config file)."""

from __future__ import annotations

from pathlib import Path

import pytest

from card_market_tracker.infrastructure.sources.config import (
    SOURCES_FILE,
    SourcesConfigError,
    load_sources_config,
    sources_file_path,
)

ROOT = Path(__file__).resolve().parents[2]

VALID = """
[sources.tcgdex.budgets.scheduled]
max_requests = 2000
max_duration_seconds = 2700

[sources.tcgdex.budgets.manual]
max_requests = 50000
max_duration_seconds = 50400
"""


def _write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "sources.toml"
    path.write_text(text, encoding="utf-8")
    return path


def test_valid_file_loads_budgets(tmp_path: Path) -> None:
    config = load_sources_config(_write(tmp_path, VALID))
    tcgdex = config.sources["tcgdex"]
    assert tcgdex.budgets.scheduled.max_requests == 2000
    assert tcgdex.budgets.scheduled.max_duration_seconds == 2700
    assert tcgdex.budgets.manual.max_requests == 50000
    assert tcgdex.schedule is None
    assert config.scheduler.max_concurrent_runs == 2
    assert config.scheduler.shutdown_grace_seconds == 35


def test_committed_config_matches_adr_budgets() -> None:
    config = load_sources_config(ROOT / SOURCES_FILE)
    budgets = config.sources["tcgdex"].budgets
    assert (budgets.scheduled.max_requests, budgets.scheduled.max_duration_seconds) == (2000, 2700)
    assert (budgets.manual.max_requests, budgets.manual.max_duration_seconds) == (50000, 50400)
    assert all(source.schedule is None for source in config.sources.values())  # INC-02-07


def test_default_path_is_relative_to_working_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert sources_file_path() == Path("config", "sources.toml")
    monkeypatch.setenv("CMT_SOURCES_FILE", str(tmp_path / "other.toml"))
    assert sources_file_path() == tmp_path / "other.toml"


def test_missing_file_is_config_error(tmp_path: Path) -> None:
    with pytest.raises(SourcesConfigError, match="missing"):
        load_sources_config(tmp_path / "absent.toml")


@pytest.mark.parametrize(
    "text",
    [
        "not = [valid toml",
        "",  # no sources at all
        VALID + "\n[sources.tcgdex.extra]\nvalue = 1\n",  # unknown key
        VALID.replace("2000", "0"),  # budget must be positive
        VALID.replace("2000", '"2000"'),  # strict types
        VALID.replace("[sources.tcgdex.budgets.manual]", "[sources.tcgdex.budgets.other]"),
        VALID.replace("sources.tcgdex.", "sources.TCG_dex."),  # invalid source id
        VALID + "\n[scheduler]\nmax_concurrent_runs = 5\n",  # ADR-0006 maximum 4
        VALID + '\n[sources.tcgdex.schedule]\nkind = "interval"\nevery_seconds = 600\n'
        "jitter_seconds = 0\nenabled = true\n",  # interval at least 900 s
        VALID + '\n[sources.tcgdex.schedule]\nkind = "daily"\nat = "25:00"\n'
        "jitter_seconds = 0\nenabled = true\n",
        VALID + '\n[sources.tcgdex.schedule]\nkind = "daily"\nevery_seconds = 900\n'
        "jitter_seconds = 0\nenabled = true\n",  # daily needs `at`, not `every_seconds`
    ],
)
def test_invalid_file_is_config_error(tmp_path: Path, text: str) -> None:
    with pytest.raises(SourcesConfigError):
        load_sources_config(_write(tmp_path, text))


def test_schedule_block_is_validated_and_kept(tmp_path: Path) -> None:
    text = VALID + (
        '\n[sources.tcgdex.schedule]\nkind = "daily"\nat = "04:00"\n'
        "jitter_seconds = 900\nenabled = false\n"
    )
    schedule = load_sources_config(_write(tmp_path, text)).sources["tcgdex"].schedule
    assert schedule is not None
    assert (schedule.kind, schedule.at, schedule.enabled) == ("daily", "04:00", False)


def test_image_ships_sources_file() -> None:
    """ADR-0006: the image ships the file; the build context allows only that file."""
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    final_stage = dockerfile.rsplit("FROM ", 1)[1]
    assert final_stage.index("WORKDIR /app") < final_stage.index("COPY config/ ./config/")
    allowed = (ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()
    assert "!config/sources.toml" in allowed
