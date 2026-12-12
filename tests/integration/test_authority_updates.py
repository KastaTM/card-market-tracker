"""AC-08: only the authority source updates non-key attributes of an existing entity.

Written from ADR-0004 ("Non-key attributes ... may be updated only by the authority source for
that entity") and the INC-02-04 rules approved by the Owner.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Engine

from card_market_tracker.catalog.entities import (
    CardSet,
    ExternalIdMapping,
    SealedProduct,
    Single,
)
from card_market_tracker.catalog.enums import (
    CandidateReason,
    EntityType,
    Language,
    MatchMethod,
    ProductLifecycle,
    SealedProductType,
    SingleVariant,
)
from card_market_tracker.catalog.money import Money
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
    InvalidSetRecord,
    MappedSet,
    SealedMatchInput,
    SetMatchInput,
    SingleMatchInput,
    ToCandidate,
)

T0 = datetime(2026, 12, 8, 10, 0, 0, tzinfo=UTC)
T1 = T0 + timedelta(hours=1)
T2 = T0 + timedelta(days=1)
RAW: dict[str, Any] = {"name": "x"}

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


def set_record(source: str = "tcgdex", external_id: str = "set:me06") -> SetMatchInput:
    return SetMatchInput(
        source=source,
        external_id=external_id,
        game=("pokemon",),
        print_line=("INTERNATIONAL",),
        code=("me06",),
    )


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


def eur(amount: str) -> Money:
    return Money(Decimal(amount), "EUR")


SET_V1 = SetAttributes(name="Mega Evolution 6", release_date=date(2026, 11, 1))
SINGLE_V1 = SingleAttributes(name="Bulbasaur", rarity="Common", release_date=date(2026, 11, 1))
SEALED_V1 = SealedAttributes(
    name="Elite Trainer Box",
    msrp=eur("49.99"),
    release_date=date(2026, 11, 1),
    exclusivity="none",
    lifecycle=ProductLifecycle.RELEASED,
)


def apply_set(
    uow: SqlUnitOfWork,
    service: CatalogService,
    attrs: SetAttributes,
    record: SetMatchInput | None = None,
    **kwargs: Any,
) -> ApplyResult:
    with uow.transaction() as repos:
        return service.apply_set(repos, record or set_record(), attrs, **kwargs)


def apply_product(
    uow: SqlUnitOfWork,
    service: CatalogService,
    record: SingleMatchInput | SealedMatchInput,
    attrs: SingleAttributes | SealedAttributes,
) -> ApplyResult:
    with uow.transaction() as repos:
        return service.apply_product(repos, record, attrs, RAW)


def get_set(uow: SqlUnitOfWork, set_id: int) -> CardSet:
    with uow.transaction() as repos:
        found = repos.sets.get(set_id)
    assert found is not None
    return found


def get_single(uow: SqlUnitOfWork, product_id: int) -> Single:
    with uow.transaction() as repos:
        found = repos.products.get(product_id)
    assert isinstance(found, Single)
    return found


def get_sealed(uow: SqlUnitOfWork, product_id: int) -> SealedProduct:
    with uow.transaction() as repos:
        found = repos.products.get(product_id)
    assert isinstance(found, SealedProduct)
    return found


def new_set(uow: SqlUnitOfWork, service: CatalogService) -> int:
    result = apply_set(uow, service, SET_V1)
    assert result.applied is Applied.CREATED and result.canonical_id is not None
    return result.canonical_id


def new_single(uow: SqlUnitOfWork, service: CatalogService) -> int:
    new_set(uow, service)
    result = apply_product(uow, service, single(), SINGLE_V1)
    assert result.applied is Applied.CREATED and result.canonical_id is not None
    return result.canonical_id


def new_sealed(uow: SqlUnitOfWork, service: CatalogService) -> int:
    new_set(uow, service)
    result = apply_product(uow, service, sealed(), SEALED_V1)
    assert result.applied is Applied.CREATED and result.canonical_id is not None
    return result.canonical_id


def add_mapping(
    uow: SqlUnitOfWork, source: str, external_id: str, entity_type: EntityType, canonical_id: int
) -> None:
    with uow.transaction() as repos:
        repos.mappings.add(
            ExternalIdMapping(
                source=source,
                external_id=external_id,
                entity_type=entity_type,
                canonical_id=canonical_id,
                match_method=MatchMethod.MANUAL,
                match_confidence=Decimal("1.000"),
                created_at=T0,
                updated_at=T0,
            )
        )


# -- creation ---------------------------------------------------------------------------------


def test_new_entities_have_updated_at_equal_to_first_seen_at(
    uow: SqlUnitOfWork, service: CatalogService
) -> None:
    set_id = new_set(uow, service)
    single_id = apply_product(uow, service, single(), SINGLE_V1).canonical_id
    sealed_id = apply_product(uow, service, sealed(), SEALED_V1).canonical_id
    assert single_id is not None and sealed_id is not None
    for entity in (get_set(uow, set_id), get_single(uow, single_id), get_sealed(uow, sealed_id)):
        assert entity.first_seen_at == T0
        assert entity.updated_at == T0


# -- authority updates ------------------------------------------------------------------------


@pytest.mark.parametrize("kind", ["set", "single", "sealed"])
def test_authority_updates_non_key_attributes(
    kind: str, uow: SqlUnitOfWork, service: CatalogService, clock: Clock
) -> None:
    if kind == "set":
        set_id = new_set(uow, service)
        before = get_set(uow, set_id)
        clock.now = T1
        result = apply_set(
            uow,
            service,
            SetAttributes(name="Mega Evolution 6 (EN)", release_date=date(2026, 12, 1)),
        )
        assert result.applied is Applied.LINKED and result.canonical_id == set_id
        after = get_set(uow, set_id)
        assert after.name == "Mega Evolution 6 (EN)"
        assert after.release_date == date(2026, 12, 1)
        assert after.updated_at == T1
        # Natural key and provenance never change.
        assert (after.game_id, after.print_line, after.code) == (
            before.game_id,
            before.print_line,
            before.code,
        )
        assert after.first_seen_at == T0 and after.first_seen_source == "tcgdex"
    elif kind == "single":
        product_id = new_single(uow, service)
        before = get_single(uow, product_id)
        clock.now = T1
        attrs = SingleAttributes(
            name="Bulbasaur (new)", rarity="Rare", release_date=date(2026, 12, 1)
        )
        result = apply_product(uow, service, single(), attrs)
        assert result.applied is Applied.LINKED and result.canonical_id == product_id
        after = get_single(uow, product_id)
        assert after.name == "Bulbasaur (new)"
        assert after.rarity == "Rare"
        assert after.release_date == date(2026, 12, 1)
        assert after.updated_at == T1
        assert (after.set_id, after.language, after.number, after.variant) == (
            before.set_id,
            before.language,
            before.number,
            before.variant,
        )
        assert after.first_seen_at == T0
    else:
        product_id = new_sealed(uow, service)
        before = get_sealed(uow, product_id)
        clock.now = T1
        attrs = SealedAttributes(
            name="Elite Trainer Box (new)",
            msrp=eur("54.99"),
            release_date=date(2026, 12, 1),
            exclusivity="pokemon-center",  # must be ignored
            lifecycle=ProductLifecycle.DISCONTINUED,  # must be ignored
        )
        result = apply_product(uow, service, sealed(), attrs)
        assert result.applied is Applied.LINKED and result.canonical_id == product_id
        after = get_sealed(uow, product_id)
        assert after.name == "Elite Trainer Box (new)"
        assert after.msrp == eur("54.99")
        assert after.release_date == date(2026, 12, 1)
        assert after.updated_at == T1
        # Exclusivity and lifecycle are never updated.
        assert after.exclusivity == before.exclusivity == "none"
        assert after.lifecycle is before.lifecycle is ProductLifecycle.RELEASED
        assert (after.set_id, after.language, after.product_type) == (
            before.set_id,
            before.language,
            before.product_type,
        )


def test_single_lifecycle_is_never_updated(
    uow: SqlUnitOfWork, service: CatalogService, clock: Clock
) -> None:
    new_set(uow, service)
    created = apply_product(
        uow, service, single(), replace(SINGLE_V1, lifecycle=ProductLifecycle.RELEASED)
    )
    assert created.canonical_id is not None
    clock.now = T1
    apply_product(
        uow, service, single(), replace(SINGLE_V1, lifecycle=ProductLifecycle.DISCONTINUED)
    )
    after = get_single(uow, created.canonical_id)
    assert after.lifecycle is ProductLifecycle.RELEASED
    assert after.updated_at == T0  # nothing real changed


def test_update_via_exact_natural_key_link(
    uow: SqlUnitOfWork, service: CatalogService, clock: Clock
) -> None:
    product_id = new_single(uow, service)
    clock.now = T1
    result = apply_product(
        uow,
        service,
        single(external_id="card:renamed"),  # no mapping yet: links by exact key
        replace(SINGLE_V1, name="Bulbasaur v2"),
    )
    assert result.applied is Applied.LINKED and result.canonical_id == product_id
    after = get_single(uow, product_id)
    assert after.name == "Bulbasaur v2" and after.updated_at == T1


# -- non-authority sources --------------------------------------------------------------------


def test_non_authority_never_updates(
    uow: SqlUnitOfWork, service: CatalogService, clock: Clock
) -> None:
    set_id = new_set(uow, service)
    single_id = apply_product(uow, service, single(), SINGLE_V1).canonical_id
    sealed_id = apply_product(uow, service, sealed(), SEALED_V1).canonical_id
    assert single_id is not None and sealed_id is not None
    add_mapping(uow, "retailer-x", "set:me06", EntityType.SET, set_id)
    add_mapping(uow, "retailer-x", "single-1", EntityType.PRODUCT, single_id)
    add_mapping(uow, "retailer-x", "sealed-1", EntityType.PRODUCT, sealed_id)
    set_before = get_set(uow, set_id)
    single_before = get_single(uow, single_id)
    sealed_before = get_sealed(uow, sealed_id)

    clock.now = T2
    # A non-authority cannot even reach a set: it is refused and nothing is written.
    with pytest.raises(InvalidSetRecord):
        apply_set(
            uow,
            service,
            SetAttributes(name="Hijacked", release_date=date(2030, 1, 1)),
            set_record("retailer-x", "set:me06"),
        )
    single_result = apply_product(
        uow,
        service,
        single(source="retailer-x", external_id="single-1"),
        SingleAttributes(name="Hijacked", rarity="Secret", release_date=date(2030, 1, 1)),
    )
    sealed_result = apply_product(
        uow,
        service,
        sealed(source="retailer-x", external_id="sealed-1", set_ref=MappedSet("set:me06")),
        SealedAttributes(name="Hijacked", msrp=eur("1.00"), release_date=date(2030, 1, 1)),
    )
    # Exact natural key link from a non-authority (no mapping for this external ID).
    exact_result = apply_product(
        uow,
        service,
        single(source="retailer-x", external_id="single-other"),
        SingleAttributes(name="Hijacked 2", rarity="Secret"),
    )

    assert single_result.applied is Applied.LINKED and single_result.canonical_id == single_id
    assert sealed_result.applied is Applied.LINKED and sealed_result.canonical_id == sealed_id
    assert exact_result.applied is Applied.LINKED and exact_result.canonical_id == single_id
    assert exact_result.candidate_id is None
    assert get_set(uow, set_id) == set_before
    assert get_single(uow, single_id) == single_before
    assert get_sealed(uow, sealed_id) == sealed_before
    assert get_set(uow, set_id).updated_at == T0
    assert get_single(uow, single_id).updated_at == T0
    assert get_sealed(uow, sealed_id).updated_at == T0


def test_ja_tcgdex_record_becomes_candidate_and_changes_nothing(
    uow: SqlUnitOfWork, service: CatalogService, clock: Clock
) -> None:
    single_id = new_single(uow, service)
    add_mapping(uow, "tcgdex", "card:ja", EntityType.PRODUCT, single_id)
    before = get_single(uow, single_id)
    clock.now = T2
    result = apply_product(
        uow,
        service,
        single(external_id="card:ja", language=("ja",)),
        SingleAttributes(name="Hijacked", rarity="Secret"),
    )
    assert result.applied is Applied.CANDIDATE and result.canonical_id is None
    assert isinstance(result.outcome, ToCandidate)
    assert result.outcome.reason is CandidateReason.UNSUPPORTED_VALUE
    assert get_single(uow, single_id) == before


# -- updated_at, None and idempotency -----------------------------------------------------------


def test_updated_at_only_on_real_change(
    uow: SqlUnitOfWork, service: CatalogService, clock: Clock
) -> None:
    set_id = new_set(uow, service)
    single_id = apply_product(uow, service, single(), SINGLE_V1).canonical_id
    sealed_id = apply_product(uow, service, sealed(), SEALED_V1).canonical_id
    assert single_id is not None and sealed_id is not None

    # Identical second apply, later in time: nothing changes, `updated_at` stays.
    clock.now = T1
    apply_set(uow, service, SET_V1)
    apply_product(uow, service, single(), SINGLE_V1)
    apply_product(uow, service, sealed(), SEALED_V1)
    assert get_set(uow, set_id).updated_at == T0
    assert get_single(uow, single_id).updated_at == T0
    assert get_sealed(uow, sealed_id).updated_at == T0

    # A real change sets `updated_at` to the clock's now.
    clock.now = T2
    apply_set(uow, service, replace(SET_V1, name="Renamed"))
    apply_product(uow, service, single(), replace(SINGLE_V1, rarity="Uncommon"))
    apply_product(uow, service, sealed(), replace(SEALED_V1, msrp=eur("59.99")))
    assert get_set(uow, set_id).updated_at == T2
    assert get_single(uow, single_id).updated_at == T2
    assert get_sealed(uow, sealed_id).updated_at == T2

    # Repeating the changed values later is again a no-op.
    clock.now = T2 + timedelta(days=1)
    apply_set(uow, service, replace(SET_V1, name="Renamed"))
    apply_product(uow, service, single(), replace(SINGLE_V1, rarity="Uncommon"))
    apply_product(uow, service, sealed(), replace(SEALED_V1, msrp=eur("59.99")))
    assert get_set(uow, set_id).updated_at == T2
    assert get_single(uow, single_id).updated_at == T2
    assert get_sealed(uow, sealed_id).updated_at == T2


def test_each_single_attribute_change_bumps_updated_at(
    uow: SqlUnitOfWork, service: CatalogService, clock: Clock
) -> None:
    product_id = new_single(uow, service)
    changes: list[dict[str, Any]] = [
        {"name": "Other name"},
        {"rarity": "Ultra Rare"},
        {"release_date": date(2027, 1, 1)},
    ]
    now = T0
    for change in changes:
        now += timedelta(hours=1)
        clock.now = now
        apply_product(uow, service, single(), replace(SINGLE_V1, **change))
        assert get_single(uow, product_id).updated_at == now
        # Restore the base values for the next iteration, then isolate the change.
        now += timedelta(minutes=1)
        clock.now = now
        apply_product(uow, service, single(), SINGLE_V1)


def test_none_never_clears_stored_values(
    uow: SqlUnitOfWork, service: CatalogService, clock: Clock
) -> None:
    set_id = new_set(uow, service)
    single_id = apply_product(uow, service, single(), SINGLE_V1).canonical_id
    sealed_id = apply_product(uow, service, sealed(), SEALED_V1).canonical_id
    assert single_id is not None and sealed_id is not None
    clock.now = T1
    apply_set(uow, service, SetAttributes(name="Mega Evolution 6", release_date=None))
    apply_product(uow, service, single(), SingleAttributes(name="Bulbasaur"))
    apply_product(uow, service, sealed(), SealedAttributes(name="Elite Trainer Box"))
    assert get_set(uow, set_id).release_date == date(2026, 11, 1)
    single_after = get_single(uow, single_id)
    assert single_after.rarity == "Common" and single_after.release_date == date(2026, 11, 1)
    sealed_after = get_sealed(uow, sealed_id)
    assert sealed_after.msrp == eur("49.99") and sealed_after.release_date == date(2026, 11, 1)
    # Nothing really changed, so `updated_at` stays.
    assert get_set(uow, set_id).updated_at == T0
    assert single_after.updated_at == T0 and sealed_after.updated_at == T0


def test_none_does_not_block_other_changes(
    uow: SqlUnitOfWork, service: CatalogService, clock: Clock
) -> None:
    single_id = new_single(uow, service)
    clock.now = T1
    apply_product(uow, service, single(), SingleAttributes(name="Renamed", rarity=None))
    after = get_single(uow, single_id)
    assert after.name == "Renamed" and after.rarity == "Common"
    assert after.release_date == date(2026, 11, 1)
    assert after.updated_at == T1


# -- apply_set(update_attributes=False) ---------------------------------------------------------


def test_apply_set_update_attributes_false_only_links(
    uow: SqlUnitOfWork, service: CatalogService, clock: Clock
) -> None:
    set_id = new_set(uow, service)
    before = get_set(uow, set_id)
    clock.now = T1
    result = apply_set(
        uow,
        service,
        SetAttributes(name="Evolucion Mega 6", release_date=date(2027, 1, 1)),
        update_attributes=False,
    )
    assert result.applied is Applied.LINKED and result.canonical_id == set_id
    assert get_set(uow, set_id) == before


def test_apply_set_update_attributes_false_still_creates(
    uow: SqlUnitOfWork, service: CatalogService
) -> None:
    result = apply_set(uow, service, SET_V1, update_attributes=False)
    assert result.applied is Applied.CREATED and result.canonical_id is not None
    created = get_set(uow, result.canonical_id)
    assert created.name == "Mega Evolution 6" and created.updated_at == T0


# -- repository guard -------------------------------------------------------------------------


def test_update_attributes_refuses_key_change(uow: SqlUnitOfWork, service: CatalogService) -> None:
    set_id = new_set(uow, service)
    single_id = apply_product(uow, service, single(), SINGLE_V1).canonical_id
    sealed_id = apply_product(uow, service, sealed(), SEALED_V1).canonical_id
    assert single_id is not None and sealed_id is not None
    stored_set = get_set(uow, set_id)
    stored_single = get_single(uow, single_id)
    stored_sealed = get_sealed(uow, sealed_id)

    bad_sets = [
        replace(stored_set, code="other"),
        replace(stored_set, first_seen_source="retailer-x"),
    ]
    bad_products: list[Single | SealedProduct] = [
        replace(stored_single, printed_number="999"),
        replace(stored_single, variant=SingleVariant.REVERSE_HOLO),
        replace(stored_single, lifecycle=ProductLifecycle.DISCONTINUED),
        replace(stored_sealed, edition="other"),
        replace(stored_sealed, product_type=SealedProductType.BOOSTER_BOX),
        replace(stored_sealed, exclusivity="pokemon-center"),
        replace(stored_sealed, lifecycle=ProductLifecycle.DISCONTINUED),
    ]
    for bad_set in bad_sets:
        with pytest.raises(ValueError), uow.transaction() as repos:
            repos.sets.update_attributes(bad_set)
    for bad_product in bad_products:
        with pytest.raises(ValueError), uow.transaction() as repos:
            repos.products.update_attributes(bad_product)
    with pytest.raises(ValueError), uow.transaction() as repos:
        repos.sets.update_attributes(replace(stored_set, id=9999))
    with pytest.raises(ValueError), uow.transaction() as repos:
        repos.products.update_attributes(replace(stored_single, id=9999))

    assert get_set(uow, set_id) == stored_set
    assert get_single(uow, single_id) == stored_single
    assert get_sealed(uow, sealed_id) == stored_sealed
