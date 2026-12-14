"""Applies matching outcomes to the catalog (ADR-0004, with the Owner's INC-01-05 clarifications).

A link from an entity's authority source also updates its non-key attributes (TD-009,
P02 AC-08; Owner rules of 2026-12-12): name, release date, and rarity (single) or MSRP
(sealed). A missing value never clears a stored one; `updated_at` moves only on a real
change. Any other source never changes them.

The caller owns the transaction: open one with `UnitOfWork.transaction()` and
call `apply_set` / `apply_product` for every record of an import inside it, so a
failure rolls the whole batch back.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime
from enum import StrEnum
from typing import Any

from card_market_tracker.catalog.entities import (
    CandidateProduct,
    CardSet,
    ExternalIdMapping,
    Product,
    SealedProduct,
    Single,
)
from card_market_tracker.catalog.enums import (
    CandidateReason,
    CandidateStatus,
    EntityType,
    ProductLifecycle,
)
from card_market_tracker.catalog.money import Money
from card_market_tracker.catalog.repositories import CatalogRepositories
from card_market_tracker.normalization.matching import (
    Authorities,
    AuthorityScope,
    CreateCanonical,
    LinkExisting,
    MatchOutcome,
    ProductMatchInput,
    SetKey,
    SetMatchInput,
    SingleKey,
    SingleMatchInput,
    ToCandidate,
    match_product,
    match_set,
)


def utc_now() -> datetime:
    return datetime.now(UTC)


def _stored_id(value: int | None) -> int:
    if value is None:
        raise ValueError("a stored entity always has an id")
    return value


@dataclass(frozen=True, kw_only=True)
class SetAttributes:
    name: str
    release_date: date | None = None


@dataclass(frozen=True, kw_only=True)
class SingleAttributes:
    name: str
    rarity: str | None = None
    release_date: date | None = None
    lifecycle: ProductLifecycle = ProductLifecycle.UNKNOWN


@dataclass(frozen=True, kw_only=True)
class SealedAttributes:
    name: str
    exclusivity: str | None = None
    msrp: Money | None = None
    release_date: date | None = None
    lifecycle: ProductLifecycle = ProductLifecycle.UNKNOWN


# ADR-0004 steps 1, 2 and 6; KEY_CONFLICT and PREVIOUSLY_REJECTED come only from matching.
QUEUE_REASONS = frozenset(
    {
        CandidateReason.INCOMPLETE_KEY,
        CandidateReason.AMBIGUOUS,
        CandidateReason.UNSUPPORTED_VALUE,
        CandidateReason.SET_NOT_FOUND,
        CandidateReason.NO_MATCH,
    }
)


class Applied(StrEnum):
    """What applying an outcome did, for the import's per-run counts."""

    LINKED = "LINKED"  # linked to an existing entity (a mapping may have been added)
    CREATED = "CREATED"  # a canonical entity and its mapping were created
    CANDIDATE = "CANDIDATE"  # an OPEN candidate was inserted or refreshed
    REJECTED = "REJECTED"  # a REJECTED candidate stands; only its last_seen_at changed


@dataclass(frozen=True)
class ApplyResult:
    outcome: MatchOutcome
    applied: Applied
    canonical_id: int | None = None  # the set or product the record is linked to
    candidate_id: int | None = None  # the candidate row written or refreshed


class CatalogService:
    def __init__(
        self, authorities: Authorities, *, clock: Callable[[], datetime] = utc_now
    ) -> None:
        self._authorities = authorities
        self._clock = clock

    def apply_set(
        self,
        repos: CatalogRepositories,
        record: SetMatchInput,
        attributes: SetAttributes,
        *,
        update_attributes: bool = True,
    ) -> ApplyResult:
        """Match and apply a set record. Raises `InvalidSetRecord` (the caller rolls back).

        `update_attributes=False` links without updating: for a record that does not name
        the set (TCGdex: every language after the first one of a set).
        """
        outcome = match_set(record, repos=repos, authorities=self._authorities)
        now = self._clock()
        if isinstance(outcome, LinkExisting):
            self._add_mapping(repos, record, outcome, outcome.canonical_id, now)
            if update_attributes and self._authorities.covers(record.source, AuthorityScope.SET):
                self._update_set(repos, outcome.canonical_id, attributes, now)
            return ApplyResult(outcome, Applied.LINKED, outcome.canonical_id)
        key = outcome.key
        if not isinstance(key, SetKey) or key.game.id is None:
            raise TypeError("a set outcome carries a set key with a stored game")
        card_set = repos.sets.add(
            CardSet(
                game_id=key.game.id,
                print_line=key.print_line,
                code=key.code,
                name=attributes.name,
                release_date=attributes.release_date,
                first_seen_at=now,
                first_seen_source=record.source,
            )
        )
        set_id = _stored_id(card_set.id)
        self._add_mapping(repos, record, outcome, set_id, now)
        return ApplyResult(outcome, Applied.CREATED, set_id)

    def apply_product(
        self,
        repos: CatalogRepositories,
        record: ProductMatchInput,
        attributes: SingleAttributes | SealedAttributes,
        ingestion_record: Mapping[str, Any],
    ) -> ApplyResult:
        """Match and apply a single or sealed record.

        - Link: add the mapping if the outcome carries a method.
        - Create: add the product (first seen now, from this source) and its mapping.
        - Either way, an `OPEN` candidate of this `(source, external_id)` becomes
          `LINKED` to the product (clarification 1).
        - Candidate: if the latest candidate is `REJECTED` with the same
          `normalized_key`, only its `last_seen_at` is refreshed; otherwise the `OPEN`
          candidate is updated (`record`, `reason`, `normalized_key`, `last_seen_at`,
          clarification 2) or a new one is inserted.

        `attributes` must match the record's kind; `ingestion_record` is stored as the
        candidate's JSON `record`.
        """
        single = isinstance(record, SingleMatchInput)
        if single != isinstance(attributes, SingleAttributes):
            raise TypeError("attributes do not match the record's kind")
        outcome = match_product(record, repos=repos, authorities=self._authorities)
        now = self._clock()
        if isinstance(outcome, ToCandidate):
            return self._queue(
                repos, record.source, record.external_id, outcome, ingestion_record, now
            )
        if isinstance(outcome, LinkExisting):
            product_id = outcome.canonical_id
            applied = Applied.LINKED
            self._update_product(repos, record.source, product_id, attributes, now)
        else:
            product = repos.products.add(self._new_product(record, outcome, attributes, now))
            product_id = _stored_id(product.id)
            applied = Applied.CREATED
        self._add_mapping(repos, record, outcome, product_id, now)
        candidate = repos.candidates.find_open(record.source, record.external_id)
        if candidate is not None:  # clarification 1
            repos.candidates.update(
                replace(
                    candidate,
                    status=CandidateStatus.LINKED,
                    linked_product_id=product_id,
                    last_seen_at=now,
                )
            )
        return ApplyResult(
            outcome, applied, product_id, None if candidate is None else candidate.id
        )

    @staticmethod
    def _update_set(
        repos: CatalogRepositories, set_id: int, attributes: SetAttributes, now: datetime
    ) -> None:
        stored = repos.sets.get(set_id)
        if stored is None:
            raise ValueError(f"linked set {set_id} does not exist")
        changed = replace(
            stored,
            name=attributes.name,
            release_date=_keep_if_missing(attributes.release_date, stored.release_date),
        )
        if changed != stored:
            repos.sets.update_attributes(replace(changed, updated_at=now))

    def _update_product(
        self,
        repos: CatalogRepositories,
        source: str,
        product_id: int,
        attributes: SingleAttributes | SealedAttributes,
        now: datetime,
    ) -> None:
        stored = repos.products.get(product_id)
        if stored is None:
            raise ValueError(f"linked product {product_id} does not exist")
        scope = AuthorityScope.SINGLE if isinstance(stored, Single) else AuthorityScope.SEALED
        if not self._authorities.covers(source, scope, stored.language):
            return  # ADR-0004: only the entity's authority updates non-key attributes
        release_date = _keep_if_missing(attributes.release_date, stored.release_date)
        changed: Product
        if isinstance(stored, Single):
            if not isinstance(attributes, SingleAttributes):
                raise TypeError("attributes do not match the linked product's kind")
            rarity = _keep_if_missing(attributes.rarity, stored.rarity)
            changed = replace(
                stored, name=attributes.name, release_date=release_date, rarity=rarity
            )
        else:
            if not isinstance(attributes, SealedAttributes):
                raise TypeError("attributes do not match the linked product's kind")
            msrp = _keep_if_missing(attributes.msrp, stored.msrp)
            changed = replace(stored, name=attributes.name, release_date=release_date, msrp=msrp)
        if changed != stored:
            repos.products.update_attributes(replace(changed, updated_at=now))

    @staticmethod
    def _add_mapping(
        repos: CatalogRepositories,
        record: SetMatchInput | ProductMatchInput,
        outcome: LinkExisting | CreateCanonical,
        canonical_id: int,
        now: datetime,
    ) -> None:
        if outcome.method is None or outcome.confidence is None:
            return  # linked through the mapping that already exists
        entity_type = EntityType.SET if isinstance(record, SetMatchInput) else EntityType.PRODUCT
        repos.mappings.add(
            ExternalIdMapping(
                source=record.source,
                external_id=record.external_id,
                entity_type=entity_type,
                canonical_id=canonical_id,
                match_method=outcome.method,
                match_confidence=outcome.confidence,
                created_at=now,
                updated_at=now,
            )
        )

    @staticmethod
    def _new_product(
        record: ProductMatchInput,
        outcome: CreateCanonical,
        attributes: SingleAttributes | SealedAttributes,
        now: datetime,
    ) -> Product:
        key = outcome.key
        if isinstance(key, SetKey) or key.card_set.id is None:
            raise TypeError("a product outcome carries a product key with a stored set")
        common: dict[str, Any] = {
            "set_id": key.card_set.id,
            "language": key.language,
            "name": attributes.name,
            "release_date": attributes.release_date,
            "lifecycle": attributes.lifecycle,
            "first_seen_at": now,
            "first_seen_source": record.source,
        }
        if isinstance(key, SingleKey):
            if not isinstance(attributes, SingleAttributes):
                raise TypeError("attributes do not match the record's kind")
            return Single(
                **common,
                printed_number=key.printed_number,
                variant=key.variant,
                rarity=attributes.rarity,
            )
        if not isinstance(attributes, SealedAttributes):
            raise TypeError("attributes do not match the record's kind")
        return SealedProduct(
            **common,
            product_type=key.product_type,
            region=key.region,
            edition=key.edition,
            exclusivity=attributes.exclusivity,
            msrp=attributes.msrp,
        )

    def queue_candidate(
        self,
        repos: CatalogRepositories,
        *,
        source: str,
        external_id: str,
        reason: CandidateReason,
        ingestion_record: Mapping[str, Any],
    ) -> ApplyResult:
        """Put a record that has no match input (a market record, P02 INC-02-06) in the
        review queue with the same rules as `apply_product`: a `REJECTED` decision
        stands, an `OPEN` candidate is refreshed, otherwise one is inserted. Only the
        reasons a record without a match input can have are accepted."""
        if reason not in QUEUE_REASONS:
            raise ValueError(f"{reason} is not a reason to queue a record directly")
        outcome = ToCandidate(reason)
        return self._queue(repos, source, external_id, outcome, ingestion_record, self._clock())

    def link_open_candidate(
        self, repos: CatalogRepositories, *, source: str, external_id: str, product_id: int
    ) -> int | None:
        """The `OPEN` candidate of this record, if any, becomes `LINKED` (clarification 1)."""
        candidate = repos.candidates.find_open(source, external_id)
        if candidate is None:
            return None
        repos.candidates.update(
            replace(
                candidate,
                status=CandidateStatus.LINKED,
                linked_product_id=product_id,
                last_seen_at=self._clock(),
            )
        )
        return candidate.id

    @staticmethod
    def _queue(
        repos: CatalogRepositories,
        source: str,
        external_id: str,
        outcome: ToCandidate,
        ingestion_record: Mapping[str, Any],
        now: datetime,
    ) -> ApplyResult:
        latest = repos.candidates.find_latest(source, external_id)
        if (
            latest is not None
            and latest.status is CandidateStatus.REJECTED
            and latest.normalized_key == outcome.normalized_key
        ):  # a person's decision stands
            repos.candidates.update(replace(latest, last_seen_at=now))
            return ApplyResult(outcome, Applied.REJECTED, candidate_id=latest.id)
        candidate = repos.candidates.find_open(source, external_id)
        if candidate is not None:  # clarification 2
            repos.candidates.update(
                replace(
                    candidate,
                    record=ingestion_record,
                    reason=outcome.reason,
                    normalized_key=outcome.normalized_key,
                    last_seen_at=now,
                )
            )
            return ApplyResult(outcome, Applied.CANDIDATE, candidate_id=candidate.id)
        added = repos.candidates.add(
            CandidateProduct(
                source=source,
                external_id=external_id,
                record=ingestion_record,
                reason=outcome.reason,
                normalized_key=outcome.normalized_key,
                first_seen_at=now,
                last_seen_at=now,
            )
        )
        return ApplyResult(outcome, Applied.CANDIDATE, candidate_id=added.id)


def _keep_if_missing[T](incoming: T | None, stored: T | None) -> T | None:
    """A missing value is no information: it never clears a stored one."""
    return stored if incoming is None else incoming
