"""TCGdex ingestion records -> match inputs, and end to end through matching."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from sqlalchemy import Engine

from card_market_tracker.catalog.enums import CandidateReason, Language, SingleVariant
from card_market_tracker.infrastructure.db import engine as db_engine
from card_market_tracker.infrastructure.db import migrate
from card_market_tracker.infrastructure.db.unit_of_work import SqlUnitOfWork
from card_market_tracker.infrastructure.sources.tcgdex.contract import (
    InvalidPayload,
    parse_card,
    parse_set,
)
from card_market_tracker.infrastructure.sources.tcgdex.mapper import (
    SOURCE,
    set_external_id,
    to_set_record,
    to_single_records,
)
from card_market_tracker.normalization.catalog_service import Applied, CatalogService
from card_market_tracker.normalization.matching import (
    Authorities,
    Authority,
    AuthorityScope,
    MappedSet,
    ToCandidate,
)

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "catalog" / "tcgdex"
NOW = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)
AUTHORITIES = Authorities(
    [
        Authority(SOURCE, AuthorityScope.SET),
        Authority(SOURCE, AuthorityScope.SINGLE, frozenset({Language.EN, Language.ES})),
    ]
)


def fixture(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


def test_set_record() -> None:
    match_input, attributes = to_set_record(parse_set(fixture("set-me06-es.json")), "es")
    assert match_input.external_id == "set:INTERNATIONAL:me06"
    assert (match_input.game, match_input.print_line, match_input.code) == (
        ("pokemon",),
        ("INTERNATIONAL",),
        ("me06",),
    )
    assert attributes.name == "Dominio Delta" and attributes.release_date == date(2026, 11, 6)


def test_japanese_sets_use_their_own_print_line() -> None:
    assert set_external_id("SV2a", "ja") == "set:JAPAN:SV2a"


def test_one_record_per_true_variant_flag() -> None:
    records = to_single_records(parse_card(fixture("card-sv03.5-001-es.json")), "es", "sv03.5")
    assert [r.match_input.external_id for r in records] == [
        "card:sv03.5-001:es:normal",
        "card:sv03.5-001:es:reverse",
    ]
    assert [r.match_input.variant for r in records] == [
        (SingleVariant.NORMAL.value,),
        (SingleVariant.REVERSE_HOLO.value,),
    ]
    first = records[0]
    assert first.match_input.set_ref == MappedSet("set:INTERNATIONAL:sv03.5")
    assert (first.match_input.language, first.match_input.number) == (("es",), ("001",))
    assert (first.attributes.name, first.attributes.rarity) == ("Bulbasaur", "Común")
    assert first.ingestion_record["language"] == "es"
    assert first.ingestion_record["variant_flag"] == "normal"


def test_every_known_flag_maps_to_a_canonical_variant() -> None:
    payload = fixture("card-me06-001-en.json").decode().replace("false", "true")
    variants = {r.match_input.variant for r in to_single_records(parse_card(payload), "en", "me06")}
    assert variants == {(v.value,) for v in SingleVariant}


def test_unknown_flag_passes_through() -> None:
    records = to_single_records(parse_card(fixture("card-unknown-variant.json")), "en", "me06")
    assert ("tcgdex:shadowless",) in {r.match_input.variant for r in records}


def test_missing_variants_gives_one_record_without_variant() -> None:
    records = to_single_records(parse_card(fixture("card-missing-variants.json")), "en", "me06")
    assert len(records) == 1
    assert records[0].match_input.variant == ()
    assert records[0].match_input.external_id == "card:me06-001:en:none"
    assert records[0].ingestion_record["variant_flag"] == "none"


def test_missing_local_id_gives_no_number() -> None:
    records = to_single_records(parse_card(fixture("card-missing-localid.json")), "en", "me06")
    assert all(r.match_input.number == () for r in records)


@pytest.fixture
def engine(tmp_path: Path) -> Iterator[Engine]:
    engine = db_engine.create_db_engine(tmp_path / "cmt.sqlite3")
    migrate.upgrade(engine)
    yield engine
    engine.dispose()


def test_end_to_end_through_matching(engine: Engine) -> None:
    uow = SqlUnitOfWork(engine)
    service = CatalogService(AUTHORITIES, clock=lambda: NOW)
    with uow.transaction() as repos:
        for lang in ("en", "es"):
            match_input, attributes = to_set_record(
                parse_set(fixture(f"set-me06-{lang}.json")), lang
            )
            service.apply_set(repos, match_input, attributes)
        applied = [
            service.apply_product(repos, r.match_input, r.attributes, r.ingestion_record).applied
            for name, lang, set_id in (
                ("card-me06-001-en.json", "en", "me06"),
                ("card-sv03.5-001-es.json", "es", "sv03.5"),
            )
            for r in to_single_records(parse_card(fixture(name)), lang, set_id)
        ]
        missing = to_single_records(
            parse_card(fixture("card-missing-variants.json")), "en", "me06"
        )[0]
        queued = service.apply_product(
            repos, missing.match_input, missing.attributes, missing.ingestion_record
        )
    # EN me06 normal + reverse are created; ES sv03.5 has no imported set yet.
    assert applied == [Applied.CREATED, Applied.CREATED, Applied.CANDIDATE, Applied.CANDIDATE]
    assert queued.outcome == ToCandidate(CandidateReason.INCOMPLETE_KEY)


def test_flag_resembling_a_canonical_name_is_not_canonical() -> None:
    payload = fixture("card-unknown-variant.json").decode().replace("shadowless", "first_edition")
    records = to_single_records(parse_card(payload), "en", "me06")
    assert ("tcgdex:first_edition",) in {r.match_input.variant for r in records}


def test_card_from_another_set_is_invalid_payload() -> None:
    with pytest.raises(InvalidPayload):
        to_single_records(parse_card(fixture("card-me06-001-en.json")), "en", "sv03.5")


def test_unknown_language_is_refused() -> None:
    with pytest.raises(ValueError, match="not a TCGdex language"):
        set_external_id("me06", "fr")  # type: ignore[arg-type]
