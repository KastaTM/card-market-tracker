"""AC-10: `CatalogService` applying matching outcomes through `SqlUnitOfWork`.

Written from ADR-0004 and the INC-01-05 brief (with the Owner's two clarifications).
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from card_market_tracker.catalog.entities import (
    CandidateProduct,
    CardSet,
    ExternalIdMapping,
    SealedProduct,
    Single,
)
from card_market_tracker.catalog.enums import (
    CandidateReason,
    CandidateStatus,
    EntityType,
    Language,
    MatchMethod,
    PrintLine,
    SingleVariant,
)
from card_market_tracker.catalog.repositories import CatalogRepositories
from card_market_tracker.infrastructure.db import engine as db_engine
from card_market_tracker.infrastructure.db import migrate
from card_market_tracker.infrastructure.db.unit_of_work import SqlUnitOfWork
from card_market_tracker.normalization.catalog_service import (
    Applied,
    ApplyResult,
    CatalogService,
    SealedAttributes,
    SetAttributes,
    SingleAttributes,
)
from card_market_tracker.normalization.matching import (
    Authorities,
    Authority,
    AuthorityScope,
    CanonicalSet,
    CreateCanonical,
    InvalidSetRecord,
    LinkExisting,
    MappedSet,
    SealedMatchInput,
    SetMatchInput,
    SingleMatchInput,
    ToCandidate,
)

T0 = datetime(2026, 12, 8, 10, 0, 0, tzinfo=UTC)
T1 = T0 + timedelta(hours=1)
T2 = T0 + timedelta(days=1)
CERTAIN = Decimal("1.000")
TABLES = ("game", "card_set", "product", "external_id_mapping", "candidate_product")

AUTHORITIES = Authorities(
    [
        Authority("tcgdex", AuthorityScope.SET),
        Authority("tcgdex", AuthorityScope.SINGLE, frozenset({Language.EN, Language.ES})),
        Authority("curated-sealed", AuthorityScope.SEALED, frozenset({Language.EN, Language.ES})),
    ]
)


class Clock:
    def __init__(self, now: datetime = T0) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture
def engine(tmp_path: Path) -> Iterator[Engine]:
    engine = db_engine.create_db_engine(tmp_path / "cmt.sqlite3")
    migrate.upgrade(engine)
    yield engine
    engine.dispose()


@pytest.fixture
def uow(engine: Engine) -> SqlUnitOfWork:
    return SqlUnitOfWork(engine)


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def service(clock: Clock) -> CatalogService:
    return CatalogService(AUTHORITIES, clock=clock)


def counts(engine: Engine) -> dict[str, int]:
    with Session(engine) as session:
        return {
            table: int(session.execute(text(f"SELECT COUNT(*) FROM {table}")).scalar_one())
            for table in TABLES
        }


def set_record(code: str = "me06", external_id: str | None = None, **changes: Any) -> SetMatchInput:
    values: dict[str, Any] = {
        "source": "tcgdex",
        "external_id": external_id or f"set:{code}",
        "game": ("pokemon",),
        "print_line": ("INTERNATIONAL",),
        "code": (code,),
    }
    return SetMatchInput(**(values | changes))


def single(**changes: Any) -> SingleMatchInput:
    values: dict[str, Any] = {
        "source": "tcgdex",
        "external_id": "card:me06-001:es:normal",
        "set_ref": MappedSet("set:me06"),
        "language": ("es",),
        "number": ("001/165",),
        "variant": ("NORMAL",),
    }
    return SingleMatchInput(**(values | changes))


def sealed(**changes: Any) -> SealedMatchInput:
    values: dict[str, Any] = {
        "source": "curated-sealed",
        "external_id": "etb-me06-es",
        "set_ref": CanonicalSet("pokemon", "INTERNATIONAL", "me06"),
        "language": ("es",),
        "product_type": ("ELITE_TRAINER_BOX",),
        "region": ("GLOBAL",),
        "edition": ("standard",),
    }
    return SealedMatchInput(**(values | changes))


SET_ATTRS = SetAttributes(name="Mega Evolution 6", release_date=date(2026, 11, 1))
SINGLE_ATTRS = SingleAttributes(name="Bulbasaur", rarity="Common")
SEALED_ATTRS = SealedAttributes(name="Elite Trainer Box")
RAW: dict[str, Any] = {"name": "Bulbasaur", "number": "001/165"}


def import_set(uow: SqlUnitOfWork, service: CatalogService, code: str = "me06") -> ApplyResult:
    with uow.transaction() as repos:
        return service.apply_set(repos, set_record(code), SET_ATTRS)


def apply(
    uow: SqlUnitOfWork,
    service: CatalogService,
    record: SingleMatchInput | SealedMatchInput,
    raw: dict[str, Any] | None = None,
) -> ApplyResult:
    attrs = SEALED_ATTRS if isinstance(record, SealedMatchInput) else SINGLE_ATTRS
    with uow.transaction() as repos:
        return service.apply_product(repos, record, attrs, RAW if raw is None else raw)


def read(uow: SqlUnitOfWork, fn: Any) -> Any:
    with uow.transaction() as repos:
        return fn(repos)


def candidate_of(
    uow: SqlUnitOfWork, source: str = "tcgdex", external_id: str = "card:me06-001:es:normal"
) -> CandidateProduct:
    found = read(uow, lambda r: r.candidates.find_latest(source, external_id))
    assert found is not None
    assert isinstance(found, CandidateProduct)
    return found


def seed_non_authority_set_mapping(uow: SqlUnitOfWork, service: CatalogService) -> int:
    """Import me06 and map the set for `shop-x`; return the set ID."""
    result = import_set(uow, service)
    assert result.canonical_id is not None
    with uow.transaction() as repos:
        repos.mappings.add(
            ExternalIdMapping(
                source="shop-x",
                external_id="set:me06",
                entity_type=EntityType.SET,
                canonical_id=result.canonical_id,
                match_method=MatchMethod.MANUAL,
                match_confidence=CERTAIN,
                created_at=T0,
                updated_at=T0,
            )
        )
    return result.canonical_id


# -- sets ---------------------------------------------------------------------------------


def test_set_is_created_with_mapping(uow: SqlUnitOfWork, service: CatalogService) -> None:
    result = import_set(uow, service)
    assert result.applied is Applied.CREATED
    assert isinstance(result.outcome, CreateCanonical)
    assert result.canonical_id is not None
    assert result.candidate_id is None

    def fetch(repos: CatalogRepositories) -> tuple[CardSet | None, ExternalIdMapping | None]:
        return repos.sets.get(result.canonical_id or 0), repos.mappings.find("tcgdex", "set:me06")

    card_set, mapping = read(uow, fetch)
    assert card_set is not None
    assert (card_set.print_line, card_set.code) == (PrintLine.INTERNATIONAL, "me06")
    assert card_set.name == "Mega Evolution 6" and card_set.release_date == date(2026, 11, 1)
    assert card_set.first_seen_source == "tcgdex" and card_set.first_seen_at == T0
    assert mapping is not None
    assert mapping.entity_type is EntityType.SET and mapping.canonical_id == result.canonical_id
    assert mapping.match_method is MatchMethod.CREATED_FROM_SOURCE
    assert mapping.match_confidence == CERTAIN


def test_set_reapply_links_and_writes_nothing(
    uow: SqlUnitOfWork, service: CatalogService, engine: Engine, clock: Clock
) -> None:
    first = import_set(uow, service)
    before = counts(engine)
    clock.now = T2
    second = import_set(uow, service)
    assert second.applied is Applied.LINKED
    assert second.canonical_id == first.canonical_id
    assert isinstance(second.outcome, LinkExisting) and second.outcome.method is None
    assert counts(engine) == before
    mapping = read(uow, lambda r: r.mappings.find("tcgdex", "set:me06"))
    assert mapping.updated_at == T0  # `updated_at` changes only when content changes


def test_set_exact_key_links_and_adds_mapping(
    uow: SqlUnitOfWork, service: CatalogService, engine: Engine
) -> None:
    first = import_set(uow, service)
    with uow.transaction() as repos:
        result = service.apply_set(repos, set_record("me06", external_id="set:renamed"), SET_ATTRS)
    assert result.applied is Applied.LINKED and result.canonical_id == first.canonical_id
    mapping = read(uow, lambda r: r.mappings.find("tcgdex", "set:renamed"))
    assert mapping.match_method is MatchMethod.EXACT_NATURAL_KEY
    assert mapping.match_confidence == CERTAIN
    assert counts(engine)["card_set"] == 3  # two `misc` sets and me06


def test_invalid_set_record_propagates_and_writes_nothing(
    uow: SqlUnitOfWork, service: CatalogService, engine: Engine
) -> None:
    before = counts(engine)
    with pytest.raises(InvalidSetRecord), uow.transaction() as repos:
        service.apply_set(repos, set_record("me06"), SET_ATTRS)  # would be created
        service.apply_set(repos, set_record("misc"), SET_ATTRS)  # reserved: invalid
    assert counts(engine) == before


# -- products: create, link, idempotency -----------------------------------------------------


def test_single_is_created_with_mapping(
    uow: SqlUnitOfWork, service: CatalogService, clock: Clock
) -> None:
    import_set(uow, service)
    clock.now = T1
    result = apply(uow, service, single())
    assert result.applied is Applied.CREATED
    assert isinstance(result.outcome, CreateCanonical) and result.canonical_id is not None

    product = read(uow, lambda r: r.products.get(result.canonical_id))
    assert isinstance(product, Single)
    assert product.number == "1" and product.printed_number in ("001", "001/165")
    assert product.language is Language.ES and product.variant is SingleVariant.NORMAL
    assert product.name == "Bulbasaur" and product.rarity == "Common"
    assert product.first_seen_source == "tcgdex" and product.first_seen_at == T1
    mapping = read(uow, lambda r: r.mappings.find("tcgdex", "card:me06-001:es:normal"))
    assert mapping.entity_type is EntityType.PRODUCT
    assert mapping.canonical_id == result.canonical_id
    assert mapping.match_method is MatchMethod.CREATED_FROM_SOURCE
    assert mapping.match_confidence == Decimal("1.000")


def test_sealed_is_created_through_canonical_set(
    uow: SqlUnitOfWork, service: CatalogService, clock: Clock
) -> None:
    import_set(uow, service)
    clock.now = T1
    result = apply(uow, service, sealed())
    assert result.applied is Applied.CREATED and result.canonical_id is not None
    product = read(uow, lambda r: r.products.get(result.canonical_id))
    assert isinstance(product, SealedProduct)
    assert product.name == "Elite Trainer Box"
    assert product.first_seen_source == "curated-sealed" and product.first_seen_at == T1
    mapping = read(uow, lambda r: r.mappings.find("curated-sealed", "etb-me06-es"))
    assert mapping.match_method is MatchMethod.CREATED_FROM_SOURCE


def test_sealed_in_misc_set(uow: SqlUnitOfWork, service: CatalogService) -> None:
    result = apply(uow, service, sealed(set_ref=CanonicalSet("pokemon", "INTERNATIONAL", "misc")))
    assert result.applied is Applied.CREATED


def test_exact_key_links_with_new_mapping(
    uow: SqlUnitOfWork, service: CatalogService, engine: Engine
) -> None:
    import_set(uow, service)
    created = apply(uow, service, single())
    before = counts(engine)
    renamed = apply(uow, service, single(external_id="card:renamed"))
    assert renamed.applied is Applied.LINKED and renamed.canonical_id == created.canonical_id
    mapping = read(uow, lambda r: r.mappings.find("tcgdex", "card:renamed"))
    assert mapping.match_method is MatchMethod.EXACT_NATURAL_KEY
    assert mapping.match_confidence == CERTAIN
    after = counts(engine)
    assert after["external_id_mapping"] == before["external_id_mapping"] + 1
    assert after["product"] == before["product"]
    # The old mapping stays.
    assert read(uow, lambda r: r.mappings.find("tcgdex", "card:me06-001:es:normal")) is not None


def test_reapply_links_through_mapping_and_writes_nothing(
    uow: SqlUnitOfWork, service: CatalogService, engine: Engine, clock: Clock
) -> None:
    import_set(uow, service)
    created = apply(uow, service, single())
    mapping_before = read(uow, lambda r: r.mappings.find("tcgdex", "card:me06-001:es:normal"))
    before = counts(engine)
    clock.now = T2
    again = apply(uow, service, single())
    assert again.applied is Applied.LINKED and again.canonical_id == created.canonical_id
    assert counts(engine) == before
    mapping_after = read(uow, lambda r: r.mappings.find("tcgdex", "card:me06-001:es:normal"))
    assert mapping_after == mapping_before


def test_import_batch_twice_creates_no_new_rows(
    uow: SqlUnitOfWork, service: CatalogService, engine: Engine, clock: Clock
) -> None:
    def batch() -> list[ApplyResult]:
        results: list[ApplyResult] = []
        with uow.transaction() as repos:
            results.append(service.apply_set(repos, set_record("me06"), SET_ATTRS))
            results.append(service.apply_set(repos, set_record("me07"), SET_ATTRS))
            for number in ("001", "002"):
                results.append(
                    service.apply_product(
                        repos,
                        single(external_id=f"card:{number}", number=(number,)),
                        SINGLE_ATTRS,
                        RAW,
                    )
                )
            results.append(
                service.apply_product(
                    repos,
                    single(external_id="orphan", set_ref=MappedSet("set:zzz")),
                    SINGLE_ATTRS,
                    RAW,
                )
            )
            results.append(
                service.apply_product(
                    repos, single(external_id="noop", number=()), SINGLE_ATTRS, RAW
                )
            )
            results.append(service.apply_product(repos, sealed(), SEALED_ATTRS, RAW))
        return results

    first = batch()
    assert [r.applied for r in first] == [
        Applied.CREATED,
        Applied.CREATED,
        Applied.CREATED,
        Applied.CREATED,
        Applied.CANDIDATE,
        Applied.CANDIDATE,
        Applied.CREATED,
    ]
    snapshot = counts(engine)
    clock.now = T2
    second = batch()
    assert counts(engine) == snapshot
    assert [r.applied for r in second] == [
        Applied.LINKED,
        Applied.LINKED,
        Applied.LINKED,
        Applied.LINKED,
        Applied.CANDIDATE,
        Applied.CANDIDATE,
        Applied.LINKED,
    ]
    assert [r.canonical_id for r in second] == [r.canonical_id for r in first]
    assert [r.candidate_id for r in second] == [r.candidate_id for r in first]


def test_rollback_on_exception_leaves_no_rows(
    uow: SqlUnitOfWork, service: CatalogService, engine: Engine
) -> None:
    before = counts(engine)
    with pytest.raises(RuntimeError, match="boom"), uow.transaction() as repos:
        service.apply_set(repos, set_record("me06"), SET_ATTRS)
        service.apply_product(repos, single(), SINGLE_ATTRS, RAW)
        service.apply_product(repos, single(external_id="x", number=()), SINGLE_ATTRS, RAW)
        raise RuntimeError("boom")
    assert counts(engine) == before


# -- candidates -------------------------------------------------------------------------------


def test_candidate_is_inserted_with_details(
    uow: SqlUnitOfWork, service: CatalogService, engine: Engine, clock: Clock
) -> None:
    seed_non_authority_set_mapping(uow, service)
    clock.now = T1
    record = single(source="shop-x", external_id="shop:1")
    result = apply(uow, service, record, {"title": "Bulbasaur 001"})
    assert result.applied is Applied.CANDIDATE and result.canonical_id is None
    assert isinstance(result.outcome, ToCandidate)
    assert result.outcome.reason is CandidateReason.NO_MATCH
    assert result.candidate_id is not None
    stored = candidate_of(uow, "shop-x", "shop:1")
    assert stored.id == result.candidate_id
    assert stored.status is CandidateStatus.OPEN and stored.linked_product_id is None
    assert stored.reason is CandidateReason.NO_MATCH
    assert stored.normalized_key == "INTERNATIONAL|me06|1|es|NORMAL"
    assert dict(stored.record) == {"title": "Bulbasaur 001"}
    assert stored.first_seen_at == T1 and stored.last_seen_at == T1
    assert counts(engine)["product"] == 0


def test_candidate_with_no_key(uow: SqlUnitOfWork, service: CatalogService) -> None:
    result = apply(uow, service, single(number=()))
    assert result.applied is Applied.CANDIDATE
    stored = candidate_of(uow)
    assert stored.reason is CandidateReason.INCOMPLETE_KEY and stored.normalized_key is None


def test_candidate_is_refreshed_not_duplicated(
    uow: SqlUnitOfWork, service: CatalogService, engine: Engine, clock: Clock
) -> None:
    clock.now = T0
    first = apply(uow, service, single(set_ref=MappedSet("set:unknown")), {"v": 1})
    assert first.applied is Applied.CANDIDATE
    before = candidate_of(uow)
    assert before.reason is CandidateReason.SET_NOT_FOUND and before.normalized_key is None
    rows = counts(engine)["candidate_product"]

    # Same input later: same row, newer last_seen_at.
    clock.now = T1
    again = apply(uow, service, single(set_ref=MappedSet("set:unknown")), {"v": 1})
    assert again.applied is Applied.CANDIDATE and again.candidate_id == first.candidate_id
    refreshed = candidate_of(uow)
    assert refreshed.first_seen_at == T0 and refreshed.last_seen_at == T1
    assert counts(engine)["candidate_product"] == rows

    # Different content and reason (clarification 2): record, reason, key, last_seen_at.
    clock.now = T2
    changed = apply(uow, service, single(number=()), {"v": 2})
    assert changed.candidate_id == first.candidate_id
    updated = candidate_of(uow)
    assert dict(updated.record) == {"v": 2}
    assert updated.reason is CandidateReason.INCOMPLETE_KEY
    assert updated.normalized_key is None
    assert updated.first_seen_at == T0 and updated.last_seen_at == T2
    assert updated.status is CandidateStatus.OPEN
    assert counts(engine)["candidate_product"] == rows


def test_open_candidate_key_is_refreshed(
    uow: SqlUnitOfWork, service: CatalogService, engine: Engine, clock: Clock
) -> None:
    seed_non_authority_set_mapping(uow, service)
    first = apply(uow, service, single(source="shop-x", external_id="s", number=("1",)))
    assert candidate_of(uow, "shop-x", "s").normalized_key == "INTERNATIONAL|me06|1|es|NORMAL"
    clock.now = T1
    second = apply(uow, service, single(source="shop-x", external_id="s", number=("2",)))
    assert second.candidate_id == first.candidate_id
    assert candidate_of(uow, "shop-x", "s").normalized_key == "INTERNATIONAL|me06|2|es|NORMAL"


def _reject(uow: SqlUnitOfWork, source: str, external_id: str) -> None:
    candidate = candidate_of(uow, source, external_id)
    from dataclasses import replace

    with uow.transaction() as repos:
        repos.candidates.update(replace(candidate, status=CandidateStatus.REJECTED))


def test_rejected_candidate_only_refreshes_last_seen(
    uow: SqlUnitOfWork, service: CatalogService, engine: Engine, clock: Clock
) -> None:
    seed_non_authority_set_mapping(uow, service)
    record = single(source="shop-x", external_id="s")
    apply(uow, service, record, {"v": 1})
    _reject(uow, "shop-x", "s")
    before = candidate_of(uow, "shop-x", "s")
    rows = counts(engine)

    clock.now = T2
    result = apply(uow, service, record, {"v": 99})
    assert result.applied is Applied.REJECTED
    assert result.candidate_id == before.id
    after = candidate_of(uow, "shop-x", "s")
    assert after.status is CandidateStatus.REJECTED
    assert after.last_seen_at == T2
    assert after.reason is before.reason and after.record == before.record
    assert after.normalized_key == before.normalized_key
    assert counts(engine) == rows
    assert read(uow, lambda r: r.candidates.find_open("shop-x", "s")) is None


def test_rejected_candidate_blocks_creation_by_authority(
    uow: SqlUnitOfWork, service: CatalogService, engine: Engine, clock: Clock
) -> None:
    import_set(uow, service)
    # An incomplete record is rejected by a person; the same (empty) key arrives again.
    apply(uow, service, single(number=()))
    _reject(uow, "tcgdex", "card:me06-001:es:normal")
    rows = counts(engine)
    clock.now = T2
    result = apply(uow, service, single(number=()))
    assert result.applied is Applied.REJECTED  # both keys NULL count as the same key
    assert counts(engine) == rows
    assert candidate_of(uow).last_seen_at == T2


def test_rejected_then_exact_match_does_not_override(
    uow: SqlUnitOfWork, service: CatalogService, engine: Engine
) -> None:
    import_set(uow, service)
    with uow.transaction() as repos:  # a person rejected this exact key earlier
        repos.candidates.add(
            CandidateProduct(
                source="tcgdex",
                external_id="card:me06-001:es:normal",
                record={},
                reason=CandidateReason.NO_MATCH,
                first_seen_at=T0,
                last_seen_at=T0,
                normalized_key="INTERNATIONAL|me06|1|es|NORMAL",
                status=CandidateStatus.REJECTED,
            )
        )
    rows = counts(engine)
    result = apply(uow, service, single())
    assert result.applied is Applied.REJECTED
    assert isinstance(result.outcome, ToCandidate)
    assert result.outcome.reason is CandidateReason.PREVIOUSLY_REJECTED
    assert counts(engine) == rows


def test_changed_key_after_rejection_creates_new_open_candidate(
    uow: SqlUnitOfWork, service: CatalogService, engine: Engine, clock: Clock
) -> None:
    seed_non_authority_set_mapping(uow, service)
    first = apply(uow, service, single(source="shop-x", external_id="s", number=("1",)))
    _reject(uow, "shop-x", "s")
    rows = counts(engine)["candidate_product"]
    clock.now = T2
    result = apply(uow, service, single(source="shop-x", external_id="s", number=("2",)))
    assert result.applied is Applied.CANDIDATE
    assert result.candidate_id is not None and result.candidate_id != first.candidate_id
    assert counts(engine)["candidate_product"] == rows + 1
    opened = read(uow, lambda r: r.candidates.find_open("shop-x", "s"))
    assert opened is not None and opened.normalized_key == "INTERNATIONAL|me06|2|es|NORMAL"
    old = read(uow, lambda r: r.candidates.get(first.candidate_id))
    assert old.status is CandidateStatus.REJECTED


# -- OPEN candidate becomes LINKED --------------------------------------------------------------


def test_open_candidate_is_linked_when_its_set_is_imported(
    uow: SqlUnitOfWork, service: CatalogService, engine: Engine, clock: Clock
) -> None:
    first = apply(uow, service, single())
    assert first.applied is Applied.CANDIDATE
    assert candidate_of(uow).reason is CandidateReason.SET_NOT_FOUND

    import_set(uow, service)  # the set arrives later
    clock.now = T1
    created = apply(uow, service, single())
    assert created.applied is Applied.CREATED and created.canonical_id is not None
    linked = candidate_of(uow)
    assert linked.id == first.candidate_id
    assert linked.status is CandidateStatus.LINKED
    assert linked.linked_product_id == created.canonical_id
    assert read(uow, lambda r: r.candidates.find_open("tcgdex", linked.external_id)) is None

    # A further run is a plain link and writes nothing.
    rows = counts(engine)
    clock.now = T2
    third = apply(uow, service, single())
    assert third.applied is Applied.LINKED
    assert counts(engine) == rows
    assert candidate_of(uow) == linked


def test_open_candidate_is_linked_by_exact_key(uow: SqlUnitOfWork, service: CatalogService) -> None:
    seed_non_authority_set_mapping(uow, service)
    shop = single(source="shop-x", external_id="shop:1")
    candidate = apply(uow, service, shop)  # no product yet: NO_MATCH
    assert candidate.applied is Applied.CANDIDATE
    created = apply(uow, service, single())  # the authority creates it
    assert created.applied is Applied.CREATED
    linked = apply(uow, service, shop)  # now an exact key match
    assert linked.applied is Applied.LINKED and linked.canonical_id == created.canonical_id
    stored = candidate_of(uow, "shop-x", "shop:1")
    assert stored.id == candidate.candidate_id
    assert stored.status is CandidateStatus.LINKED
    assert stored.linked_product_id == created.canonical_id
    mapping = read(uow, lambda r: r.mappings.find("shop-x", "shop:1"))
    assert mapping.match_method is MatchMethod.EXACT_NATURAL_KEY


def test_key_conflict_corrected_links_candidate_through_mapping(
    uow: SqlUnitOfWork, service: CatalogService, engine: Engine, clock: Clock
) -> None:
    import_set(uow, service)
    created = apply(uow, service, single())
    mapping_before = read(uow, lambda r: r.mappings.find("tcgdex", "card:me06-001:es:normal"))

    clock.now = T1
    conflict = apply(uow, service, single(number=("002",)))  # renumbered by the source
    assert conflict.applied is Applied.CANDIDATE
    assert isinstance(conflict.outcome, ToCandidate)
    assert conflict.outcome.reason is CandidateReason.KEY_CONFLICT
    assert candidate_of(uow).status is CandidateStatus.OPEN
    assert read(uow, lambda r: r.mappings.find("tcgdex", "card:me06-001:es:normal")) == (
        mapping_before
    )

    clock.now = T2
    corrected = apply(uow, service, single())  # the source fixed its data
    assert corrected.applied is Applied.LINKED
    assert corrected.canonical_id == created.canonical_id
    assert isinstance(corrected.outcome, LinkExisting) and corrected.outcome.method is None
    stored = candidate_of(uow)
    assert stored.id == conflict.candidate_id
    assert stored.status is CandidateStatus.LINKED
    assert stored.linked_product_id == created.canonical_id
    assert read(uow, lambda r: r.mappings.find("tcgdex", "card:me06-001:es:normal")) == (
        mapping_before
    )

    rows = counts(engine)
    again = apply(uow, service, single())
    assert again.applied is Applied.LINKED
    assert counts(engine) == rows
    assert candidate_of(uow) == stored
