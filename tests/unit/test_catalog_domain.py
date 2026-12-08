"""AC-07: catalog entities, closed enums, identity rules and Money (ADR-0003)."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from card_market_tracker.catalog.entities import (
    CardSet,
    Game,
    SealedProduct,
    Single,
    ensure_language_fits,
)
from card_market_tracker.catalog.enums import (
    Language,
    PrintLine,
    ProductKind,
    ProductLifecycle,
    Region,
    SealedProductType,
    SingleVariant,
)
from card_market_tracker.catalog.identity import canonical_number
from card_market_tracker.catalog.money import Money

CONTEXT = (Path(__file__).resolve().parents[2] / "docs" / "context.md").read_text(encoding="utf-8")
SEEN = datetime(2026, 12, 8, 10, 30, tzinfo=UTC)


def _single(**changes: Any) -> Single:
    values: dict[str, Any] = {
        "set_id": 1,
        "language": Language.ES,
        "name": "Bulbasaur",
        "first_seen_at": SEEN,
        "first_seen_source": "tcgdex",
        "printed_number": "001/165",
        "variant": SingleVariant.NORMAL,
    }
    return Single(**(values | changes))


def _sealed(**changes: Any) -> SealedProduct:
    values: dict[str, Any] = {
        "set_id": 1,
        "language": Language.ES,
        "name": "Elite Trainer Box",
        "first_seen_at": SEEN,
        "first_seen_source": "curated-sealed",
        "product_type": SealedProductType.ELITE_TRAINER_BOX,
    }
    return SealedProduct(**(values | changes))


def test_lifecycle_enum_matches_context() -> None:
    row = next(line for line in CONTEXT.splitlines() if line.startswith("| **Product lifecycle**"))
    assert [v.value for v in ProductLifecycle] == re.findall(r"`([A-Z_]+)`", row)


def test_sealed_product_types_match_context() -> None:
    line = next(s for s in CONTEXT.splitlines() if s.startswith("Initial sealed types:"))
    names = line.removeprefix("Initial sealed types:").strip().rstrip(".").split(", ")
    assert [v.value for v in SealedProductType] == [
        re.sub(r"[ /]", "_", name).upper() for name in names
    ]


def test_closed_enums_hold_the_adr_values() -> None:
    assert [v.value for v in ProductKind] == ["SINGLE", "SEALED"]
    assert [v.value for v in PrintLine] == ["INTERNATIONAL", "JAPAN"]
    assert [v.value for v in Language] == ["en", "es", "ja"]
    assert [v.value for v in Region] == ["GLOBAL", "EU", "NA", "JP"]
    assert [v.value for v in SingleVariant] == [
        "NORMAL",
        "HOLO",
        "REVERSE_HOLO",
        "FIRST_EDITION",
        "PROMO_STAMP",
    ]


@pytest.mark.parametrize(
    ("printed", "canonical"),
    [
        ("001", "1"),
        ("000", "0"),
        ("1/165", "1"),
        ("TG05", "TG5"),
        (" tg05/TG30 ", "TG5"),
        ("100", "100"),
        ("SWSH001", "SWSH1"),
        ("001a", "1A"),
        ("H01-02", "H1-2"),
    ],
)
def test_canonical_number(printed: str, canonical: str) -> None:
    assert canonical_number(printed) == canonical
    assert canonical_number(canonical) == canonical


@pytest.mark.parametrize("printed", ["", "   ", "/165", "1|2"])
def test_canonical_number_rejects_unusable_input(printed: str) -> None:
    with pytest.raises(ValueError):
        canonical_number(printed)


def test_single_derives_number_and_keeps_printed_form() -> None:
    single = _single()
    assert (single.number, single.printed_number) == ("1", "001/165")
    assert single.kind is ProductKind.SINGLE
    assert single.lifecycle is ProductLifecycle.UNKNOWN


def test_sealed_defaults() -> None:
    sealed = _sealed()
    assert (sealed.region, sealed.edition) == (Region.GLOBAL, "standard")
    assert sealed.kind is ProductKind.SEALED
    assert sealed.msrp is None


@pytest.mark.parametrize("edition", ["", "Standard", "pokemon center", "-ex", "a|b"])
def test_sealed_edition_must_be_a_slug(edition: str) -> None:
    with pytest.raises(ValueError, match="edition"):
        _sealed(edition=edition)


@pytest.mark.parametrize("code", ["sv03.5", "me06", "sv2a", "p-a", "misc"])
def test_set_code_accepts_source_style_codes(code: str) -> None:
    card_set = CardSet(
        game_id=1,
        print_line=PrintLine.INTERNATIONAL,
        code=code,
        name="Set",
        first_seen_at=SEEN,
        first_seen_source="tcgdex",
    )
    assert card_set.code == code


@pytest.mark.parametrize("code", ["", "SV03", "sv 03", "a|b"])
def test_set_code_rejects_non_canonical_form(code: str) -> None:
    with pytest.raises(ValueError, match="code"):
        CardSet(
            game_id=1,
            print_line=PrintLine.INTERNATIONAL,
            code=code,
            name="Set",
            first_seen_at=SEEN,
            first_seen_source="tcgdex",
        )


def test_game_code_must_be_a_slug() -> None:
    assert Game(code="pokemon", name="Pokémon TCG").code == "pokemon"
    with pytest.raises(ValueError, match="code"):
        Game(code="Pokemon", name="Pokémon TCG")


@pytest.mark.parametrize("field", ["name", "first_seen_source"])
def test_required_text_cannot_be_blank(field: str) -> None:
    with pytest.raises(ValueError, match=field):
        _single(**{field: "  "})


def test_first_seen_at_is_utc_and_aware() -> None:
    madrid = timezone(timedelta(hours=1))
    single = _single(first_seen_at=datetime(2026, 12, 8, 11, 30, tzinfo=madrid))
    assert single.first_seen_at == SEEN
    assert single.first_seen_at.utcoffset() == timedelta(0)
    with pytest.raises(ValueError, match="timezone"):
        _single(first_seen_at=datetime(2026, 12, 8, 10, 30))


@pytest.mark.parametrize(
    ("print_line", "language"),
    [(PrintLine.INTERNATIONAL, Language.JA), (PrintLine.JAPAN, Language.ES)],
)
def test_language_must_belong_to_print_line(print_line: PrintLine, language: Language) -> None:
    with pytest.raises(ValueError, match="print line"):
        ensure_language_fits(print_line, language)


@pytest.mark.parametrize(
    ("print_line", "language"),
    [
        (PrintLine.INTERNATIONAL, Language.EN),
        (PrintLine.INTERNATIONAL, Language.ES),
        (PrintLine.JAPAN, Language.JA),
    ],
)
def test_language_of_its_print_line_is_accepted(print_line: PrintLine, language: Language) -> None:
    ensure_language_fits(print_line, language)


@pytest.mark.parametrize(
    ("amount", "currency", "minor"),
    [("59.99", "EUR", 5999), ("60", "EUR", 6000), ("0", "USD", 0), ("5500", "JPY", 5500)],
)
def test_money_converts_exactly(amount: str, currency: str, minor: int) -> None:
    money = Money(Decimal(amount), currency)
    assert money.to_minor_units() == minor
    assert Money.from_minor_units(minor, currency) == money


@pytest.mark.parametrize(
    ("amount", "currency"),
    [
        ("59.999", "EUR"),
        ("0.5", "JPY"),
        ("0.1000000000000000000000000000001", "EUR"),
        ("1E+30", "EUR"),
        ("NaN", "EUR"),
        ("Infinity", "EUR"),
        ("1", "eur"),
        ("1", "XXX"),
    ],
)
def test_money_never_rounds_or_guesses(amount: str, currency: str) -> None:
    with pytest.raises(ValueError):
        Money(Decimal(amount), currency)


def test_money_rejects_float() -> None:
    with pytest.raises(TypeError):
        Money(59.99, "EUR")  # type: ignore[arg-type]


def test_msrp_cannot_be_negative() -> None:
    with pytest.raises(ValueError, match="msrp"):
        _sealed(msrp=Money(Decimal("-1"), "EUR"))
