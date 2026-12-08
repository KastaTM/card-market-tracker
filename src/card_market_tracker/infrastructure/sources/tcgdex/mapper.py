"""TCGdex ingestion records -> source-neutral match inputs (ADR-0003, ADR-0004).

External IDs follow `docs/data-contracts/catalog-tcgdex-v1.md`:
`set:<print line>:<set id>` and `card:<card id>:<language>:<TCGdex variant flag>`.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, get_args

from card_market_tracker.catalog.enums import PrintLine, SingleVariant
from card_market_tracker.infrastructure.sources.tcgdex.contract import (
    Card,
    InvalidPayload,
    SetDetail,
    TcgdexLanguage,
)
from card_market_tracker.normalization.catalog_service import SetAttributes, SingleAttributes
from card_market_tracker.normalization.matching import (
    MappedSet,
    SetMatchInput,
    SingleMatchInput,
)

SOURCE = "tcgdex"
GAME = "pokemon"
NO_VARIANT = "none"  # external-ID suffix when the card lists no printing

# TCGdex `variants` flags -> canonical variants. An unlisted flag that is `true` is
# passed on as `tcgdex:<flag>`, which never parses as a canonical variant, so
# matching sends it to the queue as UNSUPPORTED_VALUE.
VARIANT_FLAGS: dict[str, SingleVariant] = {
    "normal": SingleVariant.NORMAL,
    "holo": SingleVariant.HOLO,
    "reverse": SingleVariant.REVERSE_HOLO,
    "firstEdition": SingleVariant.FIRST_EDITION,
    "wPromo": SingleVariant.PROMO_STAMP,
}


@dataclass(frozen=True)
class SingleRecord:
    """One canonical-single candidate from one TCGdex card: a printing in one language."""

    match_input: SingleMatchInput
    attributes: SingleAttributes
    ingestion_record: dict[str, Any]


LANGUAGES: frozenset[str] = frozenset(get_args(TcgdexLanguage))


def print_line(language: TcgdexLanguage) -> PrintLine:
    if language not in LANGUAGES:
        raise ValueError(f"not a TCGdex language: {language!r}")
    return PrintLine.JAPAN if language == "ja" else PrintLine.INTERNATIONAL


def _variant_value(flag: str) -> str:
    known = VARIANT_FLAGS.get(flag)
    return known.value if known is not None else f"tcgdex:{flag}"


def set_external_id(set_id: str, language: TcgdexLanguage) -> str:
    return f"set:{print_line(language)}:{set_id}"


def to_set_record(
    detail: SetDetail, language: TcgdexLanguage
) -> tuple[SetMatchInput, SetAttributes]:
    match_input = SetMatchInput(
        source=SOURCE,
        external_id=set_external_id(detail.id, language),
        game=(GAME,),
        print_line=(print_line(language).value,),
        code=(detail.id,),
    )
    return match_input, SetAttributes(name=detail.name, release_date=detail.releaseDate)


def to_single_records(
    card: Card, language: TcgdexLanguage, requested_set_id: str
) -> list[SingleRecord]:
    """One record per printing flagged `true`; one with no variant if none is.

    `requested_set_id` is the set whose card list named this card: a card that
    claims another set is a contract violation.
    """
    if card.set.id != requested_set_id:
        raise InvalidPayload(
            f"card {card.id!r} belongs to set {card.set.id!r}, not {requested_set_id!r}"
        )
    flags = sorted(flag for flag, present in (card.variants or {}).items() if present)
    options: list[str | None] = [*flags] or [None]
    records = []
    for flag in options:
        variant = (_variant_value(flag),) if flag else ()
        match_input = SingleMatchInput(
            source=SOURCE,
            external_id=f"card:{card.id}:{language}:{flag or NO_VARIANT}",
            set_ref=MappedSet(set_external_id(card.set.id, language)),
            language=(language,),
            number=(card.localId,) if card.localId else (),
            variant=variant,
        )
        ingestion_record = card.model_dump(mode="json", exclude_none=True)
        ingestion_record.update(language=language, variant_flag=flag or NO_VARIANT)
        records.append(
            SingleRecord(
                match_input, SingleAttributes(name=card.name, rarity=card.rarity), ingestion_record
            )
        )
    return records
