"""Regression suite for the bug the first live TCGdex market fetch found (2026-12-14).

P02 contract, Required tests → Regression: every bug caused by source input leaves a
fixture and a test here (P02 RW-01). The fixture in
`tests/fixtures/regression/tcgdex-market/` is cut down from the live payload of
`sv06.5-095`: image, description and game fields removed.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import Engine

from card_market_tracker.infrastructure.db import engine as db_engine
from card_market_tracker.infrastructure.db import migrate
from card_market_tracker.infrastructure.db.source_health import SqlSourceHealthStore
from card_market_tracker.infrastructure.db.unit_of_work import SqlUnitOfWork
from card_market_tracker.infrastructure.http import SourceClient
from card_market_tracker.infrastructure.sources.authorities import CATALOG_AUTHORITIES
from card_market_tracker.infrastructure.sources.config import Budget
from card_market_tracker.infrastructure.sources.framework import Runner
from card_market_tracker.infrastructure.sources.outcomes import RunOutcome
from card_market_tracker.infrastructure.sources.tcgdex.importer import tcgdex_policy
from card_market_tracker.infrastructure.sources.tcgdex.market import (
    MARKET_SOURCE,
    TcgdexMarketAdapter,
)
from card_market_tracker.infrastructure.sources.tcgdex.pricing import parse_card_prices
from card_market_tracker.normalization.catalog_service import CatalogService

FIXTURE = (
    Path(__file__).resolve().parents[1]
    / "fixtures"
    / "regression"
    / "tcgdex-market"
    / "card-sv06.5-095-null-cardmarket-en.json"
)
PRICED = {
    "updated": "2026-12-14T12:29:57.818Z",
    "unit": "EUR",
    "idProduct": 1,
    "avg": 0.17,
    "low": 0.02,
    "trend": 0.16,
    "avg1": 0.18,
    "avg7": 0.13,
    "avg30": 0.15,
}


@pytest.fixture
def engine(tmp_path: Path) -> Iterator[Engine]:
    engine = db_engine.create_db_engine(tmp_path / "cmt.sqlite3")
    migrate.upgrade(engine)
    yield engine
    engine.dispose()


def test_null_cardmarket_block_means_not_listed(engine: Engine) -> None:
    """Bug: the first live fetch of `sv06.5` ended FAILED / INVALID_PAYLOAD because five
    cards (`sv06.5-095` to `-099`) came with `"cardmarket": null`.

    TCGdex sends that for a card not listed on Cardmarket, but the contract took an
    explicit null for a schema change. It now means "no prices", like an absent block:
    the card is counted as unpriced and the run succeeds. Fixed in PR #55.
    """
    unlisted: dict[str, Any] = json.loads(FIXTURE.read_text(encoding="utf-8"))
    assert unlisted["pricing"]["cardmarket"] is None  # the payload that broke the run
    assert parse_card_prices(FIXTURE.read_bytes()) == ()

    priced = {**unlisted, "id": "sv06.5-001", "localId": "001", "name": "Listed card"}
    priced["pricing"] = {"cardmarket": PRICED}
    cards = [priced, unlisted]
    count = {"total": len(cards), "official": len(cards)}
    detail = {
        **unlisted["set"],
        "cardCount": count,
        "cards": [{key: card[key] for key in ("id", "localId", "name")} for card in cards],
    }
    routes = {"/v2/en/sets/sv06.5": detail} | {f"/v2/en/cards/{c['id']}": c for c in cards}

    def handler(request: httpx.Request) -> httpx.Response:
        payload = routes.get(request.url.path)
        return httpx.Response(404) if payload is None else httpx.Response(200, json=payload)

    adapter = TcgdexMarketAdapter(CatalogService(CATALOG_AUTHORITIES), set_ids=("sv06.5",))
    report = Runner(SqlSourceHealthStore(engine)).run(
        adapter,
        client_factory=lambda: SourceClient(
            tcgdex_policy("card-market-tracker/test", MARKET_SOURCE),
            transport=httpx.MockTransport(handler),
            resolver=lambda _host: ["104.18.0.10"],
            sleep=lambda _s: None,
        ),
        budget=Budget(max_requests=10, max_duration_seconds=60),
        uow=SqlUnitOfWork(engine),
    )
    assert (report.outcome, report.result.units_failed) == (RunOutcome.SUCCEEDED, 0)
    assert (adapter.counts.priced_cards, adapter.counts.unpriced_cards) == (1, 1)
