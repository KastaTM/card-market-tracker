"""The read side of the observation store (P03 AC-07, ADR-0008 §8).

Every client reads prices through `PriceHistory` (context §6.2): the CLI today, a
dashboard later. It answers per logical series, so a client never sees which stored row
a value came from, and flagged values stay out unless they are asked for. The SQL
implementation is `infrastructure.db.observations.read_history`.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Protocol

from card_market_tracker.observations.market import check_window_days
from card_market_tracker.observations.prices import PriceType
from card_market_tracker.observations.store import SeriesKey, StoredObservation


@dataclass(frozen=True, kw_only=True)
class HistoryFilter:
    """Which prices to return; every default means "no restriction"."""

    source: str | None = None
    price_type: PriceType | None = None
    windows: frozenset[int | None] | None = None  # `{None}` asks for prices with no window
    first_day: date | None = None  # UTC days of `observed_at`, both included
    last_day: date | None = None
    include_anomalies: bool = False

    def __post_init__(self) -> None:
        for window in self.windows or ():
            check_window_days(window)
        if (
            self.first_day is not None
            and self.last_day is not None
            and self.first_day > self.last_day
        ):
            raise ValueError(f"the range starts after it ends: {self.first_day} > {self.last_day}")


@dataclass(frozen=True)
class LatestValue:
    observation: StoredObservation
    # Since the source's own timestamp, not since the fetch. Negative for a few minutes when
    # the source's clock is ahead: a fetch accepts up to 10 minutes (ADR-0008 §2).
    age: timedelta


@dataclass(frozen=True)
class ProductSeries:
    """One logical series of a product.

    `values` are inside the asked range, oldest first, at most one per day. `latest` is the
    newest value of the whole series, whatever the range; None when every one is flagged
    and anomalies were not asked for."""

    key: SeriesKey
    values: tuple[StoredObservation, ...]
    latest: LatestValue | None


class PriceHistory(Protocol):
    def prices(self, product_id: int, wanted: HistoryFilter, now: datetime) -> list[ProductSeries]:
        """The product's series that match, ordered by source, price type and window (no
        window first). A product with no prices gives an empty list; an unknown one is an
        `UnknownProductError`. `now` is UTC and only serves the ages."""
        ...
