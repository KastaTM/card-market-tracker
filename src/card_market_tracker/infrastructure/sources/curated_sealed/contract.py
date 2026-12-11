"""Ingestion models of `docs/data-contracts/catalog-sealed-curated-v1.md`.

The curated files are written by hand, so they are validated as strictly as any
external payload: unknown fields, explicit `null`, a duplicated JSON key, a
duplicated entry ID or natural key are all contract violations. Every error names
the file, the entry index and its ID, and the field path, never the value.
"""

from __future__ import annotations

import json
import re
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationError,
)

from card_market_tracker.catalog.enums import (
    PrintLine,
    ProductLifecycle,
    Region,
    SealedProductType,
)
from card_market_tracker.catalog.identity import EDITION, GAME_CODE, SET_CODE
from card_market_tracker.catalog.money import Money
from card_market_tracker.infrastructure.sources.tcgdex.contract import (
    EmptyResult,
    InvalidPayload,
    IsoDate,
)

CONTRACT = "catalog-sealed-curated/v1"
MAX_FILE_BYTES = 1_000_000

__all__ = [
    "CONTRACT",
    "CuratedFile",
    "EmptyResult",
    "Entry",
    "InvalidPayload",
    "LoadedEntry",
    "load_directory",
]


def _pattern(regex: re.Pattern[str], what: str) -> AfterValidator:
    def check(value: str) -> str:
        if not regex.fullmatch(value):
            raise ValueError(f"not a valid {what}")
        return value

    return AfterValidator(check)


ENTRY_ID = re.compile(r"[a-z0-9]+(?:[._-][a-z0-9]+)*")
_AMOUNT = re.compile(r"[0-9]{1,7}(?:\.[0-9]{1,2})?")

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
EntryId = Annotated[str, StringConstraints(max_length=80), _pattern(ENTRY_ID, "entry ID")]


def _text_only(value: object) -> object:
    if not isinstance(value, str):
        raise ValueError("expected text")
    return value


# Strict mode accepts only enum instances; JSON gives the value as text.
_Lax = Field(strict=False)
_Text = BeforeValidator(_text_only)
PrintLineText = Annotated[PrintLine, _Lax, _Text]
SealedProductTypeText = Annotated[SealedProductType, _Lax, _Text]
RegionText = Annotated[Region, _Lax, _Text]
LifecycleText = Annotated[ProductLifecycle, _Lax, _Text]


def _https_url(value: str) -> str:
    if not value.startswith("https://") or len(value) > 500 or any(c.isspace() for c in value):
        raise ValueError("expected an https:// URL")
    return value


def _amount(value: object) -> Decimal:
    # A string, never a JSON number: a float would lose cents before we see it.
    if not isinstance(value, str) or not _AMOUNT.fullmatch(value):
        raise ValueError("expected a decimal string such as '59.99'")
    return Decimal(value)


class _Model(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)


class SetRefModel(_Model):
    game: Annotated[str, _pattern(GAME_CODE, "game code")]
    print_line: PrintLineText
    code: Annotated[str, _pattern(SET_CODE, "set code")]


class MsrpModel(_Model):
    amount: Annotated[Decimal, BeforeValidator(_amount)]
    currency: Literal["EUR"]

    def to_money(self) -> Money:
        return Money(self.amount, self.currency)


class Provenance(_Model):
    """Where the Owner confirmed the entry, and when."""

    url: Annotated[str, AfterValidator(_https_url)]
    confirmed_on: IsoDate


class Entry(_Model):
    id: EntryId
    set: SetRefModel
    product_type: SealedProductTypeText
    language: Literal["en", "es"]  # OD-01; `ja` needs a contract revision
    region: RegionText
    edition: Annotated[str, StringConstraints(max_length=40), _pattern(EDITION, "edition")]
    name: Text
    release_date: IsoDate | None = None
    msrp: MsrpModel | None = None
    exclusivity: Text | None = None
    lifecycle: LifecycleText = ProductLifecycle.UNKNOWN
    provenance: Provenance

    def natural_key(self) -> tuple[str, ...]:
        return (
            self.set.game,
            self.set.print_line,
            self.set.code,
            self.product_type,
            self.language,
            self.region,
            self.edition,
        )


class CuratedFile(_Model):
    contract: Literal["catalog-sealed-curated/v1"]
    products: list[Entry]


class LoadedEntry(BaseModel):
    """An entry and where it came from, for error messages and the ingestion record."""

    model_config = ConfigDict(frozen=True)

    file: str
    index: int
    entry: Entry
    raw: dict[str, Any]


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise InvalidPayload(f"duplicate JSON key {key!r}")
        result[key] = value
    return result


def _reject_constant(name: str) -> Any:
    raise InvalidPayload(f"non-standard JSON constant {name}")


def _no_nulls(value: Any, path: str) -> None:
    if value is None:
        raise InvalidPayload(f"explicit null at {path or '<root>'}: omit the field instead")
    if isinstance(value, dict):
        for key, item in value.items():
            _no_nulls(item, f"{path}.{key}" if path else str(key))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            _no_nulls(item, f"{path}[{index}]")


def _where(file: str, index: int | None, raw: Any) -> str:
    if index is None:
        return file
    entry_id = raw.get("id") if isinstance(raw, dict) else None
    safe_id = entry_id if isinstance(entry_id, str) and ENTRY_ID.fullmatch(entry_id) else "?"
    return f"{file} entry {index} ({safe_id})"


def _describe(error: ValidationError) -> str:
    return "; ".join(
        f"{'.'.join(str(p) for p in e['loc']) or '<root>'}: {e['msg']}"
        for e in error.errors(include_input=False, include_url=False)
    )


def _load_file(path: Path) -> list[LoadedEntry]:
    name = path.name
    try:
        if not path.is_file():
            raise InvalidPayload(f"{name}: not a regular file")
        if path.stat().st_size > MAX_FILE_BYTES:
            raise InvalidPayload(f"{name}: larger than {MAX_FILE_BYTES} bytes")
        data = path.read_bytes()
    except OSError as error:
        raise InvalidPayload(f"{name}: unreadable ({type(error).__name__})") from None
    if len(data) > MAX_FILE_BYTES:  # grew between stat and read
        raise InvalidPayload(f"{name}: larger than {MAX_FILE_BYTES} bytes")
    try:
        document = json.loads(
            data.decode("utf-8"),
            object_pairs_hook=_reject_duplicate_keys,
            parse_constant=_reject_constant,
        )
    except InvalidPayload as error:
        raise InvalidPayload(f"{name}: {error}") from None
    except (UnicodeDecodeError, ValueError) as error:
        raise InvalidPayload(f"{name}: not UTF-8 JSON ({type(error).__name__})") from None
    try:
        _no_nulls(document, "")
    except InvalidPayload as error:
        raise InvalidPayload(f"{name}: {error}") from None
    raws = document.get("products") if isinstance(document, dict) else None
    try:
        CuratedFile.model_validate({**document, "products": []} if raws else document)
    except (ValidationError, TypeError) as error:
        detail = _describe(error) if isinstance(error, ValidationError) else "not an object"
        raise InvalidPayload(f"{name}: {detail}") from None
    if not isinstance(raws, list):
        raise InvalidPayload(f"{name}: products: expected a list")
    loaded = []
    for index, raw in enumerate(raws):
        try:
            entry = Entry.model_validate(raw)
        except ValidationError as error:
            raise InvalidPayload(f"{_where(name, index, raw)}: {_describe(error)}") from None
        loaded.append(LoadedEntry(file=name, index=index, entry=entry, raw=raw))
    return loaded


def _check_unique[K](seen: dict[K, LoadedEntry], key: K, item: LoadedEntry, what: str) -> None:
    first = seen.setdefault(key, item)
    if first is not item:
        here = _where(item.file, item.index, item.raw)
        there = _where(first.file, first.index, first.raw)
        raise InvalidPayload(f"{here}: same {what} as {there}")


def load_directory(directory: Path) -> list[LoadedEntry]:
    """Every entry of every `*.json` file in `directory`, validated, in file-name order.

    Raises `InvalidPayload` for the first invalid file or entry, and for an entry ID
    or natural key used twice; `EmptyResult` if there are no entries at all.
    """
    if not directory.is_dir():
        raise EmptyResult(f"no curated sealed directory at {directory}")
    entries: list[LoadedEntry] = []
    for path in sorted(directory.glob("*.json")):
        entries.extend(_load_file(path))
    if not entries:
        raise EmptyResult(f"no curated sealed entries in {directory}")
    seen_ids: dict[str, LoadedEntry] = {}
    seen_keys: dict[tuple[str, ...], LoadedEntry] = {}
    for item in entries:
        _check_unique(seen_ids, item.entry.id, item, "entry ID")
        _check_unique(seen_keys, item.entry.natural_key(), item, "natural key")
    return entries
