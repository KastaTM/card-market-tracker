"""Contract tests: `docs/data-contracts/catalog-sealed-curated-v1.md` (AC-14)."""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from card_market_tracker.infrastructure.sources.curated_sealed.contract import (
    EmptyResult,
    InvalidPayload,
    load_directory,
)
from card_market_tracker.infrastructure.sources.curated_sealed.importer import to_match_input

REPO = Path(__file__).resolve().parents[2]
CURATED = REPO / "data" / "catalog" / "sealed"
DOC = REPO / "docs" / "data-contracts" / "catalog-sealed-curated-v1.md"


def entry(**changes: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "id": "me01-etb-es",
        "set": {"game": "pokemon", "print_line": "INTERNATIONAL", "code": "me01"},
        "product_type": "ELITE_TRAINER_BOX",
        "language": "es",
        "region": "GLOBAL",
        "edition": "standard",
        "name": "Caja de Entrenador Élite de Megaevolución de JCC Pokémon",
        "provenance": {
            "url": "https://tcg.pokemon.com/es-es/expansions/mega-evolution/",
            "confirmed_on": "2026-12-12",
        },
    }
    return base | changes


def write(directory: Path, products: list[Any], name: str = "a.json", **top: Any) -> Path:
    directory.mkdir(exist_ok=True)
    path = directory / name
    document = {"contract": "catalog-sealed-curated/v1", "products": products} | top
    path.write_text(json.dumps(document), encoding="utf-8")
    return path


def invalid(tmp_path: Path, products: list[Any]) -> str:
    write(tmp_path / "d", products)
    with pytest.raises(InvalidPayload) as caught:
        load_directory(tmp_path / "d")
    return str(caught.value)


def test_curated_files_in_repo_are_valid() -> None:
    loaded = load_directory(CURATED)
    assert len(loaded) >= 10
    assert {item.entry.language for item in loaded} == {"en", "es"}
    for item in loaded:
        assert item.entry.provenance.url.startswith("https://")
        assert item.entry.region and item.entry.edition  # explicit, never defaulted
        assert set(item.raw) >= {"region", "edition", "provenance"}


def test_contract_doc_names_every_entry_field() -> None:
    text = DOC.read_text(encoding="utf-8")
    for field in entry() | {"release_date": 1, "msrp": 1, "exclusivity": 1, "lifecycle": 1}:
        assert f"`{field}`" in text


def test_entry_maps_to_sealed_match_input(tmp_path: Path) -> None:
    write(tmp_path / "d", [entry(msrp={"amount": "59.99", "currency": "EUR"})])
    record, attributes = to_match_input(load_directory(tmp_path / "d")[0])
    assert record.external_id == "me01-etb-es"
    assert (record.language, record.product_type, record.region, record.edition) == (
        ("es",),
        ("ELITE_TRAINER_BOX",),
        ("GLOBAL",),
        ("standard",),
    )
    assert attributes.msrp is not None and attributes.msrp.amount == Decimal("59.99")


@pytest.mark.parametrize(
    ("changes", "field"),
    [
        ({"product_type": "MYSTERY_BOX"}, "product_type"),
        ({"language": "ja"}, "language"),
        ({"region": "GLOBAL ", "id": "x"}, "region"),
        ({"edition": "First Edition"}, "edition"),
        ({"id": "ME01 etb"}, "id"),
        ({"name": "  "}, "name"),
        ({"msrp": {"amount": 59.99, "currency": "EUR"}}, "msrp.amount"),
        ({"msrp": {"amount": "59.999", "currency": "EUR"}}, "msrp.amount"),
        ({"msrp": {"amount": "59.99", "currency": "USD"}}, "msrp.currency"),
        ({"provenance": {"url": "http://x.example", "confirmed_on": "2026-12-12"}}, "url"),
        ({"provenance": {"url": "https://x.example", "confirmed_on": "12/12/2026"}}, "confirmed"),
        ({"release_date": 20251126}, "release_date"),
        ({"set": {"game": "pokemon", "print_line": "WORLD", "code": "me01"}}, "set.print_line"),
        ({"product_type": 3}, "product_type"),
        ({"colour": "red"}, "colour"),
    ],
)
def test_invalid_entry_is_identified(tmp_path: Path, changes: dict[str, Any], field: str) -> None:
    message = invalid(tmp_path, [entry(id="me01-ok-es", language="en"), entry(**changes)])
    assert "a.json entry 1" in message
    assert field in message


@pytest.mark.parametrize("missing", ["region", "edition", "provenance", "set", "name"])
def test_required_fields(tmp_path: Path, missing: str) -> None:
    bad = entry()
    del bad[missing]
    assert missing in invalid(tmp_path, [bad])


def test_explicit_null_is_rejected(tmp_path: Path) -> None:
    assert "release_date" in invalid(tmp_path, [entry(release_date=None)])


def test_duplicate_json_key_is_rejected(tmp_path: Path) -> None:
    directory = tmp_path / "d"
    directory.mkdir()
    (directory / "a.json").write_text(
        '{"contract": "catalog-sealed-curated/v1", "contract": "x", "products": []}',
        encoding="utf-8",
    )
    with pytest.raises(InvalidPayload, match="duplicate JSON key"):
        load_directory(directory)


def test_duplicate_id_and_natural_key_are_rejected(tmp_path: Path) -> None:
    message = invalid(tmp_path, [entry(), entry(name="other")])
    assert "same entry ID as a.json entry 0" in message
    message = invalid(tmp_path, [entry(), entry(id="me01-etb-es-2")])
    assert "same natural key" in message


def test_duplicates_across_files_are_rejected(tmp_path: Path) -> None:
    write(tmp_path / "d", [entry()], name="a.json")
    write(tmp_path / "d", [entry()], name="b.json")
    with pytest.raises(InvalidPayload, match=r"b\.json entry 0 .* a\.json entry 0"):
        load_directory(tmp_path / "d")


def test_wrong_contract_version_is_rejected(tmp_path: Path) -> None:
    write(tmp_path / "d", [entry()], contract="catalog-sealed-curated/v2")
    with pytest.raises(InvalidPayload, match="contract"):
        load_directory(tmp_path / "d")


def test_not_json_is_rejected(tmp_path: Path) -> None:
    directory = tmp_path / "d"
    directory.mkdir()
    (directory / "a.json").write_text("{not json", encoding="utf-8")
    with pytest.raises(InvalidPayload, match=r"a\.json: not UTF-8 JSON"):
        load_directory(directory)


def test_no_entries_is_empty_result(tmp_path: Path) -> None:
    write(tmp_path / "d", [])
    with pytest.raises(EmptyResult):
        load_directory(tmp_path / "d")
    with pytest.raises(EmptyResult):
        load_directory(tmp_path / "missing")


def test_file_over_size_limit_is_rejected(tmp_path: Path) -> None:
    path = write(tmp_path / "d", [entry()])
    path.write_text(path.read_text(encoding="utf-8") + " " * 1_000_001, encoding="utf-8")
    with pytest.raises(InvalidPayload, match="larger than"):
        load_directory(tmp_path / "d")


def test_non_utf8_is_rejected(tmp_path: Path) -> None:
    directory = tmp_path / "d"
    directory.mkdir()
    (directory / "a.json").write_bytes(b'{"contract": "\xff"}')
    with pytest.raises(InvalidPayload, match="not UTF-8 JSON"):
        load_directory(directory)


@pytest.mark.parametrize("constant", ["NaN", "Infinity", "-Infinity"])
def test_non_standard_constants_are_rejected(tmp_path: Path, constant: str) -> None:
    directory = tmp_path / "d"
    directory.mkdir()
    (directory / "a.json").write_text(
        '{"contract": "catalog-sealed-curated/v1", "products": [' + constant + "]}",
        encoding="utf-8",
    )
    with pytest.raises(InvalidPayload, match="non-standard JSON constant"):
        load_directory(directory)


def test_directory_named_json_is_rejected(tmp_path: Path) -> None:
    (tmp_path / "d" / "x.json").mkdir(parents=True)
    with pytest.raises(InvalidPayload, match=r"x\.json: not a regular file"):
        load_directory(tmp_path / "d")
