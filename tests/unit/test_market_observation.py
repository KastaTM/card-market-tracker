"""INC-02-06: `MarketObservation` invariants (observations domain, P02 AC-10)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

import pytest

from card_market_tracker.observations.market import MarketObservation
from card_market_tracker.observations.prices import PriceType, VatBasis

NOW = datetime(2026, 12, 14, 12, 30, tzinfo=UTC)


def observation(**changes: Any) -> MarketObservation:
    fields: dict[str, Any] = {
        "source": "tcgdex-market",
        "product_id": 1,
        "candidate_id": None,
        "price_type": PriceType.MARKETPLACE_TREND,
        "window_days": None,
        "amount": Decimal("0.16"),
        "currency": "EUR",
        "vat": VatBasis.UNKNOWN,
        "observed_at": NOW,
        "fetched_at": NOW,
        "language_agnostic": True,
    }
    return MarketObservation(**(fields | changes))


def test_a_valid_observation() -> None:
    assert observation().amount == Decimal("0.16")
    assert observation(product_id=None, candidate_id=7).candidate_id == 7


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"product_id": None}, "exactly one"),
        ({"candidate_id": 3}, "exactly one"),
        ({"amount": Decimal("0")}, "positive"),
        ({"window_days": 0}, "window_days"),
        ({"window_days": -1}, "window_days"),
        ({"window_days": 366}, "window_days"),
        ({"observed_at": NOW.astimezone(timezone(timedelta(hours=2)))}, "UTC"),
        ({"fetched_at": NOW.replace(tzinfo=None)}, "UTC"),
    ],
)
def test_invalid_observations_are_refused(changes: dict[str, Any], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        observation(**changes)
