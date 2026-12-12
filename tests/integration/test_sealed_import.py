"""AC-14: curated sealed import end to end on a temp SQLite DB."""

from __future__ import annotations

import json
import shutil
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Engine, text

from card_market_tracker.infrastructure.db import engine as db_engine
from card_market_tracker.infrastructure.db import migrate
from card_market_tracker.infrastructure.db.unit_of_work import SqlUnitOfWork
from card_market_tracker.infrastructure.logging import ErrorCategory
from card_market_tracker.infrastructure.metrics import CATALOG, Counter
from card_market_tracker.infrastructure.sources.authorities import CATALOG_AUTHORITIES
from card_market_tracker.infrastructure.sources.catalog_import import CatalogImportError
from card_market_tracker.infrastructure.sources.curated_sealed.importer import (
    SOURCE,
    CuratedSealedImporter,
)
from card_market_tracker.normalization.catalog_service import CatalogService

REPO = Path(__file__).resolve().parents[2]
CURATED = REPO / "data" / "catalog" / "sealed"


@pytest.fixture
def engine(tmp_path: Path) -> Iterator[Engine]:
    engine = db_engine.create_db_engine(tmp_path / "cmt.sqlite3")
    migrate.upgrade(engine)
    with engine.begin() as conn:
        for code, name in (("me01", "Mega Evolution"), ("me02", "Phantasmal Flames")):
            conn.execute(
                text(
                    "INSERT INTO card_set (game_id, print_line, code, name, first_seen_at,"
                    " first_seen_source) SELECT id, 'INTERNATIONAL', :code, :name,"
                    " '2026-12-12T00:00:00.000000Z', 'tcgdex' FROM game WHERE code = 'pokemon'"
                ),
                {"code": code, "name": name},
            )
    yield engine
    engine.dispose()


@pytest.fixture
def curated(tmp_path: Path) -> Path:
    directory = tmp_path / "sealed"
    shutil.copytree(CURATED, directory)
    return directory


def importer(engine: Engine, directory: Path) -> CuratedSealedImporter:
    return CuratedSealedImporter(
        directory, SqlUnitOfWork(engine), CatalogService(CATALOG_AUTHORITIES)
    )


def count(engine: Engine, sql: str) -> int:
    with engine.connect() as conn:
        return int(conn.execute(text(sql)).scalar_one())


def rows(engine: Engine) -> tuple[int, int, int]:
    return (
        count(engine, "SELECT count(*) FROM product WHERE kind = 'SEALED'"),
        count(engine, f"SELECT count(*) FROM external_id_mapping WHERE source = '{SOURCE}'"),
        count(engine, "SELECT count(*) FROM candidate_product"),
    )


def entries(directory: Path) -> list[dict[str, Any]]:
    return [
        e
        for path in sorted(directory.glob("*.json"))
        for e in json.loads(path.read_text(encoding="utf-8"))["products"]
    ]


def test_sealed_import_is_idempotent(engine: Engine, curated: Path) -> None:
    total = len(entries(curated))
    first = importer(engine, curated).run()
    assert (first.created, first.linked, first.candidates) == (total, 0, 0)
    assert rows(engine) == (total, total, 0)
    second = importer(engine, curated).run()
    assert (second.created, second.linked, second.candidates) == (0, total, 0)
    assert rows(engine) == (total, total, 0)


def test_sealed_natural_key_includes_language_with_real_entries(
    engine: Engine, curated: Path
) -> None:
    importer(engine, curated).run()
    with engine.connect() as conn:
        found = conn.execute(
            text(
                "SELECT p.language, p.name FROM product p JOIN card_set s ON s.id = p.set_id"
                " WHERE s.code = 'me01' AND p.product_type = 'ELITE_TRAINER_BOX'"
                " ORDER BY p.language"
            )
        ).all()
    assert [language for language, _ in found] == ["en", "es"]
    assert found[1][1].startswith("Caja de Entrenador Élite")


def test_sealed_invalid_entry_reported(engine: Engine, curated: Path) -> None:
    path = next(curated.glob("*.json"))
    document = json.loads(path.read_text(encoding="utf-8"))
    document["products"][3]["product_type"] = "MYSTERY_BOX"
    path.write_text(json.dumps(document), encoding="utf-8")
    entry_id = document["products"][3]["id"]
    with pytest.raises(CatalogImportError) as caught:
        importer(engine, curated).run()
    assert caught.value.category is ErrorCategory.INVALID_PAYLOAD
    message = str(caught.value)
    assert f"{path.name} entry 3 ({entry_id})" in message
    assert "product_type" in message
    assert "MYSTERY_BOX" not in message  # field path only, never the value
    assert rows(engine) == (0, 0, 0)  # validation runs before anything is written


def test_sealed_unknown_set_becomes_candidate(engine: Engine, curated: Path) -> None:
    path = next(curated.glob("*.json"))
    document = json.loads(path.read_text(encoding="utf-8"))
    document["products"] = document["products"][:1]
    document["products"][0]["set"]["code"] = "me99"
    path.write_text(json.dumps(document), encoding="utf-8")
    counts = importer(engine, curated).run()
    assert (counts.created, counts.candidates) == (0, 1)
    with engine.connect() as conn:
        reason = conn.execute(text("SELECT reason FROM candidate_product")).scalar_one()
    assert reason == "SET_NOT_FOUND"
    again = importer(engine, curated).run()
    assert again.candidates == 1
    assert count(engine, "SELECT count(*) FROM candidate_product") == 1  # refreshed, not added


def test_sealed_empty_directory_fails(engine: Engine, tmp_path: Path) -> None:
    empty = tmp_path / "none"
    empty.mkdir()
    with pytest.raises(CatalogImportError) as caught:
        importer(engine, empty).run()
    assert caught.value.category is ErrorCategory.EMPTY_RESULT


def test_sealed_import_updates_metrics(engine: Engine, curated: Path) -> None:
    processed = CATALOG["products_processed_total"]
    detected = CATALOG["new_products_detected_total"]
    assert isinstance(processed, Counter) and isinstance(detected, Counter)
    before = (processed.value(source=SOURCE), detected.value(source=SOURCE))
    counts = importer(engine, curated).run()
    after = (processed.value(source=SOURCE), detected.value(source=SOURCE))
    assert after == (before[0] + counts.fetched, before[1] + counts.created)
