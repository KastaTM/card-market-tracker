"""P03 AC-07: the read side of the observation store and `cmt history show`.

Written from the contract, ADR-0008 §5 and §8 and the `PriceHistory` interface. Days are
days of November 2026; a price defaults to a language-agnostic trend price in EUR.
"""

from __future__ import annotations

import json
import re
import sqlite3
import subprocess
import sys
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any, NoReturn

import pytest
from sqlalchemy import Engine, event, inspect

import card_market_tracker.infrastructure.db.write_lock as write_lock_module
from card_market_tracker import cli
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
from card_market_tracker.infrastructure.db import migrate
from card_market_tracker.infrastructure.db.engine import create_db_engine, database_path
from card_market_tracker.infrastructure.db.observations import read_history
from card_market_tracker.infrastructure.db.unit_of_work import SqlUnitOfWork
from card_market_tracker.infrastructure.db.write_lock import WRITER_LOCK_FILE, writer_lock
from card_market_tracker.observations.history import HistoryFilter, ProductSeries
from card_market_tracker.observations.market import MarketObservation
from card_market_tracker.observations.prices import PriceType, VatBasis
from card_market_tracker.observations.store import (
    NOT_CHECKED,
    AnomalyReason,
    AnomalyVerdict,
    SeriesKey,
    SeriesOwner,
    StoredObservation,
    StoreOutcome,
    UnknownProductError,
)

SOURCE = "tcgdex-market"
OTHER_SOURCE = "another-market"
SEEN = datetime(2026, 10, 1, tzinfo=UTC)
NOW = datetime(2026, 11, 20, 9, 0, 0, 250000, tzinfo=UTC)
TREND = SeriesKey(SOURCE, PriceType.MARKETPLACE_TREND, None)
LOW = SeriesKey(SOURCE, PriceType.MARKETPLACE_LOWEST, None)
AVG = SeriesKey(SOURCE, PriceType.MARKETPLACE_AVG_SOLD, None)
AVG1 = SeriesKey(SOURCE, PriceType.MARKETPLACE_AVG_SOLD, 1)
AVG7 = SeriesKey(SOURCE, PriceType.MARKETPLACE_AVG_SOLD, 7)
AVG30 = SeriesKey(SOURCE, PriceType.MARKETPLACE_AVG_SOLD, 30)
OTHER_TREND = SeriesKey(OTHER_SOURCE, PriceType.MARKETPLACE_TREND, None)
# By source, price type and window: no window first, then 1, 7, 30 as numbers.
IN_ORDER = (OTHER_TREND, AVG, AVG1, AVG7, AVG30, LOW, TREND)

ALL = HistoryFilter()
WITH_ANOMALIES = HistoryFilter(include_anomalies=True)
FLAGGED = AnomalyVerdict(reason=AnomalyReason.ABOVE_REFERENCE, reference_minor=1000)

Shape = list[tuple[SeriesKey, list[tuple[int, str]]]]


def at(day: int, hour: int = 12, minute: int = 30) -> datetime:
    return datetime(2026, 11, day, hour, minute, tzinfo=UTC)


def nov(day: int) -> date:
    return date(2026, 11, day)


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
    """A migrated database, written through the unit of work and read through the history."""

    engine: Engine
    data: Path
    set_id: int = 0

    @property
    def path(self) -> Path:
        return database_path(self.data)

    @property
    def uow(self) -> SqlUnitOfWork:
        return SqlUnitOfWork(self.engine)

    def add_set(self) -> int:
        with self.uow.transaction() as repos:
            game = repos.games.get_by_code("pokemon")
            assert game is not None and game.id is not None
            added = repos.sets.add(
                CardSet(
                    game_id=game.id,
                    print_line=PrintLine.INTERNATIONAL,
                    code="me06",
                    name="me06",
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

    def single(self, language: Language = Language.EN, number: str = "1") -> int:
        return self._add_product(
            Single(
                set_id=self.set_id,
                language=language,
                name="Bulbasaur",
                printed_number=number,
                variant=SingleVariant.NORMAL,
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

    def add(self, observation: MarketObservation, verdict: AnomalyVerdict = NOT_CHECKED) -> None:
        with self.uow.transaction() as repos:
            assert repos.observations.append(observation, verdict) is StoreOutcome.STORED

    def prices(
        self, product_id: int, wanted: HistoryFilter = ALL, now: datetime = NOW
    ) -> list[ProductSeries]:
        with read_history(self.engine) as history:
            return history.prices(product_id, wanted, now)

    def shape(self, product_id: int, wanted: HistoryFilter = ALL) -> Shape:
        return shape(self.prices(product_id, wanted))

    def dump(self) -> list[str]:
        """The whole content, read without the project's own code."""
        with closing(sqlite3.connect(self.path)) as conn:
            return list(conn.iterdump())


def shape(found: list[ProductSeries]) -> Shape:
    """Each series as its key and its values, as (day of November, amount)."""
    return [(s.key, [(v.day.day, str(v.money.amount)) for v in s.values]) for s in found]


@pytest.fixture
def market(data_dir: Path) -> Iterator[Market]:
    engine = create_db_engine(database_path(data_dir))
    market = Market(engine, data_dir)
    yield replace(market, set_id=market.add_set())
    engine.dispose()


@pytest.fixture
def en(market: Market) -> int:
    return market.single(Language.EN)


@pytest.fixture
def es(market: Market, en: int) -> int:
    return market.single(Language.ES)


# -- filters and order --------------------------------------------------------------------


def _amount(key: SeriesKey, day: int) -> str:
    """Another amount for every series and day, so a mixed-up value shows."""
    return f"{IN_ORDER.index(key) + 1}.{day:02}"


@pytest.fixture
def seven_series(market: Market, en: int) -> int:
    """`en` with the seven series of IN_ORDER on days 1 to 4, stored in another order, plus
    another card with the same keys and days."""
    other_card = market.single(number="2")
    for key in (AVG30, TREND, AVG7, LOW, OTHER_TREND, AVG1, AVG):
        for day in (3, 1, 4, 2):  # a late fetch can store an older day afterwards
            market.add(price(product(en), day, _amount(key, day), key))
            market.add(price(product(other_card), day, "99.00", key))
    return en


@pytest.mark.parametrize(
    ("wanted", "keys", "days"),
    [
        ({}, IN_ORDER, (1, 2, 3, 4)),
        ({"source": SOURCE}, (AVG, AVG1, AVG7, AVG30, LOW, TREND), (1, 2, 3, 4)),
        ({"source": OTHER_SOURCE}, (OTHER_TREND,), (1, 2, 3, 4)),
        ({"price_type": PriceType.MARKETPLACE_TREND}, (OTHER_TREND, TREND), (1, 2, 3, 4)),
        (
            {"price_type": PriceType.MARKETPLACE_AVG_SOLD},
            (AVG, AVG1, AVG7, AVG30),
            (1, 2, 3, 4),
        ),
        ({"windows": {None}}, (OTHER_TREND, AVG, LOW, TREND), (1, 2, 3, 4)),
        ({"windows": {7}}, (AVG7,), (1, 2, 3, 4)),
        ({"windows": {30, 7}}, (AVG7, AVG30), (1, 2, 3, 4)),
        ({"windows": {None, 1}}, (OTHER_TREND, AVG, AVG1, LOW, TREND), (1, 2, 3, 4)),
        ({"first_day": nov(2)}, IN_ORDER, (2, 3, 4)),
        ({"last_day": nov(2)}, IN_ORDER, (1, 2)),
        ({"first_day": nov(2), "last_day": nov(3)}, IN_ORDER, (2, 3)),
        ({"first_day": nov(3), "last_day": nov(3)}, IN_ORDER, (3,)),
        ({"source": SOURCE, "price_type": PriceType.MARKETPLACE_TREND}, (TREND,), (1, 2, 3, 4)),
        (
            {"price_type": PriceType.MARKETPLACE_AVG_SOLD, "windows": {None}},
            (AVG,),
            (1, 2, 3, 4),
        ),
        (
            {
                "source": SOURCE,
                "price_type": PriceType.MARKETPLACE_AVG_SOLD,
                "windows": {None, 30},
                "first_day": nov(2),
                "last_day": nov(3),
            },
            (AVG, AVG30),
            (2, 3),
        ),
        # Nothing has all of these, although each one matches something.
        ({"source": OTHER_SOURCE, "price_type": PriceType.MARKETPLACE_AVG_SOLD}, (), ()),
        ({"price_type": PriceType.MARKETPLACE_TREND, "windows": {7}}, (), ()),
        ({"source": "unknown-market"}, (), ()),
        ({"price_type": PriceType.MSRP}, (), ()),
        ({"windows": {14}}, (), ()),
        ({"windows": set()}, (), ()),  # no window wanted is not "any window"
    ],
)
def test_history_filters_and_order(
    market: Market,
    seven_series: int,
    wanted: dict[str, Any],
    keys: tuple[SeriesKey, ...],
    days: tuple[int, ...],
) -> None:
    if "windows" in wanted:
        wanted = wanted | {"windows": frozenset(wanted["windows"])}
    found = market.prices(seven_series, HistoryFilter(**wanted))
    assert shape(found) == [(key, [(day, _amount(key, day)) for day in days]) for key in keys]
    for series in found:  # never limited by the range
        assert series.latest is not None and series.latest.observation.day == nov(4)


def test_the_range_is_in_utc_days_of_observed_at(market: Market, en: int) -> None:
    """Both days whole, whatever the day of the fetch."""
    midnight, last_instant = at(6, 0, 0), at(8, 0, 0) - timedelta(microseconds=1)
    for day, observed_at in (
        (5, midnight - timedelta(microseconds=1)),
        (6, midnight),
        (7, last_instant),
        (8, at(8, 0, 0)),
    ):
        market.add(
            price(product(en), day, f"{day}.00", observed_at=observed_at, fetched_at=at(9, 7, 5))
        )
    wanted = HistoryFilter(first_day=nov(6), last_day=nov(7))
    assert market.shape(en, wanted) == [(TREND, [(6, "6.00"), (7, "7.00")])]


@pytest.mark.parametrize("window", [0, -1, 366])
def test_a_filter_refuses_a_window_no_series_can_have(window: int) -> None:
    with pytest.raises(ValueError, match=str(window)):
        HistoryFilter(windows=frozenset({None, window}))


def test_a_filter_refuses_a_range_that_starts_after_it_ends() -> None:
    with pytest.raises(ValueError):
        HistoryFilter(first_day=nov(3), last_day=nov(2))


def test_every_attribute_of_a_value_is_returned(market: Market, en: int) -> None:
    observed_at = datetime(2026, 11, 3, 12, 30, 5, 123456, tzinfo=UTC)
    fetched_at = datetime(2026, 11, 4, 7, 5, 0, 1, tzinfo=UTC)
    verdict = AnomalyVerdict(lasting_move=True, reference_minor=205)
    changes = {"vat": VatBasis.INCLUDED, "observed_at": observed_at, "fetched_at": fetched_at}
    market.add(price(product(en), 3, "9.90", AVG7, **changes), verdict)
    (series,) = market.prices(en)
    (value,) = series.values
    assert value == StoredObservation(
        series_id=value.series_id,
        owner=product(en),
        key=AVG7,
        language_agnostic=True,
        money=Money(Decimal("9.90"), "EUR"),
        vat=VatBasis.INCLUDED,
        observed_at=observed_at,
        fetched_at=fetched_at,
        verdict=verdict,
    )
    assert series.latest is not None and series.latest.observation == value


def test_a_product_without_prices_has_no_series(market: Market, en: int, es: int) -> None:
    other_card = market.single(number="2")
    market.add(price(product(other_card), 1))
    assert market.prices(en) == market.prices(es) == market.prices(market.sealed()) == []


def test_an_unknown_product_is_an_error(market: Market, en: int) -> None:
    """Not an empty list, and a candidate's ID is not a product's."""
    waiting = [market.candidate(f"card:{n}:normal") for n in range(en + 1)][-1]
    assert waiting != en
    market.add(price(candidate(waiting), 1))
    for unknown in (9999, waiting):
        for wanted in (ALL, HistoryFilter(source="unknown-market")):
            with pytest.raises(UnknownProductError, match=str(unknown)):
                market.prices(unknown, wanted)
    assert issubclass(UnknownProductError, ValueError)
    market.add(price(product(en), 1))  # the failed reads left no lock behind


# -- latest value and its age -------------------------------------------------------------


@pytest.mark.parametrize(
    ("first", "last", "inside"),
    [(None, None, [1, 2, 4]), (nov(1), nov(2), [1, 2]), (nov(3), nov(3), []), (nov(5), None, [])],
    ids=["no-range", "older", "gap", "after"],
)
def test_the_latest_value_ignores_the_range(
    market: Market, en: int, first: date | None, last: date | None, inside: list[int]
) -> None:
    for day in (4, 1, 2):
        market.add(price(product(en), day, f"{day}.00"))
    (series,) = market.prices(en, HistoryFilter(first_day=first, last_day=last))
    assert [value.day.day for value in series.values] == inside
    assert series.latest is not None
    assert series.latest.observation.money == Money(Decimal("4.00"), "EUR")


def test_the_age_counts_from_the_sources_timestamp(market: Market, en: int) -> None:
    """Read a day late: the fetch is 1 h old, the price is not."""
    market.add(price(product(en), 18, fetched_at=NOW - timedelta(hours=1)))
    market.add(price(product(en), 2, key=LOW))
    latest = {series.key: series.latest for series in market.prices(en)}
    assert {key: value.age for key, value in latest.items() if value is not None} == {
        TREND: NOW - at(18),
        LOW: NOW - at(2),
    }


def test_the_age_is_negative_when_the_sources_clock_is_ahead(market: Market, en: int) -> None:
    """A fetch accepts a price dated up to 10 minutes ahead; its age is not hidden."""
    market.add(price(product(en), 18, observed_at=NOW + timedelta(minutes=5)))
    (series,) = market.prices(en)
    assert series.latest is not None and series.latest.age == -timedelta(minutes=5)


# -- anomalies ----------------------------------------------------------------------------


def test_history_excludes_anomalies_by_default(market: Market, en: int) -> None:
    checked = AnomalyVerdict(reference_minor=1000)
    lasting = AnomalyVerdict(reference_minor=1000, lasting_move=True)
    below = AnomalyVerdict(reason=AnomalyReason.BELOW_REFERENCE, reference_minor=1000)
    for day, amount, verdict in (
        (1, "10.00", NOT_CHECKED),
        (2, "50.00", FLAGGED),
        (3, "11.00", checked),
        (4, "60.00", lasting),  # accepted, so it is not an anomaly
        (5, "0.10", below),
        (6, "70.00", FLAGGED),
    ):
        market.add(price(product(en), day, amount), verdict)

    (series,) = market.prices(en)
    assert shape([series]) == [(TREND, [(1, "10.00"), (3, "11.00"), (4, "60.00")])]
    assert series.latest is not None  # the newest day is flagged, and so is the one before
    assert (series.latest.observation.day, series.latest.age) == (nov(4), NOW - at(4))

    (series,) = market.prices(en, WITH_ANOMALIES)
    assert [value.day.day for value in series.values] == [1, 2, 3, 4, 5, 6]
    assert [v.day.day for v in series.values if v.verdict.reason is not None] == [2, 5, 6]
    assert series.values[4].verdict == below
    assert series.latest is not None
    assert (series.latest.observation.day, series.latest.age) == (nov(6), NOW - at(6))


def test_a_series_with_only_flagged_values_has_no_latest(market: Market, en: int) -> None:
    for day in (1, 2):
        market.add(price(product(en), day, "50.00"), FLAGGED)
    market.add(price(product(en), 1, "10.00", LOW))
    low, trend = market.prices(en)
    assert (low.key, low.latest is None) == (LOW, False)
    assert trend == ProductSeries(TREND, (), None)  # listed: it exists, its values do not show
    _, trend = market.prices(en, WITH_ANOMALIES)
    assert len(trend.values) == 2
    assert trend.latest is not None and trend.latest.observation.day == nov(2)


def test_a_flagged_value_is_never_replaced_by_a_lower_row(market: Market, en: int) -> None:
    """ADR-0008 §5: precedence first, then the anomaly filter."""
    waiting = market.candidate()
    for day, verdict in ((1, NOT_CHECKED), (2, NOT_CHECKED), (3, FLAGGED), (4, NOT_CHECKED)):
        market.add(price(candidate(waiting), day, f"1{day}.00"), verdict)
    for day, verdict in ((2, FLAGGED), (3, NOT_CHECKED), (4, FLAGGED)):
        market.add(price(product(en), day, f"9{day}.00"), verdict)
    market.link(waiting, en)

    (series,) = market.prices(en)
    assert shape([series]) == [(TREND, [(1, "11.00"), (3, "93.00")])]
    assert series.latest is not None and series.latest.observation.day == nov(3)

    (series,) = market.prices(en, WITH_ANOMALIES)
    assert shape([series]) == [(TREND, [(1, "11.00"), (2, "92.00"), (3, "93.00"), (4, "94.00")])]
    assert series.latest is not None
    assert str(series.latest.observation.money.amount) == "94.00"


# -- logical series -----------------------------------------------------------------------


def test_history_marks_language_agnostic(market: Market, en: int, es: int) -> None:
    """`es` reads what is stored once on `en`, and only its own language-specific prices."""
    market.add(price(product(en), 1, "10.00"))
    market.add(price(product(es), 2, "7.00", language_agnostic=False))  # the same key
    market.add(price(product(en), 1, "5.00", LOW, language_agnostic=False))

    assert market.shape(en) == [(LOW, [(1, "5.00")]), (TREND, [(1, "10.00")])]
    assert [s.values[0].language_agnostic for s in market.prices(en)] == [False, True]
    (trend,) = market.prices(es)  # no LOW: that one is a price of the English card
    assert shape([trend]) == [(TREND, [(1, "10.00"), (2, "7.00")])]
    assert [value.language_agnostic for value in trend.values] == [True, False]
    assert [value.owner for value in trend.values] == [product(en), product(es)]


def test_a_key_that_only_a_sibling_stores_is_listed_for_every_language(market: Market) -> None:
    es = market.single(Language.ES)  # priced before `en` was imported, so it is the anchor
    market.add(price(product(es), 1, "7.00", AVG7))
    en = market.single(Language.EN)
    market.add(price(product(en), 1, "10.00"))
    expected = [(AVG7, [(1, "7.00")]), (TREND, [(1, "10.00")])]
    assert market.shape(en) == market.shape(es) == expected
    assert market.prices(en) == market.prices(es)


@pytest.mark.parametrize("language_agnostic", [True, False])
def test_a_linked_candidates_history_is_the_products(
    market: Market, en: int, es: int, language_agnostic: bool
) -> None:
    waiting = market.candidate()
    market.add(price(candidate(waiting), 1, "7.00", AVG7, language_agnostic=language_agnostic))
    market.add(price(product(en), 2, "10.00"))
    trend = (TREND, [(2, "10.00")])
    assert market.shape(en) == market.shape(es) == [trend]  # still open
    market.link(waiting, en)
    linked = [(AVG7, [(1, "7.00")]), trend]  # a key that only the candidate has
    assert market.shape(en) == linked
    assert market.shape(es) == (linked if language_agnostic else [trend])
    assert market.shape(en, HistoryFilter(windows=frozenset({7}))) == linked[:1]


@pytest.mark.parametrize("status", [CandidateStatus.OPEN, CandidateStatus.REJECTED])
def test_an_unlinked_candidates_history_stays_out(
    market: Market, en: int, es: int, status: CandidateStatus
) -> None:
    waiting = market.candidate()
    market.add(price(candidate(waiting), 1))
    market.set_status(waiting, status)
    assert market.prices(en) == market.prices(es) == []


def test_one_value_per_day_by_precedence(market: Market, en: int, es: int) -> None:
    """ADR-0008 §5: own series, a sibling's, own candidates', a sibling's candidates'; inside
    one of those, the oldest. Series are created so that "the lowest ID wins" alone fails."""
    of_en = market.candidate("card:1:normal")
    of_es_1, of_es_2 = market.candidate("card:2:normal"), market.candidate("card:3:normal")
    for owner, days, amount in (
        (candidate(of_en), (1, 2, 3, 4), "40.00"),
        (candidate(of_es_1), (1, 2, 3), "31.00"),
        (candidate(of_es_2), (1, 2, 3, 5), "32.00"),
        (product(en), (2,), "20.00"),
    ):
        for day in days:
            market.add(price(owner, day, amount))
    market.add(price(product(es), 1, "10.00", language_agnostic=False))
    market.add(price(product(en), 1, "20.00"))
    market.add(price(product(en), 1, "77.00", AVG7))  # another key, which must not take part
    market.link(of_en, en)
    for candidate_id in (of_es_1, of_es_2):
        market.link(candidate_id, es)

    average = (AVG7, [(1, "77.00")])
    of_the_es_card = [(1, "10.00"), (2, "20.00"), (3, "31.00"), (4, "40.00"), (5, "32.00")]
    of_the_en_card = [(1, "20.00"), (2, "20.00"), (3, "40.00"), (4, "40.00"), (5, "32.00")]
    assert market.shape(es) == [average, (TREND, of_the_es_card)]
    assert market.shape(en) == [average, (TREND, of_the_en_card)]


def test_a_sealed_product_has_its_own_language_specific_prices(market: Market, en: int) -> None:
    box = market.sealed()
    market.add(price(product(box), 1, "49.99", language_agnostic=False))
    market.add(price(product(en), 1, "10.00"))
    (series,) = market.prices(box)
    assert shape([series]) == [(TREND, [(1, "49.99")])]
    assert series.values[0].language_agnostic is False


# -- read-only, next to a writer ----------------------------------------------------------

# Another process that holds the writer lock and has an uncommitted price, as `cmt run` has
# while it stores one. It ends when stdin closes.
WRITER = """
import sqlite3, sys
from pathlib import Path
from card_market_tracker.infrastructure.db.engine import database_path
from card_market_tracker.infrastructure.db.write_lock import writer_lock
data = Path(sys.argv[1])
with writer_lock(data):
    conn = sqlite3.connect(database_path(data), isolation_level=None)
    conn.execute("BEGIN IMMEDIATE")
    conn.execute(
        "INSERT INTO market_snapshot (series_id, day, amount_minor, observed_at, fetched_at)"
        " SELECT id, '2026-11-02', 9900, '2026-11-02T12:30:00.000000Z',"
        " '2026-11-02T12:30:00.000000Z' FROM market_series"
    )
    print("held", conn.total_changes, flush=True)
    sys.stdin.read()
    conn.execute("ROLLBACK")
    conn.close()
"""


@contextmanager
def writer_process(data: Path) -> Iterator[None]:
    writer = subprocess.Popen(
        [sys.executable, "-c", WRITER, str(data)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert writer.stdout is not None
        assert writer.stdout.readline().split() == ["held", "1"]
        yield
    finally:
        writer.communicate("")


def test_history_reads_while_writer_lock_is_held(
    market: Market, en: int, capsys: pytest.CaptureFixture[str]
) -> None:
    market.add(price(product(en), 1, "10.00"))
    with writer_process(market.data):
        assert market.shape(en) == [(TREND, [(1, "10.00")])]  # committed rows only
        shown = show(capsys, "--product", str(en))
    assert [value["day"] for value in shown["series"][0]["values"]] == ["2026-11-01"]
    assert shown["series"][0]["latest"]["day"] == "2026-11-01"


def test_a_read_needs_no_lock_of_its_own_process(
    market: Market, en: int, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Inside an open write transaction, which holds the in-process lock too."""
    monkeypatch.setattr(write_lock_module, "WRITE_LOCK_TIMEOUT_SECONDS", 0.05)
    market.add(price(product(en), 1, "10.00"))
    with writer_lock(market.data), market.uow.transaction() as repos:
        stored = repos.observations.append(price(product(en), 2, "11.00"), NOT_CHECKED)
        assert stored is StoreOutcome.STORED
        assert market.shape(en) == [(TREND, [(1, "10.00")])]
        assert len(show(capsys, "--product", str(en))["series"][0]["values"]) == 1
    assert market.shape(en) == [(TREND, [(1, "10.00"), (2, "11.00")])]


def test_one_history_is_one_consistent_read(market: Market, en: int) -> None:
    """A price stored meanwhile, which the read does not hold up, shows in the next one."""
    market.add(price(product(en), 1, "10.00"))
    with read_history(market.engine) as history:
        before = history.prices(en, ALL, NOW)
        market.add(price(product(en), 2, "11.00"))
        market.add(price(product(en), 2, "12.00", LOW))
        assert history.prices(en, ALL, NOW) == before
    assert market.shape(en) == [(LOW, [(2, "12.00")]), (TREND, [(1, "10.00"), (2, "11.00")])]


def test_a_read_changes_nothing(
    market: Market, en: int, es: int, capsys: pytest.CaptureFixture[str]
) -> None:
    waiting = market.candidate()
    market.add(price(candidate(waiting), 1))
    market.add(price(product(en), 2, "50.00"), FLAGGED)
    market.link(waiting, es)
    before = market.dump()
    assert any("market_snapshot" in line and "5000" in line for line in before)
    for product_id in (en, es):
        market.prices(product_id)
        market.prices(product_id, WITH_ANOMALIES)
        show(capsys, "--product", str(product_id), "--include-anomalies")
    with pytest.raises(UnknownProductError):
        market.prices(9999)
    assert run(capsys, "show", "--product", "9999")[0] == cli.EXIT_CONFIG
    assert market.dump() == before
    assert not (market.data / WRITER_LOCK_FILE).exists()


# -- query plan ---------------------------------------------------------------------------

CARDS = 200
EN, ES, SECOND = 10_000, 20_000, 50_000  # added to the card number: product and series IDs


def _add_bulk(market: Market) -> None:
    """Cards in en and es. Each has, for TREND and AVG7, a series of its `en` product (days 6
    to 10) and one of a candidate (days 1 to 5), linked for every fourth card, else open."""
    stamp = "2026-11-{:02}T12:30:00.000000Z".format
    cards = range(1, CARDS + 1)
    keys = ((0, TREND.price_type.value, 0), (SECOND, AVG7.price_type.value, 7))
    inserts: list[tuple[str, list[tuple[Any, ...]]]] = [
        (
            "INSERT INTO product (id, kind, set_id, language, name, first_seen_at,"
            " first_seen_source, updated_at, number, printed_number, variant)"
            " VALUES (?, 'SINGLE', ?, ?, 'X', ?, 'test', ?, ?, ?, 'NORMAL')",
            [
                (first + n, market.set_id, language, stamp(1), stamp(1), str(n), str(n))
                for first, language in ((EN, "en"), (ES, "es"))
                for n in cards
            ],
        ),
        (
            "INSERT INTO candidate_product (id, source, external_id, record, reason, status,"
            " linked_product_id, first_seen_at, last_seen_at)"
            " VALUES (?, ?, ?, '{}', 'NO_MATCH', ?, ?, ?, ?)",
            [
                (n, SOURCE, f"card:{n}", *link, stamp(1), stamp(1))
                for n in cards
                for link in [("OPEN", None) if n % 4 else ("LINKED", EN + n)]
            ],
        ),
        (
            "INSERT INTO market_series (id, source, price_type, window_days, currency, vat,"
            " language_agnostic, product_id, candidate_id, created_at)"
            " VALUES (?, ?, ?, ?, 'EUR', 'UNKNOWN', 1, ?, ?, ?)",
            [
                (shift + first + n, SOURCE, price_type, window, *owner, stamp(1))
                for shift, price_type, window in keys
                for n in cards
                for first, owner in ((0, (None, n)), (EN, (EN + n, None)))
            ],
        ),
        (
            "INSERT INTO market_snapshot (series_id, day, amount_minor, observed_at, fetched_at)"
            " VALUES (?, ?, 1000, ?, ?)",
            [
                (shift + first + n, stamp(day)[:10], stamp(day), stamp(day))
                for shift, _, _ in keys
                for n in cards
                for first, days in ((0, range(1, 6)), (EN, range(6, 11)))
                for day in days
            ],
        ),
    ]
    with market.engine.begin() as conn:
        for statement, rows in inserts:
            conn.exec_driver_sql(statement, rows)


Executed = tuple[str, Any]


def _captured_prices(
    market: Market, product_id: int, wanted: HistoryFilter
) -> tuple[list[ProductSeries], list[Executed]]:
    """The series and every query that reading them took."""
    executed: list[Executed] = []

    def capture(
        _conn: Any, _cursor: Any, statement: str, parameters: Any, _context: Any, _many: bool
    ) -> None:
        executed.append((statement, parameters))

    event.listen(market.engine, "before_cursor_execute", capture)
    try:
        found = market.prices(product_id, wanted)
    finally:
        event.remove(market.engine, "before_cursor_execute", capture)
    return found, [item for item in executed if not item[0].startswith(("BEGIN", "PRAGMA"))]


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


def test_the_product_history_uses_indexes(market: Market) -> None:
    _add_bulk(market)
    for scan in (  # the check itself finds a scan: of a table, of an alias, of an index
        "SELECT * FROM market_snapshot WHERE amount_minor = 1",
        "SELECT m.id FROM market_series AS m WHERE m.language_agnostic = 1",
        "SELECT c.linked_product_id FROM candidate_product c",
    ):
        assert len(_table_scans(market.engine, (scan, ()))) == 1, scan

    one_key = HistoryFilter(
        source=SOURCE, price_type=PriceType.MARKETPLACE_TREND, windows=frozenset({None})
    )
    one_range = replace(one_key, first_day=nov(5), last_day=nov(6))
    linked, unlinked = CARDS, CARDS - 1
    for analyzed in (False, True):
        if analyzed:
            with market.engine.begin() as conn:
                conn.exec_driver_sql("ANALYZE")
            market.engine.dispose()  # new connections plan with the new statistics
        for product_id, wanted, expected in (
            (EN + linked, ALL, {AVG7: 10, TREND: 10}),
            (ES + linked, ALL, {AVG7: 10, TREND: 10}),  # all of it through its sibling
            (EN + unlinked, ALL, {AVG7: 5, TREND: 5}),
            (EN + linked, one_key, {TREND: 10}),
            (ES + linked, one_key, {TREND: 10}),
            (ES + linked, one_range, {TREND: 2}),
        ):
            found, executed = _captured_prices(market, product_id, wanted)
            assert {series.key: len(series.values) for series in found} == expected
            assert any("market_snapshot" in statement for statement, _ in executed)
            for item in executed:
                assert _table_scans(market.engine, item) == [], (analyzed, product_id, item)


# -- cmt history --------------------------------------------------------------------------

VALUE_FIELDS = {
    "day",
    "amount",
    "currency",
    "vat",
    "observed_at",
    "fetched_at",
    "language_agnostic",
    "anomaly_reason",
    "reference",
    "lasting_move",
}


def run(capsys: pytest.CaptureFixture[str], *argv: str) -> tuple[Any, str, str]:
    """`cmt history …`: exit code, stdout and stderr. A usage error may exit by itself."""
    capsys.readouterr()
    code: Any
    try:
        code = cli.main(["history", *argv])
    except SystemExit as exc:
        code = exc.code
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def _no_number(text: str) -> NoReturn:
    raise AssertionError(f"a JSON number with decimals or an exponent: {text}")


def show(capsys: pytest.CaptureFixture[str], *argv: str) -> dict[str, Any]:
    """The one JSON object of a `cmt history show` that worked."""
    code, out, err = run(capsys, "show", *argv)
    assert code == cli.EXIT_OK, err
    payload: dict[str, Any] = json.loads(out, parse_float=_no_number)
    assert set(payload) == {"product_id", "from", "to", "include_anomalies", "series"}
    for series in payload["series"]:
        assert set(series) == {"source", "price_type", "window_days", "latest", "values"}
        assert all(set(value) == VALUE_FIELDS for value in series["values"])
        if series["latest"] is not None:
            assert set(series["latest"]) == VALUE_FIELDS | {"age_seconds"}
            assert type(series["latest"]["age_seconds"]) is int
    return payload


def errors(err: str) -> list[str]:
    """The categories of the error lines of a JSON log."""
    records = [json.loads(line) for line in err.splitlines()]
    return [record["error_category"] for record in records if record["level"] == "ERROR"]


def _read_times(value: dict[str, Any]) -> dict[str, Any]:
    """The value with its two timestamps parsed; each must state the UTC offset."""
    times = {name: datetime.fromisoformat(value[name]) for name in ("observed_at", "fetched_at")}
    assert all(moment.utcoffset() == timedelta(0) for moment in times.values())
    return value | times


def test_cli_history_show_json(
    market: Market, en: int, es: int, capsys: pytest.CaptureFixture[str]
) -> None:
    market.add(price(product(en), 1, "12.30", vat=VatBasis.INCLUDED))
    market.add(
        price(product(en), 2, "50.00", vat=VatBasis.INCLUDED),
        AnomalyVerdict(reason=AnomalyReason.ABOVE_REFERENCE, reference_minor=1230),
    )
    lasting = AnomalyVerdict(reference_minor=5, lasting_move=True)
    market.add(price(product(es), 3, "7", AVG7, language_agnostic=False), lasting)
    plain = {
        "day": "2026-11-01",
        "amount": "12.30",
        "currency": "EUR",
        "vat": "INCLUDED",
        "observed_at": at(1),
        "fetched_at": at(1, 13, 15),
        "language_agnostic": True,
        "anomaly_reason": None,
        "reference": None,
        "lasting_move": False,
    }
    flagged = plain | {
        "day": "2026-11-02",
        "amount": "50.00",
        "observed_at": at(2),
        "fetched_at": at(2, 13, 15),
        "anomaly_reason": "ABOVE_REFERENCE",
        "reference": "12.30",
    }
    own = plain | {
        "day": "2026-11-03",
        "amount": "7.00",
        "vat": "UNKNOWN",
        "observed_at": at(3),
        "fetched_at": at(3, 13, 15),
        "language_agnostic": False,
        "reference": "0.05",
        "lasting_move": True,
    }

    for options, trend_values in (([], [plain]), (["--include-anomalies"], [plain, flagged])):
        before = datetime.now(UTC)
        payload = show(capsys, "--product", str(es), *options)
        after = datetime.now(UTC)
        average, trend = payload.pop("series")
        assert payload == {
            "product_id": es,
            "from": None,
            "to": None,
            "include_anomalies": bool(options),
        }
        for series, price_type, window, values in (
            (average, "MARKETPLACE_AVG_SOLD", 7, [own]),
            (trend, "MARKETPLACE_TREND", None, trend_values),
        ):
            assert (series["source"], series["price_type"]) == (SOURCE, price_type)
            assert series["window_days"] == window
            assert [_read_times(value) for value in series["values"]] == values
            age = timedelta(seconds=series["latest"].pop("age_seconds"))
            assert _read_times(series["latest"]) == values[-1]
            second = timedelta(seconds=1)
            observed_at: Any = values[-1]["observed_at"]
            assert before - observed_at - second <= age <= after - observed_at + second


@pytest.mark.parametrize(
    ("options", "keys", "days"),
    [
        ([], IN_ORDER, (1, 2, 3, 4)),
        (["--price-type", "MARKETPLACE_TREND"], (OTHER_TREND, TREND), (1, 2, 3, 4)),
        (["--window", "7"], (AVG7,), (1, 2, 3, 4)),
        (["--window", "none"], (OTHER_TREND, AVG, LOW, TREND), (1, 2, 3, 4)),
        (["--from", "2026-11-03"], IN_ORDER, (3, 4)),
        (["--to", "2026-11-01"], IN_ORDER, (1,)),
        (["--from", "2026-11-02", "--to", "2026-11-02"], IN_ORDER, (2,)),
        (
            [
                "--price-type",
                "MARKETPLACE_AVG_SOLD",
                "--window",
                "none",
                "--from",
                "2026-11-02",
                "--to",
                "2026-11-03",
            ],
            (AVG,),
            (2, 3),
        ),
        (["--from", "2026-11-05"], IN_ORDER, ()),
        (["--price-type", "MSRP"], (), ()),
        (["--window", "365"], (), ()),
        (["--window", "1", "--price-type", "MARKETPLACE_TREND"], (), ()),
    ],
)
def test_cli_history_options(
    market: Market,
    seven_series: int,
    capsys: pytest.CaptureFixture[str],
    options: list[str],
    keys: tuple[SeriesKey, ...],
    days: tuple[int, ...],
) -> None:
    payload = show(capsys, "--product", str(seven_series), *options)
    assert [
        (s["source"], s["price_type"], s["window_days"], [v["amount"] for v in s["values"]])
        for s in payload["series"]
    ] == [
        (key.source, key.price_type.value, key.window_days, [_amount(key, d) for d in days])
        for key in keys
    ]
    assert all(series["latest"]["day"] == "2026-11-04" for series in payload["series"])
    given = dict(zip(options[::2], options[1::2], strict=True))
    assert (payload["from"], payload["to"]) == (given.get("--from"), given.get("--to"))


@pytest.mark.parametrize(
    ("amount", "currency", "printed"),
    [
        ("0.01", "EUR", "0.01"),
        ("0.1", "EUR", "0.10"),
        ("7", "EUR", "7.00"),
        ("100.00", "EUR", "100.00"),
        ("1E+3", "EUR", "1000.00"),
        ("9999999.99", "EUR", "9999999.99"),
        ("1500", "JPY", "1500"),  # no decimals
    ],
)
def test_cli_history_amounts_are_decimal_strings(
    market: Market,
    en: int,
    capsys: pytest.CaptureFixture[str],
    amount: str,
    currency: str,
    printed: str,
) -> None:
    reference = Money(Decimal(amount), currency).to_minor_units()
    market.add(
        price(product(en), 1, amount, currency=currency), AnomalyVerdict(reference_minor=reference)
    )
    (series,) = show(capsys, "--product", str(en))["series"]
    for value in (*series["values"], series["latest"]):
        assert (value["amount"], value["reference"]) == (printed, printed)
        assert value["currency"] == currency


def test_cli_history_without_prices_is_ok(
    market: Market, en: int, capsys: pytest.CaptureFixture[str]
) -> None:
    assert show(capsys, "--product", str(en))["series"] == []
    market.add(price(product(en), 1, "50.00"), FLAGGED)
    (series,) = show(capsys, "--product", str(en))["series"]
    assert (series["values"], series["latest"]) == ([], None)


# The second is the largest ID SQLite can hold; a larger one is a usage error (below).
@pytest.mark.parametrize("product_id", ["9999", str(2**63 - 1)])
def test_cli_history_unknown_product(
    market: Market, en: int, capsys: pytest.CaptureFixture[str], product_id: str
) -> None:
    market.add(price(product(en), 1))
    code, out, err = run(capsys, "show", "--product", product_id)
    assert (code, out) == (cli.EXIT_CONFIG, "")
    assert errors(err) == ["CONFIG_ERROR"]


@pytest.mark.parametrize(
    "options",
    [
        ["--from", "2026-11-03", "--to", "2026-11-02"],
        ["--from", "2026-02-30"],
        ["--to", "2026-13-01"],
        ["--from", "01/11/2026"],
        ["--from", "20261101"],  # ISO 8601 too, but not YYYY-MM-DD
        ["--from", "2026-11-1"],
        ["--to", "2026-W45-1"],
        ["--to", "2026-11-01T00:00:00"],
        ["--to", ""],
        ["--window", "0"],
        ["--window=-1"],
        ["--window", "366"],
        ["--window", "7.5"],
        ["--window", "week"],
        ["--window", ""],
        ["--price-type", "TREND"],
        ["--price-type", ""],
        ["--product", "abc"],
        ["--product", "1.0"],
        ["--product", ""],
        ["--product", "0"],
        ["--product=-1"],
        ["--product", str(2**63)],
        ["--product", str(10**30)],
    ],
    ids=" ".join,
)
def test_cli_history_bad_option_is_usage_error(
    market: Market, en: int, capsys: pytest.CaptureFixture[str], options: list[str]
) -> None:
    market.add(price(product(en), 1))
    code, out, err = run(capsys, "show", "--product", str(en), *options)  # the last one counts
    assert (code, out) == (cli.EXIT_CONFIG, "")
    assert err
    assert "Traceback" not in err


def test_cli_history_needs_a_product(market: Market, capsys: pytest.CaptureFixture[str]) -> None:
    code, out, err = run(capsys, "show")
    assert (code, out) == (cli.EXIT_CONFIG, "")
    assert "--product" in err


def test_cli_history_without_subcommand_prints_help(capsys: pytest.CaptureFixture[str]) -> None:
    code, out, _ = run(capsys)
    assert code == cli.EXIT_CONFIG
    assert "usage: cmt" in out and "history" in out


def test_cli_history_missing_database(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    data = tmp_path / "empty"
    data.mkdir()
    monkeypatch.setenv("CMT_DATA_DIR", str(data))
    code, out, err = run(capsys, "show", "--product", "1")
    assert (code, out) == (cli.EXIT_UNHEALTHY, "")
    assert errors(err) == ["STORAGE_ERROR"]
    assert list(data.iterdir()) == []  # a read creates nothing


def test_cli_history_needs_the_latest_migration(
    data_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    engine = create_db_engine(database_path(data_dir))
    migrate.downgrade(engine, "-1")
    engine.dispose()
    code, out, err = run(capsys, "show", "--product", "1")
    assert (code, out) == (cli.EXIT_UNHEALTHY, "")
    assert errors(err) == ["STORAGE_ERROR"]


def test_cli_history_show_subprocess(market: Market, en: int, tmp_path: Path) -> None:
    """A process of its own, with nothing but the JSON on stdout."""
    market.add(price(product(en), 1, "12.30"))
    result = subprocess.run(
        [sys.executable, "-m", "card_market_tracker.cli", "history", "show", "--product", str(en)],
        capture_output=True,
        text=True,
        check=False,
        cwd=tmp_path,
    )
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["series"][0]["values"][0]["amount"] == "12.30"
