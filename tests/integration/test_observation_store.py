"""P03 AC-04: the observation store through its repository (ADR-0008 §2 to §6 and §8).

Written from ADR-0008 and the `ObservationRepository` interface. Days are days of
November 2026; a price defaults to a language-agnostic trend price in EUR.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Engine, event, inspect, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from card_market_tracker.catalog.entities import CandidateProduct, CardSet, SealedProduct, Single
from card_market_tracker.catalog.enums import (
    CandidateReason,
    CandidateStatus,
    Language,
    PrintLine,
    SealedProductType,
    SingleVariant,
)
from card_market_tracker.catalog.money import Money
from card_market_tracker.infrastructure.db import engine as db_engine
from card_market_tracker.infrastructure.db import migrate
from card_market_tracker.infrastructure.db.observations import SqlObservationRepository
from card_market_tracker.infrastructure.db.unit_of_work import SqlUnitOfWork
from card_market_tracker.infrastructure.logging import JsonFormatter
from card_market_tracker.observations.market import MarketObservation
from card_market_tracker.observations.prices import PriceType, VatBasis
from card_market_tracker.observations.store import (
    NOT_CHECKED,
    Anchors,
    AnomalyReason,
    AnomalyVerdict,
    SeriesKey,
    SeriesMismatchError,
    SeriesOwner,
    StoredObservation,
    StoreOutcome,
)

SOURCE = "tcgdex-market"
SEEN = datetime(2026, 10, 1, tzinfo=UTC)
TREND = SeriesKey(SOURCE, PriceType.MARKETPLACE_TREND, None)
AVG7 = SeriesKey(SOURCE, PriceType.MARKETPLACE_AVG_SOLD, 7)
LOW = SeriesKey(SOURCE, PriceType.MARKETPLACE_LOWEST, None)
STORED = StoreOutcome.STORED
UNCHANGED = StoreOutcome.UNCHANGED
CONFLICTING = StoreOutcome.CONFLICTING


def at(day: int, hour: int = 12, minute: int = 30) -> datetime:
    return datetime(2026, 11, day, hour, minute, tzinfo=UTC)


def product(product_id: int) -> SeriesOwner:
    return SeriesOwner(product_id=product_id)


def candidate(candidate_id: int) -> SeriesOwner:
    return SeriesOwner(candidate_id=candidate_id)


def price(
    owner: SeriesOwner, day: int, amount: str = "10.00", key: SeriesKey = TREND, **changes: Any
) -> MarketObservation:
    values: dict[str, Any] = {
        "source": key.source,
        "product_id": owner.product_id,
        "candidate_id": owner.candidate_id,
        "price_type": key.price_type,
        "window_days": key.window_days,
        "amount": Decimal(amount),
        "currency": "EUR",
        "vat": VatBasis.UNKNOWN,
        "observed_at": at(day),
        "fetched_at": at(day, 13, 15),
        "language_agnostic": True,
    }
    return MarketObservation(**(values | changes))


@dataclass(frozen=True)
class Market:
    """A migrated database, with one transaction per call through the unit of work."""

    engine: Engine
    set_id: int = 0

    @property
    def uow(self) -> SqlUnitOfWork:
        return SqlUnitOfWork(self.engine)

    def add_set(self, code: str, print_line: PrintLine = PrintLine.INTERNATIONAL) -> int:
        with self.uow.transaction() as repos:
            game = repos.games.get_by_code("pokemon")
            assert game is not None and game.id is not None
            added = repos.sets.add(
                CardSet(
                    game_id=game.id,
                    print_line=print_line,
                    code=code,
                    name=code,
                    first_seen_at=SEEN,
                    first_seen_source="tcgdex",
                )
            )
        assert added.id is not None
        return added.id

    def _add_product(self, entity: Single | SealedProduct) -> int:
        with self.uow.transaction() as repos:
            added = repos.products.add(entity)
        assert added.id is not None
        return added.id

    def single(
        self,
        language: Language = Language.EN,
        number: str = "1",
        variant: SingleVariant = SingleVariant.NORMAL,
        set_id: int | None = None,
    ) -> int:
        return self._add_product(
            Single(
                set_id=self.set_id if set_id is None else set_id,
                language=language,
                name="Bulbasaur",
                printed_number=number,
                variant=variant,
                first_seen_at=SEEN,
                first_seen_source="tcgdex",
            )
        )

    def sealed(self) -> int:
        return self._add_product(
            SealedProduct(
                set_id=self.set_id,
                language=Language.EN,
                name="Elite Trainer Box",
                product_type=SealedProductType.ELITE_TRAINER_BOX,
                first_seen_at=SEEN,
                first_seen_source="curated-sealed",
            )
        )

    def candidate(self, external_id: str = "card:me06-001:normal") -> int:
        with self.uow.transaction() as repos:
            added = repos.candidates.add(
                CandidateProduct(
                    source=SOURCE,
                    external_id=external_id,
                    record={"name": "Bulbasaur"},
                    reason=CandidateReason.NO_MATCH,
                    first_seen_at=SEEN,
                    last_seen_at=SEEN,
                )
            )
        assert added.id is not None
        return added.id

    def set_status(
        self, candidate_id: int, status: CandidateStatus, linked_product_id: int | None = None
    ) -> None:
        with self.uow.transaction() as repos:
            stored = repos.candidates.get(candidate_id)
            assert stored is not None
            repos.candidates.update(
                replace(stored, status=status, linked_product_id=linked_product_id)
            )

    def link(self, candidate_id: int, product_id: int) -> None:
        self.set_status(candidate_id, CandidateStatus.LINKED, product_id)

    def append(
        self, observation: MarketObservation, verdict: AnomalyVerdict = NOT_CHECKED
    ) -> StoreOutcome:
        with self.uow.transaction() as repos:
            return repos.observations.append(observation, verdict)

    def anchors(self, products: Sequence[int], *keys: SeriesKey) -> Anchors:
        with self.uow.transaction() as repos:
            return repos.observations.anchors(products, keys)

    def history(
        self, owner: SeriesOwner, key: SeriesKey = TREND, first: int = 1, last: int = 30
    ) -> list[StoredObservation]:
        with self.uow.transaction() as repos:
            return repos.observations.history(
                owner, key, date(2026, 11, first), date(2026, 11, last)
            )

    def values(self, owner: SeriesOwner, key: SeriesKey = TREND) -> list[tuple[int, str]]:
        """The history as (day of November, amount)."""
        return [(row.day.day, str(row.money.amount)) for row in self.history(owner, key)]

    def rows(self) -> list[tuple[int | None, int | None, str, int]]:
        """What is stored, read without the repository: product, candidate, day, amount."""
        with self.engine.connect() as conn:
            found = conn.execute(
                text(
                    "SELECT s.product_id, s.candidate_id, p.day, p.amount_minor"
                    " FROM market_snapshot p JOIN market_series s ON s.id = p.series_id"
                    " ORDER BY s.id, p.day"
                )
            )
            return [(row[0], row[1], row[2], row[3]) for row in found]

    def count_series(self) -> int:
        with self.engine.connect() as conn:
            return int(conn.execute(text("SELECT COUNT(*) FROM market_series")).scalar_one())


@pytest.fixture
def market(tmp_path: Path) -> Iterator[Market]:
    engine = db_engine.create_db_engine(tmp_path / "cmt.sqlite3")
    migrate.upgrade(engine)
    market = Market(engine)
    yield replace(market, set_id=market.add_set("me06"))
    engine.dispose()


@pytest.fixture
def en(market: Market) -> int:
    return market.single(Language.EN)


@pytest.fixture
def es(market: Market, en: int) -> int:
    return market.single(Language.ES)


def warnings(caplog: pytest.LogCaptureFixture, name: str) -> list[dict[str, Any]]:
    """The records of event `name` as their JSON lines, all of them at WARNING."""
    records = [record for record in caplog.records if record.getMessage() == name]
    assert all(record.levelno == logging.WARNING for record in records)
    return [json.loads(JsonFormatter().format(record)) for record in records]


# -- round trip ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("amount", "currency"),
    [
        ("0.01", "EUR"),
        ("0.1", "EUR"),
        ("7", "EUR"),
        ("19.99", "EUR"),
        ("1234567.89", "EUR"),
        ("1500", "JPY"),  # no decimals
    ],
)
def test_money_roundtrips_exactly(market: Market, en: int, amount: str, currency: str) -> None:
    assert market.append(price(product(en), 1, amount, currency=currency)) is STORED
    (stored,) = market.history(product(en))
    assert stored.money == Money(Decimal(amount), currency)
    assert isinstance(stored.money.amount, Decimal)


def test_an_amount_finer_than_the_minor_unit_is_refused_not_rounded(
    market: Market, en: int
) -> None:
    with pytest.raises(ValueError, match=r"0\.015"):
        market.append(price(product(en), 1, "0.015"))
    assert market.rows() == []


@pytest.mark.parametrize("window_days", [None, 1, 7, 30])
def test_windows_are_separate_series_and_roundtrip(
    market: Market, en: int, window_days: int | None
) -> None:
    amounts = {None: "10.00", 1: "11.00", 7: "12.00", 30: "13.00"}
    for window, amount in amounts.items():
        key = SeriesKey(SOURCE, PriceType.MARKETPLACE_AVG_SOLD, window)
        assert market.append(price(product(en), 1, amount, key)) is STORED
    key = SeriesKey(SOURCE, PriceType.MARKETPLACE_AVG_SOLD, window_days)
    (stored,) = market.history(product(en), key)
    assert (stored.key, str(stored.money.amount)) == (key, amounts[window_days])
    with market.engine.connect() as conn:  # None is stored as 0
        windows = conn.execute(text("SELECT window_days FROM market_series ORDER BY 1"))
        assert windows.scalars().all() == [0, 1, 7, 30]


@pytest.mark.parametrize(
    "verdict",
    [
        NOT_CHECKED,
        AnomalyVerdict(reference_minor=990),
        AnomalyVerdict(reason=AnomalyReason.ABOVE_REFERENCE, reference_minor=200),
        AnomalyVerdict(reason=AnomalyReason.BELOW_REFERENCE, reference_minor=8010),
        AnomalyVerdict(lasting_move=True, reference_minor=200),
    ],
)
@pytest.mark.parametrize("language_agnostic", [True, False])
def test_times_verdict_and_attributes_roundtrip(
    market: Market, en: int, verdict: AnomalyVerdict, language_agnostic: bool
) -> None:
    observed_at = datetime(2026, 11, 3, 12, 30, 5, 123456, tzinfo=UTC)
    fetched_at = datetime(2026, 11, 4, 7, 5, 0, 1, tzinfo=UTC)
    observation = price(
        product(en),
        3,
        "9.95",
        AVG7,
        vat=VatBasis.INCLUDED,
        observed_at=observed_at,
        fetched_at=fetched_at,
        language_agnostic=language_agnostic,
    )
    assert market.append(observation, verdict) is STORED
    (stored,) = market.history(product(en), AVG7)
    assert stored == StoredObservation(
        series_id=stored.series_id,
        owner=product(en),
        key=AVG7,
        language_agnostic=language_agnostic,
        money=Money(Decimal("9.95"), "EUR"),
        vat=VatBasis.INCLUDED,
        observed_at=observed_at,
        fetched_at=fetched_at,
        verdict=verdict,
    )


def test_the_day_is_the_utc_day_of_observed_at(market: Market, en: int) -> None:
    """A PC that was off fetches yesterday's prices this morning: they are yesterday's."""
    morning_after = at(6, 7, 5)
    last_instant = at(6, 0, 0) - timedelta(microseconds=1)
    late = price(product(en), 5, "1.00", observed_at=last_instant, fetched_at=morning_after)
    assert market.append(late) is STORED
    midnight = price(product(en), 6, "2.00", observed_at=at(6, 0, 0), fetched_at=morning_after)
    assert market.append(midnight) is STORED
    assert market.values(product(en)) == [(5, "1.00"), (6, "2.00")]


# -- append outcomes ----------------------------------------------------------------------


def test_same_amount_on_the_same_day_is_unchanged(
    market: Market, en: int, caplog: pytest.LogCaptureFixture
) -> None:
    first = price(product(en), 1, "10.00")
    assert market.append(first) is STORED
    before = market.history(product(en))
    assert market.append(first) is UNCHANGED
    restamped = replace(first, observed_at=at(1, 18), fetched_at=at(1, 19))
    assert market.append(restamped, AnomalyVerdict(reference_minor=990)) is UNCHANGED
    assert market.history(product(en)) == before  # the first timestamps and verdict stay
    assert len(market.rows()) == 1
    assert warnings(caplog, "observation.same_day_conflict") == []


def test_another_amount_on_the_same_day_conflicts_and_the_stored_row_wins(
    market: Market, en: int, caplog: pytest.LogCaptureFixture
) -> None:
    market.append(price(product(en), 3, "10.00"))
    before = market.history(product(en))
    second = price(product(en), 3, "10.01", observed_at=at(3, 18), fetched_at=at(3, 19))
    assert market.append(second) is CONFLICTING
    assert market.history(product(en)) == before
    assert len(market.rows()) == 1
    (logged,) = warnings(caplog, "observation.same_day_conflict")
    logged.pop("ts")
    assert "2026-11-03" in json.dumps(logged)  # it names the day


def test_an_unchanged_price_on_a_new_day_is_a_row_and_a_gap_stays_a_gap(
    market: Market, en: int
) -> None:
    for day in (1, 2, 5):
        assert market.append(price(product(en), day, "10.00")) is STORED
    assert market.values(product(en)) == [(1, "10.00"), (2, "10.00"), (5, "10.00")]
    assert len(market.rows()) == 3


def test_history_is_oldest_first_and_includes_both_days(market: Market, en: int) -> None:
    for day in (4, 1, 3, 2):  # a late fetch can store an older day afterwards
        market.append(price(product(en), day, f"{day}.00"))
    assert [row.day.day for row in market.history(product(en))] == [1, 2, 3, 4]
    assert [row.day.day for row in market.history(product(en), first=2, last=3)] == [2, 3]
    assert [row.day.day for row in market.history(product(en), first=3, last=3)] == [3]
    assert market.history(product(en), first=5) == []
    assert market.history(product(en), LOW) == []


# -- anchor rule --------------------------------------------------------------------------


def test_the_anchor_is_the_first_product_when_no_series_exists(
    market: Market, en: int, es: int, caplog: pytest.LogCaptureFixture
) -> None:
    anchors = market.anchors([en, es], TREND, AVG7)
    assert dict(anchors.by_key) == {TREND: en, AVG7: en}
    assert anchors.mismatched == ()
    assert warnings(caplog, "observation.sibling_mismatch") == []
    assert market.count_series() == 0  # asking creates nothing


def test_the_sibling_that_owns_the_series_stays_the_anchor(market: Market) -> None:
    es = market.single(Language.ES)  # imported, and priced, before `en` exists
    market.append(price(product(es), 1, "10.00"))
    en = market.single(Language.EN)
    anchors = market.anchors([en, es], TREND, AVG7)
    assert dict(anchors.by_key) == {TREND: es, AVG7: en}  # decided key by key
    assert dict(market.anchors([en], TREND).by_key) == {TREND: es}  # from the group, not the list
    assert market.append(price(product(es), 2, "11.00")) is STORED
    assert market.values(product(en)) == market.values(product(es)) == [(1, "10.00"), (2, "11.00")]
    assert market.count_series() == 1


def test_a_language_specific_series_does_not_make_an_anchor(
    market: Market, en: int, es: int
) -> None:
    market.append(price(product(es), 1, language_agnostic=False))
    assert dict(market.anchors([en, es], TREND).by_key) == {TREND: en}


def test_append_refuses_a_language_agnostic_price_outside_the_anchor(
    market: Market, en: int, es: int
) -> None:
    market.append(price(product(en), 1, "10.00"))
    before = market.rows()
    for day in (1, 2):  # whether or not the anchor already holds that day
        with pytest.raises(ValueError):
            market.append(price(product(es), day, "10.00"))
    assert market.rows() == before
    assert market.count_series() == 1


@pytest.mark.parametrize("difference", ["number", "variant", "set", "print-line"])
def test_another_number_variant_or_set_is_not_a_sibling(
    market: Market, en: int, difference: str, caplog: pytest.LogCaptureFixture
) -> None:
    if difference == "number":
        other = market.single(Language.ES, number="2")
    elif difference == "variant":
        other = market.single(Language.ES, variant=SingleVariant.REVERSE_HOLO)
    elif difference == "set":
        other = market.single(Language.ES, set_id=market.add_set("me05"))
    else:  # the same code and number in Japan is another set
        other = market.single(Language.JA, set_id=market.add_set("me06", PrintLine.JAPAN))
    market.append(price(product(other), 1, "99.00"))
    assert market.values(product(en)) == []
    anchors = market.anchors([en, other], TREND, AVG7, LOW)
    assert set(anchors.by_key.values()) == {en}  # although `other` owns a TREND series
    assert anchors.mismatched == (other,)
    assert len(warnings(caplog, "observation.sibling_mismatch")) == 1  # once, not per key
    assert market.append(price(product(en), 1, "10.00")) is STORED
    assert market.values(product(en)) == [(1, "10.00")]
    assert market.values(product(other)) == [(1, "99.00")]


def test_only_the_products_outside_the_group_are_mismatched(
    market: Market, en: int, es: int, caplog: pytest.LogCaptureFixture
) -> None:
    second, third = market.single(number="2"), market.single(number="3")
    anchors = market.anchors([en, second, es, third], TREND)
    assert sorted(anchors.mismatched) == sorted([second, third])
    assert len(warnings(caplog, "observation.sibling_mismatch")) == 1


def test_a_sealed_product_has_no_language_agnostic_price(market: Market) -> None:
    box = market.sealed()
    with pytest.raises(ValueError):
        market.append(price(product(box), 1))
    assert (market.rows(), market.count_series()) == ([], 0)
    assert market.append(price(product(box), 1, language_agnostic=False)) is STORED
    assert market.values(product(box)) == [(1, "10.00")]


# -- logical series -----------------------------------------------------------------------


def test_a_language_agnostic_price_is_stored_once_and_read_for_every_language(
    market: Market, en: int, es: int
) -> None:
    market.append(price(product(en), 1, "10.00"))
    assert market.rows() == [(en, None, "2026-11-01", 1000)]
    (stored,) = market.history(product(es))
    assert stored.owner == product(en)  # the stored series, not the product asked for
    assert market.history(product(en)) == [stored]


def test_a_language_specific_price_stays_with_its_product(market: Market, en: int, es: int) -> None:
    market.append(price(product(en), 1, "10.00", language_agnostic=False))
    market.append(price(product(es), 1, "7.00", language_agnostic=False))
    market.append(price(product(es), 2, "8.00", language_agnostic=False))
    assert market.values(product(en)) == [(1, "10.00")]
    assert market.values(product(es)) == [(1, "7.00"), (2, "8.00")]


def test_a_language_specific_price_is_compared_with_the_siblings_agnostic_one(
    market: Market, en: int, es: int, caplog: pytest.LogCaptureFixture
) -> None:
    """The comparison is on the logical series of `es`, which holds the price of `en`."""
    market.append(price(product(en), 1, "10.00"))
    before = market.rows()
    same = price(product(es), 1, "10.00", language_agnostic=False)
    assert market.append(same) is UNCHANGED
    assert warnings(caplog, "observation.same_day_conflict") == []
    other = price(product(es), 1, "11.00", language_agnostic=False)
    assert market.append(other) is CONFLICTING
    assert len(warnings(caplog, "observation.same_day_conflict")) == 1
    assert (market.rows(), market.count_series()) == (before, 1)
    assert market.values(product(es)) == [(1, "10.00")]


@pytest.mark.parametrize("language_agnostic", [True, False])
def test_a_candidates_history_follows_its_link(
    market: Market, en: int, es: int, language_agnostic: bool
) -> None:
    waiting = market.candidate()
    market.append(price(candidate(waiting), 1, "10.00", language_agnostic=language_agnostic))
    assert market.values(candidate(waiting)) == [(1, "10.00")]
    assert market.values(product(en)) == market.values(product(es)) == []  # still OPEN
    stored = market.rows()
    market.link(waiting, en)
    assert market.values(product(en)) == [(1, "10.00")]
    assert market.values(product(es)) == ([(1, "10.00")] if language_agnostic else [])
    assert market.rows() == stored == [(None, waiting, "2026-11-01", 1000)]  # nothing moved


def test_a_rejected_candidates_history_never_reaches_a_product(
    market: Market, en: int, es: int
) -> None:
    waiting = market.candidate()
    market.append(price(candidate(waiting), 1, "10.00"))
    market.append(price(product(en), 2, "20.00"))
    market.set_status(waiting, CandidateStatus.REJECTED)
    assert market.values(product(en)) == market.values(product(es)) == [(2, "20.00")]
    assert market.values(candidate(waiting)) == [(1, "10.00")]  # kept, and its own only


def test_after_a_link_the_candidates_days_are_not_stored_again(
    market: Market, en: int, es: int, caplog: pytest.LogCaptureFixture
) -> None:
    waiting = market.candidate()
    for day in (1, 2):
        market.append(price(candidate(waiting), day, "10.00"))
    market.link(waiting, es)  # to the sibling: the comparison still sees it (item 4)
    assert dict(market.anchors([en, es], TREND).by_key) == {TREND: en}  # product-owned only
    assert market.append(price(product(en), 1, "10.00")) is UNCHANGED
    assert market.append(price(product(en), 2, "11.00")) is CONFLICTING
    assert len(warnings(caplog, "observation.same_day_conflict")) == 1
    assert market.append(price(product(en), 3, "12.00")) is STORED
    expected = [(1, "10.00"), (2, "10.00"), (3, "12.00")]
    assert market.values(product(en)) == market.values(product(es)) == expected
    assert [row[:2] for row in market.rows()] == [(None, waiting), (None, waiting), (en, None)]


def test_a_candidate_linked_in_the_same_transaction_is_compared(market: Market, en: int) -> None:
    """ADR-0008 §5, order inside the card's transaction: link, then compare and write."""
    waiting = market.candidate()
    for day in (1, 2):
        market.append(price(candidate(waiting), day, "10.00"))
    with market.uow.transaction() as repos:
        stored = repos.candidates.get(waiting)
        assert stored is not None
        repos.candidates.update(
            replace(stored, status=CandidateStatus.LINKED, linked_product_id=en)
        )
        outcomes = [
            repos.observations.append(price(product(en), day, amount), NOT_CHECKED)
            for day, amount in ((1, "10.00"), (2, "11.00"), (3, "12.00"))
        ]
    assert outcomes == [UNCHANGED, CONFLICTING, STORED]
    assert market.rows() == [
        (None, waiting, "2026-11-01", 1000),
        (None, waiting, "2026-11-02", 1000),
        (en, None, "2026-11-03", 1200),
    ]
    assert market.values(product(en)) == [(1, "10.00"), (2, "10.00"), (3, "12.00")]


@pytest.mark.parametrize("status", [CandidateStatus.REJECTED, CandidateStatus.LINKED])
def test_a_closed_candidate_gets_no_new_row(
    market: Market, en: int, status: CandidateStatus
) -> None:
    closed = market.candidate()
    market.append(price(candidate(closed), 1))
    market.set_status(closed, status, en if status is CandidateStatus.LINKED else None)
    before = (market.rows(), market.count_series())
    for key in (TREND, AVG7):  # its own series, and one it never had
        with pytest.raises(ValueError):
            market.append(price(candidate(closed), 2, key=key))
    assert (market.rows(), market.count_series()) == before


@pytest.mark.parametrize("language_agnostic", [True, False])
@pytest.mark.parametrize("owner", [candidate(9999), product(9999)], ids=["candidate", "product"])
def test_an_unknown_owner_gets_no_row(
    market: Market, owner: SeriesOwner, language_agnostic: bool
) -> None:
    with pytest.raises((ValueError, IntegrityError)):
        market.append(price(owner, 1, language_agnostic=language_agnostic))
    assert (market.rows(), market.count_series()) == ([], 0)


@pytest.mark.parametrize("owner", [candidate(9999), product(9999)], ids=["candidate", "product"])
def test_the_history_of_an_unknown_owner_is_an_error(market: Market, owner: SeriesOwner) -> None:
    with pytest.raises(ValueError, match="9999"):  # not an empty history
        market.history(owner)


def _break_sibling_invariant(
    market: Market, product_id: int, days: list[int], amount_minor: int
) -> None:
    """A second language-agnostic series in a sibling group. The repository refuses it, so
    only raw SQL can break the invariant of ADR-0008 §4."""
    with market.engine.begin() as conn:
        series_id = conn.execute(
            text(
                "INSERT INTO market_series (source, price_type, window_days, currency, vat,"
                " language_agnostic, product_id, created_at) VALUES (:source,"
                " 'MARKETPLACE_TREND', 0, 'EUR', 'UNKNOWN', 1, :product_id,"
                " '2026-11-01T00:00:00.000000Z') RETURNING id"
            ),
            {"source": SOURCE, "product_id": product_id},
        ).scalar_one()
        for day in days:
            conn.execute(
                text(
                    "INSERT INTO market_snapshot (series_id, day, amount_minor, observed_at,"
                    " fetched_at) VALUES (:series_id, :day, :amount_minor, :at, :at)"
                ),
                {
                    "series_id": series_id,
                    "day": f"2026-11-{day:02}",
                    "amount_minor": amount_minor,
                    "at": f"2026-11-{day:02}T12:30:00.000000Z",
                },
            )


def test_relink_with_overlapping_days_returns_one_value_per_day(market: Market) -> None:
    """ADR-0008 §5: own series, then a sibling's, then own candidates', then a sibling's
    candidates'; inside one of those, the oldest series.

    Series are created in the reverse order, so "the lowest ID wins" alone fails."""
    en, es = market.single(Language.EN), market.single(Language.ES)
    elsewhere = market.single(number="2")
    candidates = [market.candidate(f"card:{n}:normal") for n in range(4)]
    of_es_1, of_es_2, of_en_1, of_en_2 = candidates
    for owner, amount, days in (
        (candidate(of_es_1), "41.00", [1, 2, 3, 4, 6, 7]),
        (candidate(of_es_2), "42.00", [1, 2, 3, 4, 5, 7]),
        (candidate(of_en_1), "31.00", [1, 2, 3, 7, 8]),
        (candidate(of_en_2), "32.00", [1, 2, 3, 6, 7, 8]),
        (product(es), "20.00", [1, 2]),
    ):
        for day in days:
            assert market.append(price(owner, day, amount)) is STORED
    _break_sibling_invariant(market, en, [1, 7], 1000)
    assert market.count_series() == 6
    stored = market.rows()

    for candidate_id in candidates:  # linked to the wrong card first
        market.link(candidate_id, elsewhere)
    assert market.values(product(en)) == [(1, "10.00"), (2, "20.00"), (7, "10.00")]
    for candidate_id in (of_en_1, of_en_2):  # then a person corrects each link
        market.link(candidate_id, en)
    for candidate_id in (of_es_1, of_es_2):
        market.link(candidate_id, es)

    assert market.values(product(elsewhere)) == []
    assert market.values(product(en)) == [
        (1, "10.00"),  # own series, over everything
        (2, "20.00"),  # the sibling's, over every candidate's
        (3, "31.00"),  # own candidates', the older one, over the sibling's older ones
        (4, "41.00"),  # the sibling's candidates', the older one
        (5, "42.00"),  # the only one
        (6, "32.00"),  # own candidate's, over the sibling's older candidate
        (7, "10.00"),  # own series, over both products' candidates
        (8, "31.00"),  # own candidates' only, the older one
    ]
    assert market.values(product(es)) == [
        (1, "20.00"),
        (2, "20.00"),
        (3, "41.00"),
        (4, "41.00"),
        (5, "42.00"),
        (6, "41.00"),
        (7, "10.00"),  # the sibling's series, over its own candidates'
        (8, "31.00"),
    ]
    assert market.rows() == stored


def test_a_flagged_row_still_wins_its_day(market: Market, en: int) -> None:
    """Precedence comes before the anomaly filter: no lower row fills the day."""
    waiting = market.candidate()
    market.append(price(candidate(waiting), 1, "10.00"))
    flagged = AnomalyVerdict(reason=AnomalyReason.ABOVE_REFERENCE, reference_minor=1000)
    market.append(price(product(en), 1, "99.00"), flagged)
    market.link(waiting, en)
    (chosen,) = market.history(product(en))
    assert (str(chosen.money.amount), chosen.verdict) == ("99.00", flagged)


# -- refusals and transactions ------------------------------------------------------------


@pytest.mark.parametrize("day", [1, 2], ids=["same-day", "new-day"])
@pytest.mark.parametrize("owned_by", ["product", "candidate"])
@pytest.mark.parametrize(
    "changes",
    [{"currency": "USD"}, {"vat": VatBasis.INCLUDED}, {"language_agnostic": False}],
    ids=["currency", "vat", "language-scope"],
)
def test_a_series_mismatch_stores_nothing(
    market: Market, en: int, changes: dict[str, Any], owned_by: str, day: int
) -> None:
    owner = product(en) if owned_by == "product" else candidate(market.candidate())
    market.append(price(owner, 1, "10.00"))
    before = market.history(owner)
    with pytest.raises(SeriesMismatchError):
        market.append(price(owner, day, "10.00", **changes))
    assert market.history(owner) == before
    assert (len(market.rows()), market.count_series()) == (1, 1)


@pytest.mark.parametrize("day", [1, 2], ids=["same-day", "new-day"])
@pytest.mark.parametrize(
    "changes",
    [{"currency": "USD"}, {"vat": VatBasis.INCLUDED}],
    ids=["currency", "vat"],
)
def test_a_mismatch_with_a_linked_candidates_series_stores_nothing(
    market: Market, en: int, changes: dict[str, Any], day: int
) -> None:
    """One currency and one VAT basis over the whole logical series, not per stored one."""
    waiting = market.candidate()
    market.append(price(candidate(waiting), 1, "10.00", **changes))
    market.link(waiting, en)
    before = market.history(product(en))
    assert len(before) == 1
    with pytest.raises(SeriesMismatchError):
        market.append(price(product(en), day, "10.00"))  # EUR, VAT unknown
    assert market.history(product(en)) == before
    assert (len(market.rows()), market.count_series()) == (1, 1)


def test_a_language_specific_series_refuses_a_language_agnostic_price(
    market: Market, en: int
) -> None:
    market.append(price(product(en), 1, language_agnostic=False))
    with pytest.raises(SeriesMismatchError):
        market.append(price(product(en), 2))
    assert (len(market.rows()), market.count_series()) == (1, 1)


def test_a_failed_transaction_stores_nothing(market: Market, en: int) -> None:
    class CardFailed(Exception):
        pass

    with pytest.raises(CardFailed), market.uow.transaction() as repos:
        assert repos.observations.append(price(product(en), 1), NOT_CHECKED) is STORED
        assert repos.observations.append(price(product(en), 1, key=AVG7), NOT_CHECKED) is STORED
        raise CardFailed
    assert (market.rows(), market.count_series()) == ([], 0)
    assert market.append(price(product(en), 1)) is STORED


def test_one_refused_price_undoes_the_whole_card(market: Market, en: int) -> None:
    market.append(price(product(en), 1))
    with pytest.raises(SeriesMismatchError), market.uow.transaction() as repos:
        assert repos.observations.append(price(product(en), 1, key=AVG7), NOT_CHECKED) is STORED
        repos.observations.append(price(product(en), 2, currency="USD"), NOT_CHECKED)
    assert (len(market.rows()), market.count_series()) == (1, 1)


# -- query plan ---------------------------------------------------------------------------

CARDS = 200
EN, ES = 10_000, 20_000  # product ID = one of these + the card; candidate ID = the card


def _add_bulk(market: Market) -> None:
    """Cards in en and es, each with a series of its `en` product (days 6 to 10) and one of a
    candidate (days 1 to 5), which is linked for every fourth card and open for the rest."""
    stamp = "2026-11-01T00:00:00.000000Z"
    cards = range(1, CARDS + 1)
    products = [
        {"id": first + card, "set_id": market.set_id, "language": language, "number": str(card)}
        for first, language in ((EN, "en"), (ES, "es"))
        for card in cards
    ]
    candidates = [
        {
            "id": card,
            "external_id": f"card:{card}",
            "status": "OPEN" if card % 4 else "LINKED",
            "linked": None if card % 4 else EN + card,
        }
        for card in cards
    ]
    series = [{"id": card, "product_id": None, "candidate_id": card} for card in cards]
    series += [{"id": EN + card, "product_id": EN + card, "candidate_id": None} for card in cards]
    snapshots = [
        {"id": first + card, "day": f"2026-11-{day:02}", "at": f"2026-11-{day:02}{stamp[10:]}"}
        for first, days in ((0, range(1, 6)), (EN, range(6, 11)))
        for card in cards
        for day in days
    ]
    inserts: tuple[tuple[str, list[dict[str, Any]]], ...] = (
        (
            "INSERT INTO product (id, kind, set_id, language, name, first_seen_at,"
            " first_seen_source, updated_at, number, printed_number, variant) VALUES (:id,"
            f" 'SINGLE', :set_id, :language, 'X', '{stamp}', 'test', '{stamp}', :number,"
            " :number, 'NORMAL')",
            products,
        ),
        (
            "INSERT INTO candidate_product (id, source, external_id, record, reason, status,"
            f" linked_product_id, first_seen_at, last_seen_at) VALUES (:id, '{SOURCE}',"
            f" :external_id, '{{}}', 'NO_MATCH', :status, :linked, '{stamp}', '{stamp}')",
            candidates,
        ),
        (
            "INSERT INTO market_series (id, source, price_type, window_days, currency, vat,"
            f" language_agnostic, product_id, candidate_id, created_at) VALUES (:id, '{SOURCE}',"
            f" 'MARKETPLACE_TREND', 0, 'EUR', 'UNKNOWN', 1, :product_id, :candidate_id, '{stamp}')",
            series,
        ),
        (
            "INSERT INTO market_snapshot (series_id, day, amount_minor, observed_at, fetched_at)"
            " VALUES (:id, :day, 1000, :at, :at)",
            snapshots,
        ),
    )
    with market.engine.begin() as conn:
        for statement, rows in inserts:
            # `\:` keeps the colons of the timestamps literal.
            conn.execute(text(statement.replace(stamp, stamp.replace(":", r"\:"))), rows)


Executed = tuple[str, Any]


def _read_history(
    engine: Engine, owner: SeriesOwner
) -> tuple[list[StoredObservation], list[Executed]]:
    """The TREND history and every statement that reading it took."""
    executed: list[Executed] = []

    def capture(
        _conn: Any, _cursor: Any, statement: str, parameters: Any, _context: Any, _many: bool
    ) -> None:
        executed.append((statement, parameters))

    event.listen(engine, "before_cursor_execute", capture)
    try:
        with Session(engine) as session:
            rows = SqlObservationRepository(session).history(
                owner, TREND, date(2026, 11, 1), date(2026, 11, 30)
            )
    finally:
        event.remove(engine, "before_cursor_execute", capture)
    return rows, [item for item in executed if not item[0].startswith("BEGIN")]


def _table_scans(engine: Engine, executed: Executed) -> list[str]:
    """The plan steps that scan a real table or one of its indexes.

    SQLite names a scanned table by its alias, so the aliases come from the statement."""
    statement, parameters = executed
    tables = inspect(engine).get_table_names()
    aliased = re.findall(
        rf'\b(?:{"|".join(tables)})\b"?\s+(?:AS\s+)?"?(\w+)', statement, re.IGNORECASE
    )
    real = {name.lower() for name in (*tables, *aliased)}
    with engine.connect() as conn:
        plan = conn.exec_driver_sql(f"EXPLAIN QUERY PLAN {statement}", parameters).all()
    scans = (re.match(r"SCAN (?:TABLE )?(\S+)", str(step.detail)) for step in plan)
    return [scan.string for scan in scans if scan and scan[1].lower() in real]


def test_history_query_uses_index(market: Market) -> None:
    _add_bulk(market)
    assert market.count_series() == 2 * CARDS
    for scan in (  # the check itself finds a scan: of a table, of an alias, of an index
        "SELECT * FROM market_snapshot WHERE amount_minor = 1",
        "SELECT m.id FROM market_series AS m WHERE m.language_agnostic = 1",
        "SELECT c.linked_product_id FROM candidate_product c",
    ):
        assert len(_table_scans(market.engine, (scan, ()))) == 1, scan

    linked, waiting = CARDS, CARDS - 1
    both = {product(EN + linked), candidate(linked)}
    for analyzed in (False, True):
        if analyzed:
            with market.engine.begin() as conn:
                conn.exec_driver_sql("ANALYZE")
            market.engine.dispose()  # new connections plan with the new statistics
        for owner, series, days in (
            (product(EN + linked), both, 10),
            (product(ES + linked), both, 10),  # through its sibling, for both series
            (candidate(waiting), {candidate(waiting)}, 5),
        ):
            rows, executed = _read_history(market.engine, owner)
            assert ({row.owner for row in rows}, len(rows)) == (series, days)
            assert any("market_snapshot" in statement for statement, _ in executed)
            for item in executed:
                assert _table_scans(market.engine, item) == [], (analyzed, owner, item)
