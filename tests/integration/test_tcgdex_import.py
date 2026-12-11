"""AC-13: TCGdex import end to end over a mock transport and a temp SQLite DB."""

from __future__ import annotations

import json
import logging
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import Engine, event, text

from card_market_tracker.infrastructure.db import engine as db_engine
from card_market_tracker.infrastructure.db import migrate
from card_market_tracker.infrastructure.db.unit_of_work import SqlUnitOfWork
from card_market_tracker.infrastructure.http import SourceClient
from card_market_tracker.infrastructure.logging import ErrorCategory
from card_market_tracker.infrastructure.metrics import CATALOG, Counter
from card_market_tracker.infrastructure.sources.authorities import CATALOG_AUTHORITIES
from card_market_tracker.infrastructure.sources.tcgdex.importer import (
    CatalogImportError,
    TcgdexImporter,
    tcgdex_policy,
)
from card_market_tracker.normalization.catalog_service import CatalogService

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "catalog" / "tcgdex"
TABLES = ("card_set", "product", "external_id_mapping", "candidate_product")
SEEDED = {
    "card_set": 2,
    "product": 0,
    "external_id_mapping": 0,
    "candidate_product": 0,
}  # `misc` sets


def fixture_json(name: str) -> Any:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def card_payload(lang: str, summary: dict[str, Any], set_name: str) -> dict[str, Any]:
    return {
        "id": summary["id"],
        "localId": summary["localId"],
        "name": summary["name"],
        "rarity": "Common",
        "set": {"id": "me06", "name": set_name},
        "variants": {"normal": True, "reverse": lang == "en", "holo": False},
    }


class FakeTcgdex:
    """Serves set me06 (3 cards) in en and es from the contract fixtures."""

    def __init__(self) -> None:
        self.routes: dict[str, tuple[int, bytes]] = {}
        self.requests: list[str] = []
        for lang in ("en", "es"):
            detail = fixture_json(f"set-me06-{lang}.json")
            detail["cardCount"]["total"] = len(detail["cards"])
            self.put(f"/v2/{lang}/sets/me06", detail)
            for summary in detail["cards"]:
                self.put(
                    f"/v2/{lang}/cards/{summary['id']}",
                    card_payload(lang, summary, detail["name"]),
                )
        self.put("/v2/en/sets", fixture_json("set-list-en.json"))
        self.put("/v2/es/sets", fixture_json("set-list-en.json"))

    def put(self, path: str, payload: Any, status: int = 200) -> None:
        self.routes[path] = (status, json.dumps(payload).encode())

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request.url.raw_path.decode())
        status, body = self.routes.get(request.url.path, (404, b'{"error": "not found"}'))
        return httpx.Response(status, content=body)


@pytest.fixture
def engine(tmp_path: Path) -> Iterator[Engine]:
    engine = db_engine.create_db_engine(tmp_path / "cmt.sqlite3")
    migrate.upgrade(engine)
    yield engine
    engine.dispose()


@pytest.fixture
def fake() -> FakeTcgdex:
    return FakeTcgdex()


def run(engine: Engine, fake: FakeTcgdex, set_id: str | None = "me06") -> Any:
    client = SourceClient(
        tcgdex_policy("card-market-tracker/test"),
        transport=httpx.MockTransport(fake.handler),
        resolver=lambda _host: ["104.18.0.10"],
        sleep=lambda _s: None,
    )
    with client:
        importer = TcgdexImporter(
            client, SqlUnitOfWork(engine), CatalogService(CATALOG_AUTHORITIES)
        )
        return importer.run(set_id)


def counts(engine: Engine) -> dict[str, int]:
    with engine.connect() as conn:
        return {t: conn.execute(text(f"SELECT count(*) FROM {t}")).scalar_one() for t in TABLES}


def counter(name: str) -> float:
    metric = CATALOG[name]
    assert isinstance(metric, Counter)
    return metric.value(source="tcgdex")


def test_import_creates_sets_and_singles(engine: Engine, fake: FakeTcgdex) -> None:
    result = run(engine, fake)
    # en: 3 cards x (normal, reverse); es: 3 cards x normal. One set for both languages.
    assert (result.sets, result.fetched, result.created, result.candidates) == (1, 9, 9, 0)
    with engine.connect() as conn:
        names = conn.execute(text("SELECT name FROM card_set WHERE code = 'me06'")).scalars().all()
    assert names == ["Delta Reign"]  # en imported first names the set
    assert counts(engine)["product"] == 9


def test_import_is_idempotent(engine: Engine, fake: FakeTcgdex) -> None:
    run(engine, fake)
    before = counts(engine)
    second = run(engine, fake)
    assert counts(engine) == before
    assert (second.linked, second.created, second.candidates) == (9, 0, 0)


def test_unmatched_record_becomes_candidate(engine: Engine, fake: FakeTcgdex) -> None:
    detail = fixture_json("set-me06-es.json")
    first = detail["cards"][0]
    payload = card_payload("es", first, detail["name"])
    del payload["localId"]  # incomplete ES card
    fake.put(f"/v2/es/cards/{first['id']}", payload)
    result = run(engine, fake)
    assert result.candidates == 1
    with engine.connect() as conn:
        row = conn.execute(text("SELECT external_id, reason, status FROM candidate_product")).one()
    assert tuple(row) == ("card:me06-001:es:normal", "INCOMPLETE_KEY", "OPEN")


def test_empty_result_fails(engine: Engine, fake: FakeTcgdex) -> None:
    fake.put("/v2/en/sets", [])
    with pytest.raises(CatalogImportError) as error:
        run(engine, fake, set_id=None)
    assert error.value.category is ErrorCategory.EMPTY_RESULT
    assert counts(engine) == SEEDED


def test_set_missing_in_every_language_is_empty_result(engine: Engine, fake: FakeTcgdex) -> None:
    with pytest.raises(CatalogImportError) as error:
        run(engine, fake, set_id="nope")
    assert error.value.category is ErrorCategory.EMPTY_RESULT


def test_invalid_payload_rolls_back(engine: Engine, fake: FakeTcgdex) -> None:
    detail = fixture_json("set-me06-es.json")
    last = detail["cards"][-1]
    payload = card_payload("es", last, detail["name"])
    payload["variants"]["holo"] = "yes"
    fake.put(f"/v2/es/cards/{last['id']}", payload)
    with pytest.raises(CatalogImportError) as error:
        run(engine, fake)
    assert error.value.category is ErrorCategory.INVALID_PAYLOAD
    assert error.value.set_id == "me06"
    assert counts(engine) == SEEDED


def test_card_from_another_set_rolls_back(engine: Engine, fake: FakeTcgdex) -> None:
    detail = fixture_json("set-me06-en.json")
    first = detail["cards"][0]
    payload = card_payload("en", first, detail["name"])
    payload["set"] = {"id": "sv03.5", "name": "151"}
    fake.put(f"/v2/en/cards/{first['id']}", payload)
    with pytest.raises(CatalogImportError) as error:
        run(engine, fake)
    assert error.value.category is ErrorCategory.INVALID_PAYLOAD
    assert counts(engine) == SEEDED


def test_network_failure_writes_nothing(engine: Engine, fake: FakeTcgdex) -> None:
    fake.put("/v2/es/sets/me06", {"error": "down"}, status=503)
    with pytest.raises(CatalogImportError) as error:
        run(engine, fake)
    assert error.value.category is ErrorCategory.SOURCE_UNAVAILABLE
    assert counts(engine) == SEEDED


def test_import_updates_metrics(engine: Engine, fake: FakeTcgdex) -> None:
    processed, detected = (
        counter("products_processed_total"),
        counter("new_products_detected_total"),
    )
    requests = counter("provider_requests_total")
    run(engine, fake)
    assert counter("products_processed_total") == processed + 9
    assert counter("new_products_detected_total") == detected + 9
    assert counter("provider_requests_total") == requests + 8  # 2 set details + 6 cards
    run(engine, fake)
    assert counter("new_products_detected_total") == detected + 9  # nothing new


def test_set_missing_in_one_language_is_skipped(engine: Engine, fake: FakeTcgdex) -> None:
    del fake.routes["/v2/es/sets/me06"]
    result = run(engine, fake)
    assert (result.sets, result.fetched) == (1, 6)


def test_missing_card_is_skipped_and_counted(
    engine: Engine, fake: FakeTcgdex, caplog: pytest.LogCaptureFixture
) -> None:
    del fake.routes["/v2/es/cards/me06-002"]
    with caplog.at_level(logging.WARNING):
        result = run(engine, fake)
    assert result.skipped_cards == 1
    assert "catalog.import.card.not_found" in caplog.messages


def test_card_count_mismatch_warns_but_imports(
    engine: Engine, fake: FakeTcgdex, caplog: pytest.LogCaptureFixture
) -> None:
    detail = fixture_json("set-me06-en.json")  # cardCount.total 141, 3 cards listed
    fake.put("/v2/en/sets/me06", detail)
    with caplog.at_level(logging.WARNING):
        result = run(engine, fake)
    assert result.created == 9
    warning = next(
        r for r in caplog.records if r.getMessage() == "catalog.import.set.card_count_mismatch"
    )
    assert (vars(warning)["listed"], vars(warning)["card_count_total"]) == (3, 141)


def test_full_run_walks_the_set_list(engine: Engine, fake: FakeTcgdex) -> None:
    with pytest.raises(CatalogImportError):  # base1 and sv03.5 are not served
        run(engine, fake, set_id=None)
    assert fake.requests[:2] == ["/v2/en/sets", "/v2/es/sets"]


def test_ids_are_escaped_in_the_path(engine: Engine, fake: FakeTcgdex) -> None:
    with pytest.raises(CatalogImportError):
        run(engine, fake, set_id="../../admin")
    assert all("/admin" not in path for path in fake.requests)
    assert "/v2/en/sets/..%2F..%2Fadmin" in fake.requests


def test_rerun_with_open_candidate_is_idempotent(engine: Engine, fake: FakeTcgdex) -> None:
    detail = fixture_json("set-me06-es.json")
    first = detail["cards"][0]
    payload = card_payload("es", first, detail["name"])
    del payload["localId"]
    fake.put(f"/v2/es/cards/{first['id']}", payload)
    run(engine, fake)
    before = counts(engine)
    second = run(engine, fake)
    assert counts(engine) == before
    assert (second.candidates, second.created) == (1, 0)


def test_failed_run_still_logs_counts(
    engine: Engine, fake: FakeTcgdex, caplog: pytest.LogCaptureFixture
) -> None:
    fake.put("/v2/es/sets/me06", {"error": "down"}, status=503)
    with caplog.at_level(logging.INFO), pytest.raises(CatalogImportError):
        run(engine, fake)
    stopped = next(r for r in caplog.records if r.getMessage() == "catalog.import.stopped")
    assert vars(stopped)["status"] == "failed"
    assert vars(stopped)["counts"]["sets"] == 0


def test_import_transaction_takes_the_write_lock_first(engine: Engine, fake: FakeTcgdex) -> None:
    statements: list[str] = []

    @event.listens_for(engine, "before_cursor_execute")
    def capture(_conn: Any, _cursor: Any, statement: str, *_args: Any) -> None:
        statements.append(statement)

    run(engine, fake)
    assert "BEGIN IMMEDIATE" in statements


def test_language_with_no_cards_is_skipped(engine: Engine, fake: FakeTcgdex) -> None:
    detail = fixture_json("set-me06-es.json")
    detail["cards"] = []
    fake.put("/v2/es/sets/me06", detail)
    result = run(engine, fake)
    assert (result.sets, result.created) == (1, 6)  # the en cards only


def test_tcg_pocket_sets_are_excluded(engine: Engine, fake: FakeTcgdex) -> None:
    detail = fixture_json("set-me06-en.json")
    detail["serie"] = {"id": "tcgp", "name": "Pokémon TCG Pocket"}
    fake.put("/v2/en/sets/me06", detail)
    result = run(engine, fake)
    assert (result.excluded_sets, result.sets, result.fetched) == (1, 0, 0)
    assert counts(engine) == SEEDED
    assert fake.requests == ["/v2/en/sets/me06"]  # no card is fetched


def test_empty_in_every_language_is_empty_result(engine: Engine, fake: FakeTcgdex) -> None:
    for lang in ("en", "es"):
        detail = fixture_json(f"set-me06-{lang}.json")
        detail["cards"] = []
        fake.put(f"/v2/{lang}/sets/me06", detail)
    with pytest.raises(CatalogImportError) as error:
        run(engine, fake)
    assert error.value.category is ErrorCategory.EMPTY_RESULT


def test_excluded_serie_in_a_later_language_still_excludes(
    engine: Engine, fake: FakeTcgdex
) -> None:
    detail = fixture_json("set-me06-es.json")
    detail["serie"] = {"id": "tcgp", "name": "Pokémon TCG Pocket"}
    fake.put("/v2/es/sets/me06", detail)
    result = run(engine, fake)
    assert (result.excluded_sets, result.sets) == (1, 0)
    assert counts(engine) == SEEDED


def test_wrong_set_id_fails_before_exclusion(engine: Engine, fake: FakeTcgdex) -> None:
    detail = fixture_json("set-me06-en.json")
    detail["id"] = "sv03.5"
    detail["serie"] = {"id": "tcgp", "name": "Pokémon TCG Pocket"}
    fake.put("/v2/en/sets/me06", detail)
    with pytest.raises(CatalogImportError) as error:
        run(engine, fake)
    assert error.value.category is ErrorCategory.INVALID_PAYLOAD


def test_card_ids_with_percent_and_bang_are_fetched_and_mapped(
    engine: Engine, fake: FakeTcgdex
) -> None:
    detail = fixture_json("set-me06-en.json")
    detail["cards"] = [
        {"id": "me06-%3F", "localId": "%3F", "name": "Unown"},
        {"id": "me06-!", "localId": "!", "name": "Unown"},
    ]
    detail["cardCount"]["total"] = 2
    fake.put("/v2/en/sets/me06", detail)
    del fake.routes["/v2/es/sets/me06"]
    for summary in detail["cards"]:
        payload = card_payload("en", summary, detail["name"])
        # the fake routes by decoded path: `%253F` arrives as `/cards/me06-%3F`
        fake.put(f"/v2/en/cards/{summary['id']}", payload)
    result = run(engine, fake)
    assert result.created == 4  # 2 cards x (normal, reverse)
    assert "/v2/en/cards/me06-%253F" in fake.requests
    assert "/v2/en/cards/me06-%21" in fake.requests
    with engine.connect() as conn:
        ids = set(conn.execute(text("SELECT external_id FROM external_id_mapping")).scalars())
    assert {"card:me06-%3F:en:normal", "card:me06-!:en:reverse"} <= ids
