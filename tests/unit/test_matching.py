"""AC-10: the matching engine (ADR-0004), against a real migrated SQLite database.

Written from ADR-0004 and the INC-01-05 brief, not from the implementation. The
engine reads through the repositories and never writes.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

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
    Region,
    SealedProductType,
    SingleVariant,
)
from card_market_tracker.catalog.repositories import CatalogRepositories
from card_market_tracker.infrastructure.db import engine as db_engine
from card_market_tracker.infrastructure.db import migrate
from card_market_tracker.infrastructure.db.unit_of_work import sql_repositories
from card_market_tracker.normalization.matching import (
    Authorities,
    Authority,
    AuthorityScope,
    CanonicalSet,
    CreateCanonical,
    InvalidSetRecord,
    LinkExisting,
    MappedSet,
    SealedKey,
    SealedMatchInput,
    SetKey,
    SetMatchInput,
    SingleKey,
    SingleMatchInput,
    ToCandidate,
    match_product,
    match_set,
)

NOW = datetime(2026, 12, 8, 10, 0, 0, tzinfo=UTC)
CERTAIN = Decimal("1.000")
TABLES = ("game", "card_set", "product", "external_id_mapping", "candidate_product")

AUTHORITIES = Authorities(
    [
        Authority("tcgdex", AuthorityScope.SET),
        Authority("tcgdex", AuthorityScope.SINGLE, frozenset({Language.EN, Language.ES})),
        Authority("curated-sealed", AuthorityScope.SEALED, frozenset({Language.EN, Language.ES})),
    ]
)


@pytest.fixture
def engine(tmp_path: Path) -> Iterator[Engine]:
    engine = db_engine.create_db_engine(tmp_path / "cmt.sqlite3")
    migrate.upgrade(engine)
    yield engine
    engine.dispose()


@pytest.fixture
def session(engine: Engine) -> Iterator[Session]:
    with Session(engine) as session:
        yield session


@pytest.fixture
def repos(session: Session) -> CatalogRepositories:
    return sql_repositories(session)


@dataclass
class World:
    repos: CatalogRepositories
    card_set: CardSet  # INTERNATIONAL/me06, mapped by tcgdex and shop-x as "set:me06"
    session: Session


@pytest.fixture
def world(repos: CatalogRepositories, session: Session) -> World:
    card_set = add_set(repos, "me06")
    add_mapping(repos, "tcgdex", "set:me06", EntityType.SET, _id(card_set))
    add_mapping(repos, "shop-x", "set:me06", EntityType.SET, _id(card_set))
    return World(repos, card_set, session)


# -- helpers ------------------------------------------------------------------------------


def _id(entity: CardSet | Single | SealedProduct) -> int:
    assert entity.id is not None
    return entity.id


def counts(session: Session) -> dict[str, int]:
    return {
        table: int(session.execute(text(f"SELECT COUNT(*) FROM {table}")).scalar_one())
        for table in TABLES
    }


def add_set(
    repos: CatalogRepositories, code: str, print_line: PrintLine = PrintLine.INTERNATIONAL
) -> CardSet:
    game = repos.games.get_by_code("pokemon")
    assert game is not None and game.id is not None
    return repos.sets.add(
        CardSet(
            game_id=game.id,
            print_line=print_line,
            code=code,
            name=code.upper(),
            first_seen_at=NOW,
            first_seen_source="tcgdex",
        )
    )


def add_single(
    repos: CatalogRepositories,
    card_set: CardSet,
    printed_number: str = "001",
    language: Language = Language.ES,
    variant: SingleVariant = SingleVariant.NORMAL,
) -> Single:
    product = repos.products.add(
        Single(
            set_id=_id(card_set),
            language=language,
            name="Card",
            first_seen_at=NOW,
            first_seen_source="tcgdex",
            printed_number=printed_number,
            variant=variant,
        )
    )
    assert isinstance(product, Single)
    return product


def add_sealed(
    repos: CatalogRepositories,
    card_set: CardSet,
    product_type: SealedProductType = SealedProductType.ELITE_TRAINER_BOX,
    language: Language = Language.ES,
    region: Region = Region.GLOBAL,
    edition: str = "standard",
) -> SealedProduct:
    product = repos.products.add(
        SealedProduct(
            set_id=_id(card_set),
            language=language,
            name="Box",
            first_seen_at=NOW,
            first_seen_source="curated-sealed",
            product_type=product_type,
            region=region,
            edition=edition,
        )
    )
    assert isinstance(product, SealedProduct)
    return product


def add_mapping(
    repos: CatalogRepositories,
    source: str,
    external_id: str,
    entity_type: EntityType,
    canonical_id: int,
    method: MatchMethod = MatchMethod.CREATED_FROM_SOURCE,
) -> ExternalIdMapping:
    return repos.mappings.add(
        ExternalIdMapping(
            source=source,
            external_id=external_id,
            entity_type=entity_type,
            canonical_id=canonical_id,
            match_method=method,
            match_confidence=CERTAIN,
            created_at=NOW,
            updated_at=NOW,
        )
    )


def add_candidate(
    repos: CatalogRepositories,
    status: CandidateStatus,
    normalized_key: str | None,
    source: str = "tcgdex",
    external_id: str = "card:me06-001:es:normal",
    reason: CandidateReason = CandidateReason.NO_MATCH,
    linked_product_id: int | None = None,
) -> CandidateProduct:
    return repos.candidates.add(
        CandidateProduct(
            source=source,
            external_id=external_id,
            record={"name": "Card"},
            reason=reason,
            first_seen_at=NOW,
            last_seen_at=NOW,
            normalized_key=normalized_key,
            status=status,
            linked_product_id=linked_product_id,
        )
    )


def single(**changes: object) -> SingleMatchInput:
    base = SingleMatchInput(
        source="tcgdex",
        external_id="card:me06-001:es:normal",
        set_ref=MappedSet("set:me06"),
        language=("es",),
        number=("001/165",),
        variant=("NORMAL",),
    )
    return replace(base, **changes)  # type: ignore[arg-type]


def sealed(**changes: object) -> SealedMatchInput:
    base = SealedMatchInput(
        source="curated-sealed",
        external_id="etb-me06-es",
        set_ref=CanonicalSet("pokemon", "INTERNATIONAL", "me06"),
        language=("es",),
        product_type=("ELITE_TRAINER_BOX",),
        region=("GLOBAL",),
        edition=("standard",),
    )
    return replace(base, **changes)  # type: ignore[arg-type]


def set_record(**changes: object) -> SetMatchInput:
    base = SetMatchInput(
        source="tcgdex",
        external_id="set:me07",
        game=("pokemon",),
        print_line=("INTERNATIONAL",),
        code=("me07",),
    )
    return replace(base, **changes)  # type: ignore[arg-type]


def run(repos: CatalogRepositories, record: SingleMatchInput | SealedMatchInput) -> object:
    return match_product(record, repos=repos, authorities=AUTHORITIES)


def assert_candidate(outcome: object, reason: CandidateReason, key: str | None) -> None:
    assert isinstance(outcome, ToCandidate), outcome
    assert outcome.reason is reason
    assert outcome.normalized_key == key


# -- the five named tests ---------------------------------------------------------------------


def test_match_existing_mapping_is_stable(world: World) -> None:
    product = add_single(world.repos, world.card_set)
    add_mapping(world.repos, "tcgdex", "card:me06-001:es:normal", EntityType.PRODUCT, _id(product))
    # Same key and a second, different external ID for the same entity.
    other = add_mapping(
        world.repos,
        "tcgdex",
        "card:alias",
        EntityType.PRODUCT,
        _id(product),
        MatchMethod.EXACT_NATURAL_KEY,
    )
    for _ in range(3):
        outcome = run(world.repos, single())
        assert outcome == LinkExisting(EntityType.PRODUCT, _id(product), None, None)
    assert run(world.repos, single(external_id=other.external_id)) == LinkExisting(
        EntityType.PRODUCT, _id(product), None, None
    )


def test_match_exact_natural_key(world: World) -> None:
    product = add_single(world.repos, world.card_set, "001", Language.ES, SingleVariant.NORMAL)
    # tcgdex or not, no mapping yet: step 5 links by exact key.
    for source in ("tcgdex", "shop-x"):
        outcome = run(world.repos, single(source=source, external_id="brand-new-id"))
        assert outcome == LinkExisting(
            EntityType.PRODUCT, _id(product), MatchMethod.EXACT_NATURAL_KEY, CERTAIN
        )


def test_language_mismatch_never_matches(world: World) -> None:
    es = add_single(world.repos, world.card_set, "001", Language.ES)
    en_input = single(external_id="en-id", language=("en",))
    outcome = run(world.repos, en_input)
    # An authority creates the English card; it never falls back to the Spanish one.
    assert isinstance(outcome, CreateCanonical)
    assert isinstance(outcome.key, SingleKey) and outcome.key.language is Language.EN
    # A non-authority gets a candidate, not a link.
    assert_candidate(
        run(world.repos, replace(en_input, source="shop-x")),
        CandidateReason.NO_MATCH,
        "INTERNATIONAL|me06|1|en|NORMAL",
    )
    # With a mapping to the Spanish card, an English record is a conflict.
    add_mapping(world.repos, "shop-x", "en-id", EntityType.PRODUCT, _id(es))
    assert_candidate(
        run(world.repos, replace(en_input, source="shop-x")),
        CandidateReason.KEY_CONFLICT,
        "INTERNATIONAL|me06|1|en|NORMAL",
    )


def test_ambiguous_goes_to_candidate(world: World) -> None:
    add_single(world.repos, world.card_set)
    assert_candidate(
        run(world.repos, single(language=("es", "en"))), CandidateReason.AMBIGUOUS, None
    )
    assert_candidate(
        run(world.repos, single(variant=("NORMAL", "HOLO"))), CandidateReason.AMBIGUOUS, None
    )
    assert_candidate(run(world.repos, single(number=("1", "2"))), CandidateReason.AMBIGUOUS, None)


def test_matching_is_idempotent(world: World) -> None:
    add_single(world.repos, world.card_set, "002")
    inputs: list[SingleMatchInput | SealedMatchInput] = [
        single(external_id="a", number=("002",)),  # exact key
        single(external_id="b", number=("003",)),  # create
        single(external_id="c", number=("003",), source="shop-x"),  # no match
        single(external_id="d", number=()),  # incomplete
        sealed(),  # create sealed
    ]
    first = [run(world.repos, record) for record in inputs]
    before = counts(world.session)
    second = [run(world.repos, record) for record in inputs]
    assert first == second
    assert counts(world.session) == before


# -- step 1: unusable input --------------------------------------------------------------------


SINGLE_KEY_FIELDS = ["language", "number", "variant"]
SEALED_KEY_FIELDS = ["language", "product_type", "region", "edition"]


@pytest.mark.parametrize("field", SINGLE_KEY_FIELDS)
def test_single_missing_field_is_incomplete_key(world: World, field: str) -> None:
    add_single(world.repos, world.card_set)  # the full key would link
    assert_candidate(run(world.repos, single(**{field: ()})), CandidateReason.INCOMPLETE_KEY, None)
    assert_candidate(
        run(world.repos, single(source="shop-x", **{field: ()})),
        CandidateReason.INCOMPLETE_KEY,
        None,
    )


@pytest.mark.parametrize("field", SEALED_KEY_FIELDS)
def test_sealed_missing_field_is_incomplete_key(world: World, field: str) -> None:
    add_sealed(world.repos, world.card_set)
    assert_candidate(run(world.repos, sealed(**{field: ()})), CandidateReason.INCOMPLETE_KEY, None)


@pytest.mark.parametrize("field", ["game", "print_line", "code"])
def test_set_missing_field_is_invalid(world: World, field: str) -> None:
    with pytest.raises(InvalidSetRecord):
        match_set(set_record(**{field: ()}), repos=world.repos, authorities=AUTHORITIES)


@pytest.mark.parametrize(
    ("field", "values"),
    [
        ("language", ("es", "en")),
        ("number", ("1", "2")),
        ("variant", ("NORMAL", "HOLO")),
    ],
)
def test_single_several_values_is_ambiguous(
    world: World, field: str, values: tuple[str, ...]
) -> None:
    assert_candidate(run(world.repos, single(**{field: values})), CandidateReason.AMBIGUOUS, None)


@pytest.mark.parametrize(
    ("field", "values"),
    [
        ("language", ("es", "en")),
        ("product_type", ("TIN", "BLISTER")),
        ("region", ("EU", "NA")),
        ("edition", ("standard", "pokemon-center")),
    ],
)
def test_sealed_several_values_is_ambiguous(
    world: World, field: str, values: tuple[str, ...]
) -> None:
    assert_candidate(run(world.repos, sealed(**{field: values})), CandidateReason.AMBIGUOUS, None)


def test_values_that_normalize_the_same_are_not_ambiguous(world: World) -> None:
    product = add_single(
        world.repos, world.card_set, "001", Language.ES, SingleVariant.REVERSE_HOLO
    )
    outcome = run(
        world.repos,
        single(
            external_id="n",
            language=("es", "ES"),
            number=("001", "1", "001/165"),
            variant=("reverse_holo", "REVERSE_HOLO"),
        ),
    )
    assert outcome == LinkExisting(
        EntityType.PRODUCT, _id(product), MatchMethod.EXACT_NATURAL_KEY, CERTAIN
    )


@pytest.mark.parametrize(
    ("field", "value"),
    [("variant", "SHADOWLESS"), ("language", "xx"), ("language", "ja")],
)
def test_single_unsupported_value(world: World, field: str, value: str) -> None:
    # Even an authority never creates from an unsupported value.
    assert_candidate(
        run(world.repos, single(**{field: (value,)})), CandidateReason.UNSUPPORTED_VALUE, None
    )


@pytest.mark.parametrize(
    ("field", "value"),
    [("product_type", "MYSTERY_BOX"), ("region", "MARS"), ("language", "ja")],
)
def test_sealed_unsupported_value(world: World, field: str, value: str) -> None:
    assert_candidate(
        run(world.repos, sealed(**{field: (value,)})), CandidateReason.UNSUPPORTED_VALUE, None
    )


def test_language_no_authority_covers_is_unsupported_for_every_source(world: World) -> None:
    for source in ("tcgdex", "shop-x"):
        assert_candidate(
            run(world.repos, single(source=source, language=("ja",))),
            CandidateReason.UNSUPPORTED_VALUE,
            None,
        )


def test_language_covered_only_for_other_scope_is_unsupported() -> None:
    # The sealed authority covers `de`, the single authority does not.
    authorities = Authorities(
        [
            Authority("tcgdex", AuthorityScope.SINGLE, frozenset({Language.EN})),
            Authority("curated-sealed", AuthorityScope.SEALED, frozenset({Language.ES})),
        ]
    )
    assert authorities.languages(AuthorityScope.SINGLE) == frozenset({Language.EN})
    assert authorities.covers("curated-sealed", AuthorityScope.SEALED, Language.ES)
    assert not authorities.covers("curated-sealed", AuthorityScope.SINGLE)
    assert not authorities.covers("tcgdex", AuthorityScope.SINGLE, Language.ES)


def test_unusable_input_wins_over_existing_mapping(world: World) -> None:
    product = add_single(world.repos, world.card_set)
    add_mapping(world.repos, "tcgdex", "card:me06-001:es:normal", EntityType.PRODUCT, _id(product))
    assert_candidate(run(world.repos, single(variant=())), CandidateReason.INCOMPLETE_KEY, None)
    assert_candidate(
        run(world.repos, single(language=("es", "en"))), CandidateReason.AMBIGUOUS, None
    )
    assert_candidate(
        run(world.repos, single(variant=("SHADOWLESS",))),
        CandidateReason.UNSUPPORTED_VALUE,
        None,
    )


def test_unusable_input_wins_over_unknown_set(world: World) -> None:
    assert_candidate(
        run(world.repos, single(set_ref=MappedSet("nope"), variant=())),
        CandidateReason.INCOMPLETE_KEY,
        None,
    )


# -- step 2: set -----------------------------------------------------------------------------


def test_unknown_mapped_set_is_set_not_found(world: World) -> None:
    assert_candidate(
        run(world.repos, single(set_ref=MappedSet("set:unknown"))),
        CandidateReason.SET_NOT_FOUND,
        None,
    )


def test_set_mapping_is_per_source(world: World) -> None:
    other = add_set(world.repos, "me07")
    add_mapping(world.repos, "pokemontcg-io", "set:me06", EntityType.SET, _id(other))
    # tcgdex's mapping of "set:me06" is the me06 set, not the other source's.
    outcome = run(world.repos, single())
    assert isinstance(outcome, CreateCanonical)
    assert isinstance(outcome.key, SingleKey) and outcome.key.card_set.code == "me06"


def test_missing_set_ref_is_set_not_found(world: World) -> None:
    # Ambiguous in ADR-0004: no set reference is either a missing key field or no set.
    outcome = run(world.repos, single(set_ref=None))
    assert isinstance(outcome, ToCandidate) and outcome.normalized_key is None
    assert outcome.reason in (CandidateReason.SET_NOT_FOUND, CandidateReason.INCOMPLETE_KEY)


def test_unknown_canonical_set_is_set_not_found(world: World) -> None:
    assert_candidate(
        run(world.repos, sealed(set_ref=CanonicalSet("pokemon", "INTERNATIONAL", "zzz99"))),
        CandidateReason.SET_NOT_FOUND,
        None,
    )


def test_set_not_found_wins_over_existing_mapping(world: World) -> None:
    product = add_single(world.repos, world.card_set)
    add_mapping(world.repos, "tcgdex", "card:me06-001:es:normal", EntityType.PRODUCT, _id(product))
    assert_candidate(
        run(world.repos, single(set_ref=MappedSet("set:unknown"))),
        CandidateReason.SET_NOT_FOUND,
        None,
    )


def test_set_in_other_print_line_is_not_the_same_set(world: World) -> None:
    add_set(world.repos, "me06", PrintLine.JAPAN)
    assert_candidate(
        run(world.repos, sealed(set_ref=CanonicalSet("pokemon", "JAPAN", "nope"))),
        CandidateReason.SET_NOT_FOUND,
        None,
    )


# -- step 3: existing mapping ----------------------------------------------------------------


def test_mapping_link_has_no_method_or_confidence(world: World) -> None:
    product = add_single(world.repos, world.card_set)
    add_mapping(world.repos, "shop-x", "x1", EntityType.PRODUCT, _id(product), MatchMethod.MANUAL)
    outcome = run(world.repos, single(source="shop-x", external_id="x1"))
    assert isinstance(outcome, LinkExisting)
    assert outcome.method is None and outcome.confidence is None
    assert outcome.canonical_id == _id(product) and outcome.entity_type is EntityType.PRODUCT


@pytest.mark.parametrize(
    ("changes", "key"),
    [
        ({"number": ("002",)}, "INTERNATIONAL|me06|2|es|NORMAL"),
        ({"language": ("en",)}, "INTERNATIONAL|me06|1|en|NORMAL"),
        ({"variant": ("HOLO",)}, "INTERNATIONAL|me06|1|es|HOLO"),
    ],
)
def test_mapping_with_different_key_is_key_conflict(
    world: World, changes: dict[str, tuple[str, ...]], key: str
) -> None:
    product = add_single(world.repos, world.card_set)
    mapping = add_mapping(
        world.repos, "tcgdex", "card:me06-001:es:normal", EntityType.PRODUCT, _id(product)
    )
    before = counts(world.session)
    assert_candidate(run(world.repos, single(**changes)), CandidateReason.KEY_CONFLICT, key)
    # The mapping and the entity stay as they were.
    assert world.repos.mappings.find("tcgdex", "card:me06-001:es:normal") == mapping
    assert world.repos.products.get(_id(product)) == product
    assert counts(world.session) == before


def test_key_conflict_in_a_different_set(world: World) -> None:
    product = add_single(world.repos, world.card_set)
    other = add_set(world.repos, "me07")
    add_mapping(world.repos, "tcgdex", "set:me07", EntityType.SET, _id(other))
    add_mapping(world.repos, "tcgdex", "card:me06-001:es:normal", EntityType.PRODUCT, _id(product))
    assert_candidate(
        run(world.repos, single(set_ref=MappedSet("set:me07"))),
        CandidateReason.KEY_CONFLICT,
        "INTERNATIONAL|me07|1|es|NORMAL",
    )


@pytest.mark.parametrize(
    ("changes", "key"),
    [
        ({"product_type": ("TIN",)}, "INTERNATIONAL|me06|TIN|es|GLOBAL|standard"),
        ({"region": ("EU",)}, "INTERNATIONAL|me06|ELITE_TRAINER_BOX|es|EU|standard"),
        (
            {"edition": ("pokemon-center",)},
            "INTERNATIONAL|me06|ELITE_TRAINER_BOX|es|GLOBAL|pokemon-center",
        ),
        ({"language": ("en",)}, "INTERNATIONAL|me06|ELITE_TRAINER_BOX|en|GLOBAL|standard"),
    ],
)
def test_sealed_mapping_with_different_key_is_key_conflict(
    world: World, changes: dict[str, tuple[str, ...]], key: str
) -> None:
    product = add_sealed(world.repos, world.card_set)
    add_mapping(world.repos, "curated-sealed", "etb-me06-es", EntityType.PRODUCT, _id(product))
    assert_candidate(run(world.repos, sealed(**changes)), CandidateReason.KEY_CONFLICT, key)


def test_mapping_beats_rejected_candidate(world: World) -> None:
    product = add_single(world.repos, world.card_set)
    add_mapping(world.repos, "tcgdex", "card:me06-001:es:normal", EntityType.PRODUCT, _id(product))
    add_candidate(world.repos, CandidateStatus.REJECTED, "INTERNATIONAL|me06|1|es|NORMAL")
    assert run(world.repos, single()) == LinkExisting(EntityType.PRODUCT, _id(product))


# -- step 4: previously rejected -----------------------------------------------------------------


def test_rejected_with_same_key_is_previously_rejected(world: World) -> None:
    key = "INTERNATIONAL|me06|1|es|NORMAL"
    add_candidate(world.repos, CandidateStatus.REJECTED, key)
    # Neither creation (authority) nor an exact key match overrides a person's decision.
    assert_candidate(run(world.repos, single()), CandidateReason.PREVIOUSLY_REJECTED, key)
    add_single(world.repos, world.card_set)
    assert_candidate(run(world.repos, single()), CandidateReason.PREVIOUSLY_REJECTED, key)


def test_rejected_with_other_key_does_not_block(world: World) -> None:
    add_candidate(world.repos, CandidateStatus.REJECTED, "INTERNATIONAL|me06|2|es|NORMAL")
    assert isinstance(run(world.repos, single()), CreateCanonical)


def test_only_the_latest_candidate_counts_for_rejection(world: World) -> None:
    key = "INTERNATIONAL|me06|1|es|NORMAL"
    add_candidate(world.repos, CandidateStatus.REJECTED, key)
    add_candidate(world.repos, CandidateStatus.OPEN, key)  # created later
    assert isinstance(run(world.repos, single()), CreateCanonical)


def test_rejection_is_per_source_record(world: World) -> None:
    add_candidate(world.repos, CandidateStatus.REJECTED, "INTERNATIONAL|me06|1|es|NORMAL")
    outcome = run(world.repos, single(external_id="another-record"))
    assert isinstance(outcome, CreateCanonical)


# -- steps 5 and 6: exact key, create, no match ----------------------------------------------------


def test_exact_key_normalizes_number_and_case(world: World) -> None:
    product = add_single(world.repos, world.card_set, "TG05", Language.EN, SingleVariant.HOLO)
    outcome = run(world.repos, single(language=("EN",), number=("tg05/tg30",), variant=("holo",)))
    assert outcome == LinkExisting(
        EntityType.PRODUCT, _id(product), MatchMethod.EXACT_NATURAL_KEY, CERTAIN
    )


@pytest.mark.parametrize(
    "number", ["1", "01", "001", "001/165", " 001 / 165 "], ids=["1", "01", "001", "of", "spaced"]
)
def test_printed_number_forms_are_the_same_key(world: World, number: str) -> None:
    product = add_single(world.repos, world.card_set, "001")
    outcome = run(world.repos, single(number=(number,)))
    assert isinstance(outcome, LinkExisting) and outcome.canonical_id == _id(product)


def test_different_number_does_not_link(world: World) -> None:
    add_single(world.repos, world.card_set, "001")
    assert isinstance(run(world.repos, single(number=("010",))), CreateCanonical)
    assert isinstance(run(world.repos, single(number=("1a",))), CreateCanonical)


def test_variant_mismatch_never_matches(world: World) -> None:
    add_single(world.repos, world.card_set, "001", Language.ES, SingleVariant.NORMAL)
    for variant in ("HOLO", "REVERSE_HOLO", "FIRST_EDITION", "PROMO_STAMP"):
        outcome = run(world.repos, single(variant=(variant,)))
        assert isinstance(outcome, CreateCanonical)
        assert isinstance(outcome.key, SingleKey) and outcome.key.variant == variant
        assert_candidate(
            run(world.repos, single(source="shop-x", variant=(variant,))),
            CandidateReason.NO_MATCH,
            f"INTERNATIONAL|me06|1|es|{variant}",
        )


@pytest.mark.parametrize(
    "changes",
    [
        {"region": ("EU",)},
        {"edition": ("pokemon-center",)},
        {"product_type": ("TIN",)},
        {"language": ("en",)},
    ],
)
def test_sealed_key_mismatch_never_matches(
    world: World, changes: dict[str, tuple[str, ...]]
) -> None:
    existing = add_sealed(world.repos, world.card_set)
    outcome = run(world.repos, sealed(**changes))
    assert isinstance(outcome, CreateCanonical)  # a different product, never the existing one
    assert not isinstance(outcome, LinkExisting)
    assert existing.id is not None


def test_sealed_exact_key_links(world: World) -> None:
    product = add_sealed(world.repos, world.card_set, region=Region.EU, edition="pokemon-center")
    outcome = run(
        world.repos,
        sealed(region=("eu",), edition=("Pokemon-Center",), product_type=("elite_trainer_box",)),
    )
    assert outcome == LinkExisting(
        EntityType.PRODUCT, _id(product), MatchMethod.EXACT_NATURAL_KEY, CERTAIN
    )


def test_create_from_authority_carries_method_confidence_and_key(world: World) -> None:
    outcome = run(world.repos, single(variant=("reverse_holo",), number=("001/165",)))
    assert isinstance(outcome, CreateCanonical)
    assert outcome.method is MatchMethod.CREATED_FROM_SOURCE
    assert outcome.confidence == Decimal("1.000")
    key = outcome.key
    assert isinstance(key, SingleKey)
    assert key.card_set == world.card_set
    assert key.number == "1" and key.printed_number == "001/165"
    assert key.language is Language.ES and key.variant is SingleVariant.REVERSE_HOLO
    assert key.normalized_key == "INTERNATIONAL|me06|1|es|REVERSE_HOLO"


def test_printed_number_is_kept_as_given_after_trimming(world: World) -> None:
    outcome = run(world.repos, single(number=("  001/165 ",)))
    assert isinstance(outcome, CreateCanonical) and isinstance(outcome.key, SingleKey)
    assert outcome.key.printed_number == "001/165"  # as given, after trimming
    assert outcome.key.number == "1"


def test_non_authority_is_no_match_with_key(world: World) -> None:
    assert_candidate(
        run(world.repos, single(source="shop-x")),
        CandidateReason.NO_MATCH,
        "INTERNATIONAL|me06|1|es|NORMAL",
    )


@pytest.mark.parametrize("language", ["en", "es"])
def test_authority_creates_each_covered_language(world: World, language: str) -> None:
    outcome = run(world.repos, single(language=(language,)))
    assert isinstance(outcome, CreateCanonical)


def test_authority_for_another_scope_does_not_create(world: World) -> None:
    # tcgdex is not a sealed authority; curated-sealed is not a single authority.
    add_mapping(world.repos, "curated-sealed", "set:me06", EntityType.SET, _id(world.card_set))
    assert_candidate(
        run(world.repos, sealed(source="tcgdex", set_ref=MappedSet("set:me06"))),
        CandidateReason.NO_MATCH,
        "INTERNATIONAL|me06|ELITE_TRAINER_BOX|es|GLOBAL|standard",
    )
    assert_candidate(
        run(world.repos, single(source="curated-sealed", set_ref=MappedSet("set:me06"))),
        CandidateReason.NO_MATCH,
        "INTERNATIONAL|me06|1|es|NORMAL",
    )


def test_authority_for_language_not_covered_does_not_create() -> None:
    authorities = Authorities(
        [Authority("tcgdex", AuthorityScope.SINGLE, frozenset({Language.EN, Language.ES}))]
    )
    assert authorities.covers("tcgdex", AuthorityScope.SINGLE, Language.ES)
    assert not authorities.covers("tcgdex", AuthorityScope.SINGLE, Language.JA)
    assert not authorities.covers("shop-x", AuthorityScope.SINGLE, Language.ES)


# -- sealed and set references -------------------------------------------------------------------


def test_sealed_creates_from_authority_with_canonical_set(world: World) -> None:
    outcome = run(world.repos, sealed())
    assert isinstance(outcome, CreateCanonical)
    assert outcome.method is MatchMethod.CREATED_FROM_SOURCE and outcome.confidence == CERTAIN
    key = outcome.key
    assert isinstance(key, SealedKey)
    assert key.card_set == world.card_set
    assert key.product_type is SealedProductType.ELITE_TRAINER_BOX
    assert key.language is Language.ES and key.region is Region.GLOBAL
    assert key.edition == "standard"
    assert key.normalized_key == "INTERNATIONAL|me06|ELITE_TRAINER_BOX|es|GLOBAL|standard"


def test_sealed_canonical_set_misc(world: World) -> None:
    outcome = run(
        world.repos,
        sealed(
            set_ref=CanonicalSet("pokemon", "INTERNATIONAL", "misc"),
            product_type=("BOOSTER_BOX",),
            language=("en",),
        ),
    )
    assert isinstance(outcome, CreateCanonical) and isinstance(outcome.key, SealedKey)
    assert outcome.key.card_set.code == "misc"
    assert outcome.key.normalized_key == "INTERNATIONAL|misc|BOOSTER_BOX|en|GLOBAL|standard"


def test_canonical_set_values_are_normalized(world: World) -> None:
    outcome = run(world.repos, sealed(set_ref=CanonicalSet("pokemon", "international", "ME06")))
    assert isinstance(outcome, CreateCanonical) and isinstance(outcome.key, SealedKey)
    assert outcome.key.card_set == world.card_set


def test_sealed_through_mapped_set(world: World) -> None:
    add_mapping(world.repos, "curated-sealed", "set:me06", EntityType.SET, _id(world.card_set))
    outcome = run(world.repos, sealed(set_ref=MappedSet("set:me06")))
    assert isinstance(outcome, CreateCanonical)


def test_only_sealed_authority_may_name_canonical_set(world: World) -> None:
    # ADR-0004 step 2: only the curated sealed file names a canonical set directly.
    # Amended by the implementer after the arq/reviewer findings (was a CREATE for tcgdex).
    outcome = run(world.repos, single(set_ref=CanonicalSet("pokemon", "INTERNATIONAL", "misc")))
    assert outcome == ToCandidate(CandidateReason.SET_NOT_FOUND)


# -- set records ---------------------------------------------------------------------------------


def test_set_create_from_authority(world: World) -> None:
    outcome = match_set(
        set_record(code=("ME07",), print_line=("international",), game=("Pokemon",)),
        repos=world.repos,
        authorities=AUTHORITIES,
    )
    assert isinstance(outcome, CreateCanonical)
    assert outcome.method is MatchMethod.CREATED_FROM_SOURCE and outcome.confidence == CERTAIN
    key = outcome.key
    assert isinstance(key, SetKey)
    assert key.game.code == "pokemon" and key.print_line is PrintLine.INTERNATIONAL
    assert key.code == "me07"


def test_set_link_exact_natural_key(world: World) -> None:
    outcome = match_set(set_record(code=("me06",)), repos=world.repos, authorities=AUTHORITIES)
    assert outcome == LinkExisting(
        EntityType.SET, _id(world.card_set), MatchMethod.EXACT_NATURAL_KEY, CERTAIN
    )


def test_set_link_via_existing_mapping(world: World) -> None:
    outcome = match_set(
        set_record(external_id="set:me06", code=("me06",)),
        repos=world.repos,
        authorities=AUTHORITIES,
    )
    assert outcome == LinkExisting(EntityType.SET, _id(world.card_set), None, None)


def test_set_mapping_with_different_key_is_invalid(world: World) -> None:
    with pytest.raises(InvalidSetRecord):
        match_set(
            set_record(external_id="set:me06", code=("me07",)),
            repos=world.repos,
            authorities=AUTHORITIES,
        )


def test_set_values_that_normalize_the_same_are_not_ambiguous(world: World) -> None:
    outcome = match_set(
        set_record(code=("me06", "ME06")), repos=world.repos, authorities=AUTHORITIES
    )
    assert isinstance(outcome, LinkExisting) and outcome.canonical_id == _id(world.card_set)


@pytest.mark.parametrize(
    "changes",
    [
        {"code": ("me07", "me08")},
        {"print_line": ("INTERNATIONAL", "JAPAN")},
        {"game": ("pokemon", "yugioh")},
        {"game": ("yugioh",)},
        {"print_line": ("MARS",)},
        {"code": ("misc",)},
        {"code": ("MISC",)},
        {"source": "shop-x"},
    ],
    ids=[
        "ambiguous-code",
        "ambiguous-print-line",
        "ambiguous-game",
        "unknown-game",
        "unknown-print-line",
        "reserved-misc",
        "reserved-misc-upper",
        "non-authority",
    ],
)
def test_invalid_set_records(world: World, changes: dict[str, object]) -> None:
    before = counts(world.session)
    with pytest.raises(InvalidSetRecord):
        match_set(set_record(**changes), repos=world.repos, authorities=AUTHORITIES)
    assert counts(world.session) == before


def test_set_record_is_never_a_candidate(world: World) -> None:
    for record in (set_record(code=()), set_record(game=("yugioh",))):
        with pytest.raises(InvalidSetRecord):
            match_set(record, repos=world.repos, authorities=AUTHORITIES)


# -- the engine never writes ----------------------------------------------------------------------


def test_engine_never_writes(world: World) -> None:
    product = add_single(world.repos, world.card_set, "002")
    add_mapping(world.repos, "tcgdex", "mapped", EntityType.PRODUCT, _id(product))
    add_candidate(world.repos, CandidateStatus.REJECTED, "INTERNATIONAL|me06|5|es|NORMAL")
    before = counts(world.session)
    mapping_before = world.repos.mappings.find("tcgdex", "mapped")
    records: list[SingleMatchInput | SealedMatchInput] = [
        single(external_id="mapped", number=("002",)),  # link via mapping
        single(external_id="mapped", number=("003",)),  # key conflict
        single(external_id="e", number=("002",)),  # exact key
        single(external_id="c", number=("009",)),  # create
        single(external_id="n", number=("009",), source="shop-x"),  # no match
        single(external_id="r", number=("005",)),  # previously rejected
        single(external_id="i", number=()),  # incomplete
        single(external_id="s", set_ref=MappedSet("nope")),  # set not found
        sealed(),
    ]
    for record in records:
        run(world.repos, record)
    for record_set in (set_record(), set_record(code=("me06",))):
        match_set(record_set, repos=world.repos, authorities=AUTHORITIES)
    assert counts(world.session) == before
    assert world.repos.mappings.find("tcgdex", "mapped") == mapping_before
    assert world.repos.candidates.find_open("tcgdex", "card:me06-001:es:normal") is None
