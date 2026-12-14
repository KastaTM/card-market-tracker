"""Ingestion models of `docs/data-contracts/market-tcgdex-market-v1.md` (P02 AC-09).

The `pricing.cardmarket` block of `GET /v2/{lang}/cards/{id}` is untrusted: it is
validated here and only `MarketPrice` records cross the boundary. Prices are JSON
numbers parsed to `Decimal` (never kept as `float`), in EUR only: Cardmarket prices
in EUR, so any other unit is a schema change. `null` or `0` means "no price" and
yields no record. A card with no `cardmarket` block is not listed there: no records,
not an error (a run that finds no price at all is `EMPTY_RESULT`, INC-02-06). The
`tcgplayer` block (USD) is ignored. Size is never judged here: flagging an absurd
price `ANOMALOUS_INPUT` is P3 (context §6.3).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    PositiveInt,
    TypeAdapter,
)

from card_market_tracker.infrastructure.sources.tcgdex.contract import TcgdexId, _validate
from card_market_tracker.market.prices import PriceType, VatBasis

CARDMARKET_CURRENCY = "EUR"
_ISO_4217 = re.compile(r"[A-Z]{3}")
Printing = Literal["normal", "holo"]


def _price(value: object) -> Decimal | None:
    if value is None:
        return None
    # A JSON number only: a string or boolean price is a schema change.
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise ValueError("expected a JSON number or null")
    amount = Decimal(str(value))  # shortest repr: 0.17 stays 0.17, never 0.1700000000000000122
    if not amount.is_finite() or amount < 0:
        raise ValueError("expected a finite, non-negative price")
    return None if amount == 0 else amount  # `trend-holo: 0` on a card with no holo


def _currency(value: str) -> str:
    if not _ISO_4217.fullmatch(value):
        raise ValueError("expected an ISO 4217 currency code")
    if value != CARDMARKET_CURRENCY:
        raise ValueError("Cardmarket prices are EUR: another currency is a schema change")
    return value


Price = Annotated[Decimal | None, BeforeValidator(_price)]
Currency = Annotated[str, AfterValidator(_currency)]


class _Strict(BaseModel):
    model_config = ConfigDict(strict=True, extra="ignore", frozen=True)


class CardmarketPricing(_Strict):
    """Required keys may hold `null` (no price); the `-holo` keys may also be absent."""

    updated: AwareDatetime
    unit: Currency
    idProduct: PositiveInt
    avg: Price
    low: Price
    trend: Price
    avg1: Price
    avg7: Price
    avg30: Price
    avg_holo: Price = Field(default=None, alias="avg-holo")
    low_holo: Price = Field(default=None, alias="low-holo")
    trend_holo: Price = Field(default=None, alias="trend-holo")
    avg1_holo: Price = Field(default=None, alias="avg1-holo")
    avg7_holo: Price = Field(default=None, alias="avg7-holo")
    avg30_holo: Price = Field(default=None, alias="avg30-holo")


class _PricingBlock(_Strict):
    cardmarket: CardmarketPricing | None = None


class CardPricing(_Strict):
    """Only what this contract reads of a card payload."""

    id: TcgdexId
    pricing: _PricingBlock | None = None


# Cardmarket field -> (price type, window in days). `avg` has no stated window.
FIELDS: dict[str, tuple[PriceType, int | None]] = {
    "low": (PriceType.MARKETPLACE_LOWEST, None),
    "trend": (PriceType.MARKETPLACE_TREND, None),
    "avg": (PriceType.MARKETPLACE_AVG_SOLD, None),
    "avg1": (PriceType.MARKETPLACE_AVG_SOLD, 1),
    "avg7": (PriceType.MARKETPLACE_AVG_SOLD, 7),
    "avg30": (PriceType.MARKETPLACE_AVG_SOLD, 30),
}


@dataclass(frozen=True)
class MarketPrice:
    """One price of one Cardmarket product printing, as the source states it."""

    card_id: str  # TCGdex card id; the same product in every language
    id_product: int  # Cardmarket product id
    printing: Printing  # `holo` = the `-holo` keys (holo or reverse-holo printing)
    price_type: PriceType
    window_days: int | None
    amount: Decimal
    currency: str
    observed_at: datetime  # Cardmarket's `updated`, UTC
    vat: VatBasis = VatBasis.UNKNOWN  # stated by no source (docs/sources/tcgdex-market.md)


_CARD_PRICING = TypeAdapter(CardPricing)
PRINTINGS: tuple[tuple[Printing, str], ...] = (("normal", ""), ("holo", "_holo"))


def parse_card_prices(payload: str | bytes) -> tuple[MarketPrice, ...]:
    """The EUR prices of one card payload; `InvalidPayload` on a contract violation."""
    card: CardPricing = _validate(_CARD_PRICING, payload)
    block = card.pricing.cardmarket if card.pricing is not None else None
    if block is None:
        return ()
    prices = []
    for printing, suffix in PRINTINGS:
        for field, (price_type, window) in FIELDS.items():
            amount = getattr(block, field + suffix)
            if amount is None:
                continue
            prices.append(
                MarketPrice(
                    card_id=card.id,
                    id_product=block.idProduct,
                    printing=printing,
                    price_type=price_type,
                    window_days=window,
                    amount=amount,
                    currency=block.unit,
                    observed_at=block.updated,
                )
            )
    return tuple(prices)
