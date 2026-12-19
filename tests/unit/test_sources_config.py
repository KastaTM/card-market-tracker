"""INC-02-03a: `config/sources.toml` (ADR-0005 budgets, ADR-0006 one config file)."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from card_market_tracker.infrastructure.sources.config import (
    SOURCES_FILE,
    SourcesConfigError,
    load_sources_config,
    sources_file_path,
)
from card_market_tracker.infrastructure.sources.health import SOURCE_HOSTS
from card_market_tracker.infrastructure.sources.tcgdex.importer import tcgdex_policy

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


def test_tcgdex_resync_at_the_od10_cadence() -> None:
    schedule = load_sources_config(ROOT / SOURCES_FILE).sources["tcgdex"].schedule
    assert schedule is not None
    assert (schedule.kind, schedule.at, schedule.jitter_seconds, schedule.enabled) == (
        "daily",
        "04:00",
        900,
        True,
    )


def test_backup_at_the_od13_time() -> None:
    task = load_sources_config(ROOT / SOURCES_FILE).maintenance.backup
    assert task is not None
    schedule = task.schedule
    assert (schedule.kind, schedule.at, schedule.jitter_seconds, schedule.enabled) == (
        "daily",
        "16:00",
        900,
        True,
    )


def test_market_schedule_matches_owner_decision() -> None:
    """OD-14: 6 sets, daily at 13:15 UTC ± 15 min; a full run fits in both budgets."""
    market = load_sources_config(ROOT / SOURCES_FILE).sources["tcgdex-market"]
    assert market.watchlist == ["me06", "me05", "me04", "30th", "sv08.5", "sv03.5"]
    schedule = market.schedule
    assert schedule is not None
    assert (schedule.kind, schedule.at, schedule.jitter_seconds, schedule.enabled) == (
        "daily",
        "13:15",
        900,
        True,
    )
    for budget in (market.budgets.scheduled, market.budgets.manual):
        assert budget.max_requests >= 931 + 2 * 6  # OD-14 cards, and the listings


def test_hosts_match_the_http_policies() -> None:
    """ADR-0010 section 1: sources that share a host are blocked together."""
    for source, host in SOURCE_HOSTS.items():
        assert httpx.URL(tcgdex_policy("test", source).base_url).host == host
    assert set(load_sources_config(ROOT / SOURCES_FILE).sources) == set(SOURCE_HOSTS)


@pytest.mark.parametrize(
    ("timing", "ok"),
    [
        ('kind = "daily"\nat = "04:00"\njitter_seconds = 900', True),
        ('kind = "daily"\nat = "04:00"\njitter_seconds = 901', False),  # above 15 min
        ('kind = "interval"\nevery_seconds = 1200\njitter_seconds = 300', True),
        ('kind = "interval"\nevery_seconds = 1200\njitter_seconds = 301', False),  # above 1/4
    ],
)
def test_jitter_is_bounded(tmp_path: Path, timing: str, ok: bool) -> None:
    content = VALID + f"[sources.tcgdex.schedule]\n{timing}\nenabled = true\n"
    if ok:
        assert load_sources_config(_write(tmp_path, content)).sources["tcgdex"].schedule
    else:
        with pytest.raises(SourcesConfigError, match="schedule"):
            load_sources_config(_write(tmp_path, content))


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
        VALID + '\n[maintenance.backups.schedule]\nkind = "daily"\nat = "16:00"\n'
        "jitter_seconds = 0\nenabled = true\n",  # a misspelt job is not silently no backup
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
