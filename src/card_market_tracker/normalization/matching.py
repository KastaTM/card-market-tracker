"""Matching engine (ADR-0004): exact, deterministic, never forced.

Pure domain logic. It reads the catalog through the repository protocols and never
writes; `normalization.catalog_service` applies the outcome. Nothing here knows a source.

A natural-key field arrives as `Values`: `()` means no value, one item is the
value, several distinct items (after normalization) mean the source could not
decide. Values are the source's raw strings; this module normalizes them.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum
from typing import cast

from card_market_tracker.catalog.entities import (
    CardSet,
    Game,
    Product,
    SealedProduct,
    Single,
    ensure_language_fits,
)
from card_market_tracker.catalog.enums import (
    CandidateReason,
    CandidateStatus,
    EntityType,
    Language,
    MatchMethod,
    PrintLine,
    Region,
    SealedProductType,
    SingleVariant,
)
from card_market_tracker.catalog.identity import (
    EDITION,
    GAME_CODE,
    RESERVED_SET_CODE,
    SET_CODE,
    canonical_number,
    require_pattern,
)
from card_market_tracker.catalog.repositories import CatalogRepositories

Values = tuple[str, ...]

CERTAIN = Decimal("1.000")


class AuthorityScope(StrEnum):
    SET = "SET"
    SINGLE = "SINGLE"
    SEALED = "SEALED"


@dataclass(frozen=True)
class Authority:
    """`source` may create canonical entities of `scope` in `languages` (unused for sets)."""

    source: str
    scope: AuthorityScope
    languages: frozenset[Language] = frozenset()


class Authorities:
    """Which sources are catalog authorities, from `docs/sources/` (ADR-0004)."""

    def __init__(self, entries: Iterable[Authority]) -> None:
        self._entries = frozenset(entries)

    def covers(self, source: str, scope: AuthorityScope, language: Language | None = None) -> bool:
        """`source` is an authority for `scope` (and for `language`, when given)."""
        return any(
            e.source == source
            and e.scope is scope
            and (language is None or language in e.languages)
            for e in self._entries
        )

    def languages(self, scope: AuthorityScope) -> frozenset[Language]:
        """Languages some authority covers for `scope`: the languages enabled for loading."""
        found: set[Language] = set()
        for e in self._entries:
            if e.scope is scope:
                found |= e.languages
        return frozenset(found)


# --- inputs ---------------------------------------------------------------------


@dataclass(frozen=True)
class MappedSet:
    """The record names its set by the source's own set external ID (resolved via mapping)."""

    external_id: str


@dataclass(frozen=True)
class CanonicalSet:
    """The record names a canonical set directly (curated sources only, may be `misc`)."""

    game: str
    print_line: str
    code: str


SetRef = MappedSet | CanonicalSet


@dataclass(frozen=True, kw_only=True)
class SetMatchInput:
    source: str
    external_id: str
    game: Values
    print_line: Values
    code: Values


@dataclass(frozen=True, kw_only=True)
class SingleMatchInput:
    source: str
    external_id: str
    set_ref: SetRef | None
    language: Values
    number: Values  # the printed collector number, as the source gives it
    variant: Values


@dataclass(frozen=True, kw_only=True)
class SealedMatchInput:
    source: str
    external_id: str
    set_ref: SetRef | None
    language: Values
    product_type: Values
    region: Values
    edition: Values


ProductMatchInput = SingleMatchInput | SealedMatchInput


# --- normalized keys --------------------------------------------------------------


@dataclass(frozen=True)
class SetKey:
    game: Game
    print_line: PrintLine
    code: str


@dataclass(frozen=True)
class SingleKey:
    card_set: CardSet
    number: str  # canonical (ADR-0003)
    printed_number: str  # as given, trimmed; the smallest raw value if several normalize alike
    language: Language
    variant: SingleVariant

    @property
    def normalized_key(self) -> str:
        """Canonical text kept on a candidate: `INTERNATIONAL|me06|1|es|REVERSE_HOLO`."""
        s = self.card_set
        return f"{s.print_line}|{s.code}|{self.number}|{self.language}|{self.variant}"


@dataclass(frozen=True)
class SealedKey:
    card_set: CardSet
    product_type: SealedProductType
    language: Language
    region: Region
    edition: str

    @property
    def normalized_key(self) -> str:
        """`INTERNATIONAL|me06|ELITE_TRAINER_BOX|es|GLOBAL|standard`."""
        s = self.card_set
        return (
            f"{s.print_line}|{s.code}|{self.product_type}|{self.language}"
            f"|{self.region}|{self.edition}"
        )


ProductKey = SingleKey | SealedKey


# --- outcomes -----------------------------------------------------------------------


@dataclass(frozen=True)
class LinkExisting:
    """Link to an existing canonical entity.

    `method` and `confidence` describe the mapping to add; both are `None` when the
    link came through an existing `(source, external_id)` mapping (step 3).
    """

    entity_type: EntityType
    canonical_id: int
    method: MatchMethod | None = None
    confidence: Decimal | None = None


@dataclass(frozen=True)
class CreateCanonical:
    """Create the entity with this key and map the record to it (authority only, step 6)."""

    key: SetKey | ProductKey
    method: MatchMethod = MatchMethod.CREATED_FROM_SOURCE
    confidence: Decimal = CERTAIN


@dataclass(frozen=True)
class ToCandidate:
    """Send the record to the review queue.

    `normalized_key` is `None` when the key cannot be built: a field is missing,
    ambiguous or unsupported, or the set is unknown (steps 1 and 2).
    """

    reason: CandidateReason
    normalized_key: str | None = None


MatchOutcome = LinkExisting | CreateCanonical | ToCandidate


class InvalidSetRecord(ValueError):
    """A set record that cannot be applied: the import fails with `INVALID_PAYLOAD`."""


# --- engine -------------------------------------------------------------------------


class _Unusable(Exception):
    def __init__(self, reason: CandidateReason) -> None:
        super().__init__(reason)
        self.reason = reason


# Step 1 reports the first problem in this order, whichever field has it.
_PRIORITY = (
    CandidateReason.INCOMPLETE_KEY,
    CandidateReason.AMBIGUOUS,
    CandidateReason.UNSUPPORTED_VALUE,
)


def _enum_text(value: str) -> str:
    return value.upper().replace("-", "_").replace(" ", "_")


def _slug(pattern: re.Pattern[str]) -> Callable[[str], str]:
    def parse(value: str) -> str:
        slug = value.lower()
        require_pattern("value", slug, pattern)
        return slug

    return parse


def _one[T](values: Values, parse: Callable[[str], T]) -> T:
    """The single value of a field, or `_Unusable` with the step-1 reason."""
    raw = sorted({v.strip() for v in values if v.strip()})
    if not raw:
        raise _Unusable(CandidateReason.INCOMPLETE_KEY)
    parsed: set[T] = set()
    unsupported: set[str] = set()
    for value in raw:
        try:
            parsed.add(parse(value))
        except ValueError:
            unsupported.add(value.upper())
    if len(parsed) + len(unsupported) > 1:
        raise _Unusable(CandidateReason.AMBIGUOUS)
    if unsupported:
        raise _Unusable(CandidateReason.UNSUPPORTED_VALUE)
    return parsed.pop()


def _fields(*thunks: Callable[[], object]) -> list[object]:
    """Evaluate every field, then report the highest-priority problem, if any."""
    values: list[object] = []
    reasons: set[CandidateReason] = set()
    for thunk in thunks:
        try:
            values.append(thunk())
        except _Unusable as problem:
            reasons.add(problem.reason)
    for reason in _PRIORITY:
        if reason in reasons:
            raise _Unusable(reason)
    return values


def _language(value: str, enabled: frozenset[Language]) -> Language:
    language = Language(value.lower())
    if language not in enabled:
        raise ValueError(f"language not enabled: {language}")
    return language


def _checked_ref(ref: SetRef | None) -> SetRef:
    """Step 1 for the set reference: present, and a canonical one well formed."""
    if ref is None:
        raise _Unusable(CandidateReason.INCOMPLETE_KEY)
    if isinstance(ref, MappedSet):
        return MappedSet(_one((ref.external_id,), str))
    return CanonicalSet(
        game=_one((ref.game,), _slug(GAME_CODE)),
        print_line=_one((ref.print_line,), lambda v: PrintLine(_enum_text(v))),
        code=_one((ref.code,), _slug(SET_CODE)),
    )


def _resolve_set(
    record: ProductMatchInput, ref: SetRef, repos: CatalogRepositories, authorities: Authorities
) -> CardSet | None:
    """Step 2. Only a sealed authority (the curated file) may name a canonical set directly."""
    if isinstance(ref, MappedSet):
        mapping = repos.mappings.find(record.source, ref.external_id)
        if mapping is None or mapping.entity_type is not EntityType.SET:
            return None
        return repos.sets.get(mapping.canonical_id)
    if not authorities.covers(record.source, AuthorityScope.SEALED):
        return None
    game = repos.games.get_by_code(ref.game)
    if game is None or game.id is None:
        return None
    return repos.sets.find_by_key(game.id, PrintLine(ref.print_line), ref.code)


def _product_key(
    record: ProductMatchInput, authorities: Authorities, repos: CatalogRepositories
) -> ProductKey:
    """Steps 1 and 2: a complete normalized key, or `_Unusable`."""
    if isinstance(record, SingleMatchInput):
        enabled = authorities.languages(AuthorityScope.SINGLE)
        ref, language, number, variant = _fields(
            lambda: _checked_ref(record.set_ref),
            lambda: _one(record.language, lambda v: _language(v, enabled)),
            lambda: _one(record.number, canonical_number),
            lambda: _one(record.variant, lambda v: SingleVariant(_enum_text(v))),
        )
    else:
        enabled = authorities.languages(AuthorityScope.SEALED)
        ref, language, product_type, region, edition = _fields(
            lambda: _checked_ref(record.set_ref),
            lambda: _one(record.language, lambda v: _language(v, enabled)),
            lambda: _one(record.product_type, lambda v: SealedProductType(_enum_text(v))),
            lambda: _one(record.region, lambda v: Region(_enum_text(v))),
            lambda: _one(record.edition, _slug(EDITION)),
        )
    card_set = _resolve_set(record, cast(SetRef, ref), repos, authorities)
    if card_set is None:
        raise _Unusable(CandidateReason.SET_NOT_FOUND)
    language = cast(Language, language)
    try:
        ensure_language_fits(card_set.print_line, language)
    except ValueError:
        raise _Unusable(CandidateReason.UNSUPPORTED_VALUE) from None
    if isinstance(record, SingleMatchInput):
        # Raw values that normalize to one number: keep the smallest as printed form.
        printed = min(v.strip() for v in record.number if v.strip())
        return SingleKey(
            card_set, cast(str, number), printed, language, cast(SingleVariant, variant)
        )
    return SealedKey(
        card_set,
        cast(SealedProductType, product_type),
        language,
        cast(Region, region),
        cast(str, edition),
    )


def _same_key(product: Product | None, key: ProductKey) -> bool:
    if isinstance(key, SingleKey):
        return isinstance(product, Single) and (
            product.set_id,
            product.number,
            product.language,
            product.variant,
        ) == (key.card_set.id, key.number, key.language, key.variant)
    return isinstance(product, SealedProduct) and (
        product.set_id,
        product.product_type,
        product.language,
        product.region,
        product.edition,
    ) == (key.card_set.id, key.product_type, key.language, key.region, key.edition)


def _find_exact(key: ProductKey, repos: CatalogRepositories) -> Product | None:
    set_id = key.card_set.id
    if set_id is None:
        raise ValueError("a resolved set always has an id")
    if isinstance(key, SingleKey):
        return repos.products.find_single(set_id, key.number, key.language, key.variant)
    return repos.products.find_sealed(
        set_id, key.product_type, key.language, key.region, key.edition
    )


def match_product(
    record: ProductMatchInput, *, repos: CatalogRepositories, authorities: Authorities
) -> MatchOutcome:
    """ADR-0004 steps 1 to 6 for a single or sealed record. Reads only."""
    try:
        key = _product_key(record, authorities, repos)
    except _Unusable as problem:
        return ToCandidate(problem.reason)
    normalized = key.normalized_key
    mapping = repos.mappings.find(record.source, record.external_id)
    if mapping is not None:
        mapped = (
            repos.products.get(mapping.canonical_id)
            if mapping.entity_type is EntityType.PRODUCT
            else None
        )
        if mapped is not None and mapped.id is not None and _same_key(mapped, key):
            return LinkExisting(EntityType.PRODUCT, mapped.id)
        return ToCandidate(CandidateReason.KEY_CONFLICT, normalized)
    latest = repos.candidates.find_latest(record.source, record.external_id)
    if (
        latest is not None
        and latest.status is CandidateStatus.REJECTED
        and latest.normalized_key == normalized
    ):
        return ToCandidate(CandidateReason.PREVIOUSLY_REJECTED, normalized)
    existing = _find_exact(key, repos)
    if existing is not None and existing.id is not None:
        return LinkExisting(EntityType.PRODUCT, existing.id, MatchMethod.EXACT_NATURAL_KEY, CERTAIN)
    scope = AuthorityScope.SINGLE if isinstance(key, SingleKey) else AuthorityScope.SEALED
    if authorities.covers(record.source, scope, key.language):
        return CreateCanonical(key)
    return ToCandidate(CandidateReason.NO_MATCH, normalized)


def _set_key(record: SetMatchInput, repos: CatalogRepositories) -> SetKey:
    try:
        game_code, print_line, code = _fields(
            lambda: _one(record.game, _slug(GAME_CODE)),
            lambda: _one(record.print_line, lambda v: PrintLine(_enum_text(v))),
            lambda: _one(record.code, _slug(SET_CODE)),
        )
    except _Unusable as problem:
        raise InvalidSetRecord(f"set {record.external_id!r}: {problem.reason}") from None
    game_code, print_line, code = str(game_code), PrintLine(str(print_line)), str(code)
    if code == RESERVED_SET_CODE:
        raise InvalidSetRecord(f"set {record.external_id!r}: code {code!r} is reserved")
    game = repos.games.get_by_code(game_code)
    if game is None:
        raise InvalidSetRecord(f"set {record.external_id!r}: unknown game {game_code!r}")
    return SetKey(game, print_line, code)


def match_set(
    record: SetMatchInput, *, repos: CatalogRepositories, authorities: Authorities
) -> LinkExisting | CreateCanonical:
    """ADR-0004 for a set record. Raises `InvalidSetRecord` instead of making a candidate."""
    if not authorities.covers(record.source, AuthorityScope.SET):
        raise InvalidSetRecord(f"{record.source!r} is not an authority for sets")
    key = _set_key(record, repos)
    game_id = key.game.id
    if game_id is None:
        raise ValueError("a stored game always has an id")
    mapping = repos.mappings.find(record.source, record.external_id)
    if mapping is not None:
        mapped = (
            repos.sets.get(mapping.canonical_id) if mapping.entity_type is EntityType.SET else None
        )
        if (
            mapped is None
            or mapped.id is None
            or (mapped.game_id, mapped.print_line, mapped.code)
            != (game_id, key.print_line, key.code)
        ):
            raise InvalidSetRecord(
                f"set {record.external_id!r}: key differs from its mapped set (KEY_CONFLICT)"
            )
        return LinkExisting(EntityType.SET, mapped.id)
    existing = repos.sets.find_by_key(game_id, key.print_line, key.code)
    if existing is not None and existing.id is not None:
        return LinkExisting(EntityType.SET, existing.id, MatchMethod.EXACT_NATURAL_KEY, CERTAIN)
    return CreateCanonical(key)
