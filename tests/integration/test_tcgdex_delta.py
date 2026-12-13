"""INC-02-07: the TCGdex skip rule (ADR-0005, closes TD-015) and the delta resync (OD-10).

A stored set records its fingerprint (`cardCount.total` per language from the set
lists); the scheduled delta skips a set whose fingerprint is unchanged.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import inspect

from card_market_tracker import cli
from card_market_tracker.infrastructure.db import migrate
from card_market_tracker.infrastructure.db.engine import create_db_engine, database_path
from card_market_tracker.infrastructure.db.source_health import SqlSourceHealthStore
from card_market_tracker.infrastructure.db.unit_of_work import SqlUnitOfWork
from card_market_tracker.infrastructure.sources.authorities import CATALOG_AUTHORITIES
from card_market_tracker.infrastructure.sources.config import Budget
from card_market_tracker.infrastructure.sources.framework import Runner, RunReport
from card_market_tracker.infrastructure.sources.outcomes import RunOutcome
from card_market_tracker.infrastructure.sources.tcgdex.adapter import TcgdexAdapter
from card_market_tracker.normalization.catalog_service import CatalogService
from tests.integration.conftest import FakeTcgdex
from tests.integration.test_catalog_import_framework import query

LISTS = ("/v2/en/sets", "/v2/es/sets")
BUDGET = Budget(max_requests=2000, max_duration_seconds=2700)


def list_sets(fake: FakeTcgdex, extra: list[dict[str, Any]] | None = None) -> None:
    for lang in ("en", "es"):
        detail = fake.payload(f"/v2/{lang}/sets/me06")
        listed = [{"id": "me06", "name": detail["name"], "cardCount": detail["cardCount"]}]
        fake.put(f"/v2/{lang}/sets", listed + (extra or []))


def run(data: Path, *, delta: bool, budget: Budget = BUDGET) -> tuple[RunReport, TcgdexAdapter]:
    engine = create_db_engine(database_path(data))
    adapter = TcgdexAdapter(CatalogService(CATALOG_AUTHORITIES), delta=delta)
    try:
        report = Runner(SqlSourceHealthStore(engine)).run(
            adapter,
            client_factory=lambda: cli.source_client("tcgdex"),
            budget=budget,
            uow=SqlUnitOfWork(engine),
        )
    finally:
        engine.dispose()
    return report, adapter


def test_full_import_records_a_fingerprint_per_set(data_dir: Path, fake: FakeTcgdex) -> None:
    list_sets(fake)
    report, _ = run(data_dir, delta=False)
    assert report.outcome is RunOutcome.SUCCEEDED
    ((unit, fingerprint),) = query(
        data_dir, "SELECT unit_key, fingerprint FROM source_unit_state WHERE source_id = 'tcgdex'"
    )
    assert unit == "me06"
    assert json.loads(fingerprint) == {"en": 3, "es": 3}


def test_delta_skips_an_unchanged_set_with_no_request(data_dir: Path, fake: FakeTcgdex) -> None:
    list_sets(fake)
    run(data_dir, delta=False)
    fake.requests.clear()
    report, adapter = run(data_dir, delta=True)
    assert fake.requests == list(LISTS)  # only the set lists
    assert report.outcome is RunOutcome.SUCCEEDED  # a quiet delta is not EMPTY_RESULT
    assert (report.result.units_skipped, report.result.units_done) == (1, 0)
    assert report.result.items_seen == 1
    assert adapter.counts.skipped_sets == 1


def test_delta_refetches_a_set_whose_card_count_changed(data_dir: Path, fake: FakeTcgdex) -> None:
    list_sets(fake)
    run(data_dir, delta=False)
    listed = fake.payload("/v2/es/sets")
    listed[0]["cardCount"]["total"] += 1
    fake.put("/v2/es/sets", listed)
    fake.requests.clear()
    report, adapter = run(data_dir, delta=True)
    assert "/v2/en/sets/me06" in fake.requests
    assert (report.outcome, adapter.counts.sets, adapter.counts.skipped_sets) == (
        RunOutcome.SUCCEEDED,
        1,
        0,
    )
    (fingerprint,) = query(data_dir, "SELECT fingerprint FROM source_unit_state")[0]
    assert json.loads(fingerprint)["es"] == 4


def test_full_import_never_skips(data_dir: Path, fake: FakeTcgdex) -> None:
    list_sets(fake)
    run(data_dir, delta=False)
    fake.requests.clear()
    report, adapter = run(data_dir, delta=False)
    assert "/v2/en/sets/me06" in fake.requests
    assert adapter.counts.skipped_sets == 0 and report.outcome is RunOutcome.SUCCEEDED


def test_delta_continues_after_budget_exceeded(data_dir: Path, fake: FakeTcgdex) -> None:
    """TD-015: a rerun after `BUDGET_EXCEEDED` skips the sets already stored."""
    second = fake.payload("/v2/en/sets/me06")
    second.update(id="me07", cards=[], cardCount={"total": 0, "official": 0})
    second["serie"] = {"id": "tcgp", "name": "Pocket"}  # excluded: one request per language
    fake.put("/v2/en/sets/me07", second)
    list_sets(
        fake, extra=[{"id": "me07", "name": "Pocket", "cardCount": {"total": 0, "official": 0}}]
    )
    # 2 lists + 2 set details + 6 cards = 10 requests for me06; me07 needs one more.
    report, _ = run(data_dir, delta=True, budget=Budget(max_requests=10, max_duration_seconds=2700))
    assert report.outcome is RunOutcome.FAILED
    assert [row[0] for row in query(data_dir, "SELECT unit_key FROM source_unit_state")] == ["me06"]
    fake.requests.clear()
    report, adapter = run(data_dir, delta=True)
    assert report.outcome is RunOutcome.SUCCEEDED
    assert "/v2/en/sets/me06" not in fake.requests and "/v2/en/sets/me07" in fake.requests
    assert (adapter.counts.skipped_sets, adapter.counts.excluded_sets) == (1, 1)
    # The excluded set is recorded too, so the next delta skips it without a request.
    fake.requests.clear()
    run(data_dir, delta=True)
    assert fake.requests == list(LISTS)


def test_single_set_import_records_no_fingerprint(
    data_dir: Path, fake: FakeTcgdex, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["catalog", "import", "--source", "tcgdex", "--set", "me06"]) == cli.EXIT_OK
    assert json.loads(capsys.readouterr().out)["skipped_sets"] == 0
    assert query(data_dir, "SELECT count(*) FROM source_unit_state") == [(0,)]


def test_migration_0006_creates_and_drops_the_table(tmp_path: Path) -> None:
    engine = create_db_engine(tmp_path / "cmt.sqlite3")
    try:
        migrate.upgrade(engine, "0006")
        assert "source_unit_state" in inspect(engine).get_table_names()
        migrate.downgrade(engine, "0005")
        assert "source_unit_state" not in inspect(engine).get_table_names()
    finally:
        engine.dispose()
