"""Regression suite for the bugs the first full TCGdex import found (2026-12-11).

P01 contract, Required tests → Regression: every bug caused by source input leaves a
fixture and a test here. All three were fixed in PR #33. The fixtures in
`tests/fixtures/regression/tcgdex/` are cut down from live payloads fetched on
2026-12-12: one card per set, image, pricing and description fields removed.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import Engine, text

from card_market_tracker.infrastructure.db import engine as db_engine
from card_market_tracker.infrastructure.db import migrate
from card_market_tracker.infrastructure.db.unit_of_work import SqlUnitOfWork
from card_market_tracker.infrastructure.http import SourceClient
from card_market_tracker.infrastructure.sources.authorities import CATALOG_AUTHORITIES
from card_market_tracker.infrastructure.sources.tcgdex.contract import (
    id_path_segment,
    parse_card,
)
from card_market_tracker.infrastructure.sources.tcgdex.importer import (
    ImportCounts,
    TcgdexImporter,
    tcgdex_policy,
)
from card_market_tracker.normalization.catalog_service import CatalogService

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "regression" / "tcgdex"


def fixture(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


class Routes:
    """A mock TCGdex: path → fixture file; anything else is a 404."""

    def __init__(self, routes: dict[str, str]) -> None:
        self.routes = routes
        self.requests: list[str] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request.url.raw_path.decode())
        name = self.routes.get(request.url.path)
        if name is None:
            return httpx.Response(404, content=b'{"error": "not found"}')
        return httpx.Response(200, content=fixture(name))


@pytest.fixture
def engine(tmp_path: Path) -> Iterator[Engine]:
    engine = db_engine.create_db_engine(tmp_path / "cmt.sqlite3")
    migrate.upgrade(engine)
    yield engine
    engine.dispose()


def run(engine: Engine, routes: Routes, set_id: str) -> ImportCounts:
    client = SourceClient(
        tcgdex_policy("card-market-tracker/test"),
        transport=httpx.MockTransport(routes.handler),
        resolver=lambda _host: ["104.18.0.10"],
        sleep=lambda _s: None,
    )
    with client:
        importer = TcgdexImporter(
            client, SqlUnitOfWork(engine), CatalogService(CATALOG_AUTHORITIES)
        )
        return importer.run(set_id)


def rows(engine: Engine, sql: str) -> list[Any]:
    with engine.connect() as conn:
        return list(conn.execute(text(sql)).all())


@pytest.mark.parametrize(("raw", "segment"), [("exu-!", "exu-%21"), ("exu-%3F", "exu-%253F")])
def test_unown_ids_are_accepted_and_encoded(raw: str, segment: str) -> None:
    """Bug: set `exu` failed with INVALID_PAYLOAD on the Unown `?` and `!` cards.

    TCGdex sends the `?` card's ID as a literal `exu-%3F` and serves it at
    `/cards/exu-%253F`; the ID rule rejected `%` and `!`. Fixed in PR #33.
    """
    payload = json.loads(fixture("card-exu-unown-question-en.json"))
    payload["id"] = raw
    assert parse_card(json.dumps(payload)).id == raw
    assert id_path_segment(raw) == segment


def test_tcg_pocket_sets_are_excluded(engine: Engine) -> None:
    """Bug: 11 TCG Pocket sets (serie `tcgp`, a digital game) were imported as cards.

    The Owner decided on 2026-12-11 to exclude them. Fixed in PR #33.
    """
    routes = Routes({"/v2/en/sets/A1": "set-a1-tcg-pocket-en.json"})
    result = run(engine, routes, "A1")
    assert (result.excluded_sets, result.sets, result.fetched) == (1, 0, 0)
    for table in ("product", "external_id_mapping", "candidate_product"):
        assert rows(engine, f"SELECT count(*) FROM {table}") == [(0,)]
    assert rows(engine, "SELECT count(*) FROM card_set WHERE code != 'misc'") == [(0,)]
    assert routes.requests == ["/v2/en/sets/A1"]  # no card, no other language


def test_language_with_no_cards_is_skipped(engine: Engine) -> None:
    """Bug: 32 old sets failed with EMPTY_RESULT because TCGdex lists them in `es`
    with no cards (e.g. `basep`: 53 cards in `en`, 0 in `es`).

    The empty language is now skipped and the set imports from the other one.
    Fixed in PR #33.
    """
    routes = Routes(
        {
            "/v2/en/sets/basep": "set-basep-en.json",
            "/v2/es/sets/basep": "set-basep-es-empty.json",
            "/v2/en/cards/basep-1": "card-basep-1-en.json",
        }
    )
    result = run(engine, routes, "basep")
    assert (result.sets, result.created) == (1, 1)
    assert rows(engine, "SELECT language, name FROM product") == [("en", "Pikachu")]
