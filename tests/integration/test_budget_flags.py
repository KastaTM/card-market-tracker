"""P03 AC-09 (INC-03-09, closes TD-017): `--max-requests` and `--max-duration` on one CLI run."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from card_market_tracker import cli
from card_market_tracker.infrastructure.sources.config import Budget
from card_market_tracker.infrastructure.sources.framework import Runner
from tests.integration.conftest import FakeTcgdex, _config, write_config

MARKET = ["market", "fetch", "--source", "tcgdex-market", "--set", "me06"]
CATALOG = ["catalog", "import", "--source", "tcgdex", "--set", "me06"]


@pytest.fixture
def budgets(
    data_dir: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake: FakeTcgdex
) -> list[Budget]:
    """The budget of every run the CLI starts; both sources are configured with 3 and 60."""
    config = _config().replace("50000", "3").replace("50400", "60")
    write_config(tmp_path, monkeypatch, config + config.replace("tcgdex", "tcgdex-market"))
    seen: list[Budget] = []
    real = Runner.run

    def run(self: Runner, *args: Any, **kwargs: Any) -> Any:
        seen.append(kwargs["budget"])
        return real(self, *args, **kwargs)

    monkeypatch.setattr(Runner, "run", run)
    return seen


@pytest.mark.parametrize("command", [MARKET, CATALOG], ids=["market", "catalog"])
def test_cli_budget_flags(
    budgets: list[Budget], capsys: pytest.CaptureFixture[str], command: list[str]
) -> None:
    assert cli.main(command) == cli.EXIT_UNHEALTHY  # 3 requests are not enough
    assert '"error_category": "BUDGET_EXCEEDED"' in capsys.readouterr().err
    cli.main([*command, "--max-requests", "500"])
    assert "BUDGET_EXCEEDED" not in capsys.readouterr().err
    cli.main([*command, "--max-duration", "90"])
    limits = [(budget.max_requests, budget.max_duration_seconds) for budget in budgets]
    assert limits[:2] == [(3, 60), (500, 60)]
    if command is CATALOG:
        assert limits[2] == (3, 90)
    else:  # no flag bypasses the daily guard: the set was fetched, so no run starts
        assert len(limits) == 2


@pytest.mark.parametrize("flag", ["--max-requests", "--max-duration"])
@pytest.mark.parametrize("value", ["0", "-1", "1.5", "many", ""])
def test_a_budget_flag_must_be_a_positive_integer(
    budgets: list[Budget], flag: str, value: str
) -> None:
    for command in (MARKET, CATALOG):
        with pytest.raises(SystemExit) as stopped:
            cli.main([*command, flag, value])
        assert stopped.value.code == 2
    assert budgets == []


def test_the_curated_import_takes_no_budget(budgets: list[Budget]) -> None:
    with pytest.raises(SystemExit) as stopped:
        cli.main(["catalog", "import", "--source", "curated-sealed", "--max-requests", "5"])
    assert stopped.value.code == 2
