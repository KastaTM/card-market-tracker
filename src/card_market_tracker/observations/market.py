"""Market observations: one source price for one canonical product (context §5.5, P02 AC-10).

Normalized from a market record, never persisted in P02 (storage is P3). A record that
matched no canonical product carries the candidate it went to instead.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal

from card_market_tracker.observations.prices import PriceType, VatBasis


@dataclass(frozen=True, kw_only=True)
class MarketObservation:
    source: str
    product_id: int | None  # the canonical product; None when the record is a candidate
    candidate_id: int | None  # the review-queue entry when no product matched
    price_type: PriceType
    window_days: int | None  # e.g. 7 for a 7-day average; None when the source states none
    amount: Decimal
    currency: str  # ISO 4217
    vat: VatBasis
    observed_at: datetime  # UTC, as the source states it
    fetched_at: datetime  # UTC, when CMT read it
    # The source prices the product across languages (Cardmarket): the same price is
    # observed for each language's canonical product (Owner, OD-07 follow-up, 2026-12-14).
    language_agnostic: bool

    def __post_init__(self) -> None:
        if (self.product_id is None) == (self.candidate_id is None):
            raise ValueError("an observation names exactly one of product or candidate")
        if self.amount <= 0:
            raise ValueError("an observation's amount is positive")
        for moment in (self.observed_at, self.fetched_at):
            if moment.utcoffset() != timedelta(0):
                raise ValueError("observation times are UTC")
