"""Ingestion models of `docs/data-contracts/catalog-tcgdex-v1.md`.

Raw TCGdex JSON is untrusted: it is validated here and nothing else crosses the
boundary. Unknown fields are ignored; a missing required field, a wrong type or
an explicit `null` anywhere is a contract violation (`INVALID_PAYLOAD`), and an
empty list where items are expected is `EMPTY_RESULT`.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from datetime import date
from typing import Annotated, Any, Literal
from urllib.parse import quote, unquote

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    NonNegativeInt,
    StringConstraints,
    TypeAdapter,
    ValidationError,
    model_validator,
)

NonBlank = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
# IDs go into composed external IDs (`card:<id>:<lang>:<flag>`) and URL paths. Some
# TCGdex IDs contain a literal `%` (`exu-%3F`, the Unown "?" card, served at
# `/cards/exu-%253F`). Allowed: letters, digits, `.`, `_`, `-`, `!`, `%`; never
# only dots (`.` or `..` would change the path). Defence in depth: the ID must also be
# safe once percent-decoded, so even a server that decoded twice sees no `/` or `:`.
_RAW_ID = re.compile(r"[A-Za-z0-9._!%-]+")  # `?` only percent-encoded, as TCGdex sends it
_DECODED_ID = re.compile(r"[A-Za-z0-9._!?-]*[A-Za-z0-9_!?-][A-Za-z0-9._!?-]*")


def _tcgdex_id(value: str) -> str:
    if not _RAW_ID.fullmatch(value) or not _DECODED_ID.fullmatch(unquote(value)):
        raise ValueError("not a safe TCGdex ID")
    return value


TcgdexId = Annotated[str, AfterValidator(_tcgdex_id)]


def id_path_segment(tcgdex_id: str) -> str:
    """The ID as one URL path segment: every reserved character encoded, `%` included."""
    return quote(tcgdex_id, safe="")


_ISO_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")


def _iso_date(value: object) -> date:
    # The null check runs in Python mode, where a strict date refuses JSON text.
    if not isinstance(value, str) or not _ISO_DATE.fullmatch(value):
        raise ValueError("expected a YYYY-MM-DD date")
    return date.fromisoformat(value)


IsoDate = Annotated[date, BeforeValidator(_iso_date)]
TcgdexLanguage = Literal["en", "es", "ja"]  # the `{lang}` path segment


class InvalidPayload(ValueError):
    """The payload breaks the contract: log `error_category=INVALID_PAYLOAD`."""


class EmptyResult(ValueError):
    """Zero items where the contract expects some: log `error_category=EMPTY_RESULT`."""


class _Model(BaseModel):
    model_config = ConfigDict(strict=True, extra="ignore", frozen=True)

    @model_validator(mode="before")
    @classmethod
    def _no_nulls(cls, data: Any) -> Any:
        # TCGdex omits absent fields; an explicit null is a schema change.
        if isinstance(data, dict):
            nulls = sorted(key for key, value in data.items() if value is None)
            if nulls:
                raise ValueError(f"unexpected null in {', '.join(nulls)}")
        return data


class CardCount(_Model):
    total: NonNegativeInt
    official: NonNegativeInt


class SetSummary(_Model):
    """An item of `GET /v2/{lang}/sets`."""

    id: TcgdexId
    name: NonBlank
    cardCount: CardCount


class Serie(_Model):
    id: TcgdexId
    name: NonBlank


class CardSummary(_Model):
    """An item of a set's `cards` list: only `id` is needed (cards are fetched one by one)."""

    id: TcgdexId
    localId: NonBlank | None = None
    name: NonBlank | None = None


class SetDetail(_Model):
    """`GET /v2/{lang}/sets/{id}`."""

    id: TcgdexId
    name: NonBlank
    cardCount: CardCount
    cards: list[CardSummary]
    serie: Serie | None = None
    releaseDate: IsoDate | None = None


class CardSetRef(_Model):
    id: TcgdexId
    name: NonBlank


class Card(_Model):
    """`GET /v2/{lang}/cards/{id}`.

    `localId` and `variants` are natural-key inputs: when absent (incomplete
    ES/JA cards) the record still validates and matching sends it to the
    candidate queue as `INCOMPLETE_KEY` (ADR-0004).
    """

    id: TcgdexId
    name: NonBlank
    set: CardSetRef
    localId: NonBlank | None = None
    rarity: NonBlank | None = None
    variants: dict[NonBlank, bool] | None = None


_SET_LIST = TypeAdapter(list[SetSummary], config=ConfigDict(strict=True))
_SET = TypeAdapter(SetDetail)
_CARD = TypeAdapter(Card)


def validate_payload[T](adapter: TypeAdapter[T], payload: str | bytes) -> T:
    try:
        return adapter.validate_json(payload)
    except ValidationError as error:
        # Field paths and error types only: `str(error)` would carry the untrusted
        # input values into the logs (ARCHITECTURE logging rule).
        problems = [
            f"{'.'.join(map(str, e['loc'])) or '<root>'}: {e['type']}"
            for e in error.errors(include_input=False, include_url=False)
        ]
        shown = "; ".join(problems[:10]) + (
            f"; +{len(problems) - 10} more" if len(problems) > 10 else ""
        )
        raise InvalidPayload(f"{error.error_count()} contract violation(s): {shown}") from None


def parse_set_list(payload: str | bytes) -> tuple[SetSummary, ...]:
    sets: list[SetSummary] = validate_payload(_SET_LIST, payload)
    if not sets:
        raise EmptyResult("TCGdex returned no sets")
    return tuple(sets)


def parse_set(payload: str | bytes, *, allow_empty: bool = False) -> SetDetail:
    """`allow_empty`: the caller decides what an empty `cards` list means (one language)."""
    detail = validate_payload(_SET, payload)
    if not detail.cards and not allow_empty:
        raise EmptyResult(f"TCGdex set {detail.id!r} has no cards")
    return detail


def parse_card(payload: str | bytes) -> Card:
    return validate_payload(_CARD, payload)


_SET_CODE: TypeAdapter[str] = TypeAdapter(TcgdexId)


def valid_set_codes(codes: Iterable[str]) -> bool:
    """Whether every code can go into a URL path: the rules of a TCGdex ID."""
    try:
        for code in codes:
            _SET_CODE.validate_python(code)
    except ValidationError:
        return False
    return True
