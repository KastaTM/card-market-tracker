"""The observation store as the domain sees it (ADR-0008, P03 AC-04).

Stored prices form series: one owner (a canonical product or a review-queue candidate)
and one key (source, price type, window). A series holds at most one value per UTC day
of `observed_at`. Everything here works on the **logical series** of an owner and key
(ADR-0008 §5), which can span several stored ones: a language-agnostic price is stored
once for every language's product, and a candidate's history follows it when it links.

The SQL implementation lives in `infrastructure.db.observations`. The caller owns the
transaction, as with the catalog repositories.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import date, datetime
from enum import StrEnum
from typing import Protocol

from card_market_tracker.catalog.money import Money
from card_market_tracker.catalog.repositories import CatalogRepositories
from card_market_tracker.observations.market import MarketObservation, check_window_days
from card_market_tracker.observations.prices import PriceType, VatBasis


class AnomalyReason(StrEnum):
    """Why a value was flagged `ANOMALOUS_INPUT` (ADR-0008 §7)."""

    ABOVE_REFERENCE = "ABOVE_REFERENCE"
    BELOW_REFERENCE = "BELOW_REFERENCE"


class StoreOutcome(StrEnum):
    """What `append` did with a value; the run log counts each one."""

    STORED = "stored"
    UNCHANGED = "unchanged"  # that day already holds this amount
    CONFLICTING = "conflicting"  # that day holds another amount, which stays


class SeriesMismatchError(ValueError):
    """A breaking change at the source, never a conversion and never a second series: a
    currency or VAT basis that differs from any stored series of the logical one, a linked
    candidate's included, or a language scope that differs from the owner's own series."""


class UnknownProductError(ValueError):
    """No canonical product has this ID."""


class NotASingleError(ValueError):
    """A language-agnostic price on a product that is not a single: no ADR defines which
    sealed products are the same one in another language."""


@dataclass(frozen=True)
class SeriesKey:
    source: str
    price_type: PriceType
    window_days: int | None  # None when the source states no window

    def __post_init__(self) -> None:
        check_window_days(self.window_days)


@dataclass(frozen=True, kw_only=True)
class SeriesOwner:
    product_id: int | None = None
    candidate_id: int | None = None

    def __post_init__(self) -> None:
        if (self.product_id is None) == (self.candidate_id is None):
            raise ValueError("a series has exactly one owner: a product or a candidate")


@dataclass(frozen=True, kw_only=True)
class AnomalyVerdict:
    """The outcome of the anomaly check, stored with the value and never revised.

    `reference_minor` is the amount compared against, in minor units; None means the
    value was not checked, because there was not enough history."""

    reason: AnomalyReason | None = None
    reference_minor: int | None = None
    lasting_move: bool = False

    def __post_init__(self) -> None:
        if self.reason is not None and self.lasting_move:
            raise ValueError("a lasting move is accepted, so it is not flagged")
        if (self.reason is not None or self.lasting_move) and self.reference_minor is None:
            raise ValueError("a flagged value or a lasting move needs its reference")
        if self.reference_minor is not None and self.reference_minor <= 0:
            raise ValueError("a reference amount is positive")


NOT_CHECKED = AnomalyVerdict()


@dataclass(frozen=True, kw_only=True)
class StoredObservation:
    series_id: int
    owner: SeriesOwner  # of the stored series, not always the one asked for
    key: SeriesKey
    language_agnostic: bool
    money: Money
    vat: VatBasis
    observed_at: datetime  # UTC, as the source states it
    fetched_at: datetime  # UTC, when CMT read it
    verdict: AnomalyVerdict

    @property
    def day(self) -> date:
        return self.observed_at.date()


@dataclass(frozen=True)
class Anchors:
    """The product whose series takes a language-agnostic price, per key.

    `mismatched` are the products that are not the same card as the first one in another
    language: the catalog and its mappings disagree, and they will not see the price."""

    by_key: Mapping[SeriesKey, int]
    mismatched: tuple[int, ...] = ()


class ObservationRepository(Protocol):
    """Append-only: no method changes or deletes a stored value."""

    def anchors(
        self,
        products: Sequence[int],
        keys: Iterable[SeriesKey],
        *,
        record: str | None = None,
    ) -> Anchors:
        """Where the language-agnostic prices of one card printing go.

        `products` are the canonical products the printing resolved to, in catalog
        language order. The anchor is the one that already owns the series, else the
        first. `record` is the source record's external ID, for the mismatch log.
        `NotASingleError` when the first product is not a single."""
        ...

    def history(
        self, owner: SeriesOwner, key: SeriesKey, first_day: date, last_day: date
    ) -> list[StoredObservation]:
        """The logical series, oldest first, both days included: one value per day, the
        flagged ones too (ADR-0008 §5 says which stored row wins a day).

        For a candidate it is the candidate's own series, whatever its status. An unknown
        owner is a `ValueError`; a known one without prices gives an empty list."""
        ...

    def append(self, observation: MarketObservation, verdict: AnomalyVerdict) -> StoreOutcome:
        """Store the value unless its logical series already holds that day.

        The comparison ignores the language scope: a language-specific price is compared
        with a language-agnostic one that already holds the day.

        `ValueError`, a caller's mistake: an unknown owner, a candidate that is not `OPEN`,
        or a language-agnostic price on a product that is not the anchor or not a single.
        `SeriesMismatchError`: see that class."""
        ...


@dataclass(frozen=True)
class MarketRepositories(CatalogRepositories):
    """The catalog repositories plus the observation store, bound to one transaction."""

    observations: ObservationRepository


class MarketUnitOfWork(Protocol):
    def transaction(self) -> AbstractContextManager[MarketRepositories]:
        """Repositories in one transaction: commit when the block ends, roll back on error."""
        ...
