"""Contract tests: `docs/data-contracts/catalog-tcgdex-v1.md` against captured fixtures."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest

from card_market_tracker.infrastructure.sources.tcgdex.contract import (
    EmptyResult,
    InvalidPayload,
    id_path_segment,
    parse_card,
    parse_set,
    parse_set_list,
)

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "catalog" / "tcgdex"


def fixture(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


def test_set_list_normal() -> None:
    sets = parse_set_list(fixture("set-list-en.json"))
    assert {s.id for s in sets} == {"base1", "sv03.5", "me06"}
    assert all(s.cardCount.total >= s.cardCount.official for s in sets)


def test_set_list_page_has_same_shape() -> None:
    assert len(parse_set_list(fixture("set-list-page.json"))) == 3


def test_empty_set_list_is_empty_result() -> None:
    with pytest.raises(EmptyResult):
        parse_set_list(fixture("set-list-empty.json"))


@pytest.mark.parametrize(("lang", "name"), [("en", "Delta Reign"), ("es", "Dominio Delta")])
def test_set_detail_each_language(lang: str, name: str) -> None:
    detail = parse_set(fixture(f"set-me06-{lang}.json"))
    assert (detail.id, detail.name) == ("me06", name)
    assert detail.releaseDate == date(2026, 11, 6)
    assert [c.localId for c in detail.cards] == ["001", "002", "003"]


def test_set_without_cards_is_empty_result() -> None:
    payload = fixture("set-me06-en.json").decode().replace('"cards": [', '"cards": [], "x": [', 1)
    with pytest.raises(EmptyResult):
        parse_set(payload)


@pytest.mark.parametrize(
    ("name", "lang_name", "rarity"),
    [
        ("card-sv03.5-001-es.json", "Bulbasaur", "Común"),
        ("card-me06-001-en.json", "Heracross", "Common"),
    ],
)
def test_card_each_language(name: str, lang_name: str, rarity: str) -> None:
    card = parse_card(fixture(name))
    assert card.name == lang_name and card.rarity == rarity
    assert card.localId == "001"
    assert card.variants == {
        "firstEdition": False,
        "holo": False,
        "normal": True,
        "reverse": True,
        "wPromo": False,
    }


def test_unknown_fields_are_ignored() -> None:
    card = parse_card(fixture("card-sv03.5-001-es.json"))  # has `hp`, `illustrator`, …
    assert not hasattr(card, "hp")


def test_card_without_local_id_still_validates() -> None:
    card = parse_card(fixture("card-missing-localid.json"))
    assert card.localId is None and card.variants is not None


def test_card_without_variants_still_validates() -> None:
    card = parse_card(fixture("card-missing-variants.json"))
    assert card.variants is None and card.localId == "001"


def test_incomplete_card_summary_does_not_fail_the_set() -> None:
    detail = parse_set(fixture("set-card-summary-incomplete.json"))
    assert [(c.localId, c.name) for c in detail.cards] == [
        ("001", "Heracross"),
        (None, "Surskit"),
        ("003", None),
    ]


@pytest.mark.parametrize("bad_id", ["me06:x", "me 06", ""])
def test_id_with_separator_or_space_is_invalid_payload(bad_id: str) -> None:
    payload = fixture("card-me06-001-en.json").decode().replace('"me06-001"', f'"{bad_id}"', 1)
    with pytest.raises(InvalidPayload):
        parse_card(payload)


def test_unknown_variant_flag_is_kept() -> None:
    assert parse_card(fixture("card-unknown-variant.json")).variants == {
        "firstEdition": False,
        "holo": False,
        "normal": True,
        "reverse": True,
        "wPromo": False,
        "shadowless": True,
    }


@pytest.mark.parametrize(
    ("name", "parse"),
    [
        ("card-missing-name.json", parse_card),
        ("card-malformed-variant.json", parse_card),
        ("card-null-rarity.json", parse_card),
        ("card-not-an-object.json", parse_card),
        ("set-missing-id.json", parse_set),
        ("card-me06-001-en.json", parse_set_list),
    ],
)
def test_contract_violation_is_invalid_payload(name: str, parse: object) -> None:
    assert callable(parse)
    with pytest.raises(InvalidPayload):
        parse(fixture(name))


@pytest.mark.parametrize(
    "payload",
    [
        b"not json",
        b'[{"id": "x", "name": "X", "cardCount": {"total": -1, "official": 0}}]',
        b'[{"id": "  ", "name": "X", "cardCount": {"total": 1, "official": 1}}]',
        b'[{"id": "x", "name": "X", "cardCount": {"total": "1", "official": 1}}]',
        b'[{"id": "x", "name": "X", "cardCount": null}]',
    ],
)
def test_malformed_set_list_is_invalid_payload(payload: bytes) -> None:
    with pytest.raises(InvalidPayload):
        parse_set_list(payload)


@pytest.mark.parametrize("release", ["20261106", '"2026/11/06"', '"2026-13-01"', "null"])
def test_bad_release_date_is_invalid_payload(release: str) -> None:
    payload = fixture("set-me06-en.json").decode().replace('"2026-11-06"', release, 1)
    with pytest.raises(InvalidPayload):
        parse_set(payload)


@pytest.mark.parametrize(
    "bad_id",
    ["..", ".", "me06/x", "me06%2F", "é01", "%2E%2E", "a%3Ab", "a%20b", "%", "exu-?", "a%252F"],
)
def test_id_that_could_change_a_url_path_is_invalid_payload(bad_id: str) -> None:
    payload = fixture("card-me06-001-en.json").decode().replace('"me06-001"', f'"{bad_id}"', 1)
    with pytest.raises(InvalidPayload):
        parse_card(payload)


def test_violation_message_carries_no_input_values() -> None:
    payload = (
        b'[{"id": "x", "name": "X", "cardCount": {"total": "SENSITIVE-VALUE", "official": 1}}]'
    )
    with pytest.raises(InvalidPayload) as error:
        parse_set_list(payload)
    message = str(error.value)
    assert "SENSITIVE-VALUE" not in message
    assert "0.cardCount.total: int_type" in message


@pytest.mark.parametrize(("raw", "segment"), [("exu-!", "exu-%21"), ("exu-%3F", "exu-%253F")])
def test_unown_ids_are_accepted_and_encoded(raw: str, segment: str) -> None:
    payload = fixture("card-me06-001-en.json").decode().replace('"me06-001"', f'"{raw}"', 1)
    assert parse_card(payload).id == raw
    assert id_path_segment(raw) == segment


def test_set_with_empty_cards_is_allowed_when_asked() -> None:
    payload = fixture("set-me06-es.json").decode()
    detail = json.loads(payload)
    detail["cards"] = []
    assert parse_set(json.dumps(detail), allow_empty=True).cards == []


def test_serie_id_follows_the_id_rule() -> None:
    detail = json.loads(fixture("set-me06-en.json"))
    detail["serie"]["id"] = "me/../x"
    with pytest.raises(InvalidPayload):
        parse_set(json.dumps(detail))
