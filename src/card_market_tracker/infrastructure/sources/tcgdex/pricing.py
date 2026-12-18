"""Ingestion models of `docs/data-contracts/market-tcgdex-market-v1.md` (P02 AC-09).

The `pricing.cardmarket` block of `GET /v2/{lang}/cards/{id}` is untrusted: it is
validated here and only `MarketPrice` records cross the boundary. Prices are JSON
numbers parsed to `Decimal` (never kept as `float`), in EUR only: Cardmarket prices in
EUR, so any other unit is a schema change, and in cents: a price with more than two
decimals is rejected, so no accepted price can lose precision on its way through the
JSON float. `null` or `0` means "no price" and yields no record. A card with no
`cardmarket` block is not listed there: no records, not an error (a run that finds no
price at all is `EMPTY_RESULT`, INC-02-06). The `tcgplayer` block (USD) is ignored. An
explicit `pricing: null` is a schema change; `cardmarket: null` (seen live) means not
listed, like an absent block. `updated` is TCGdex's timestamp for the block (it differs
by seconds between the `en` and `es` payloads of one card), not a verified Cardmarket
refresh time; INC-02-06 adds the fetch time. Size is never judged here: an absurd price
is flagged `ANOMALOUS_INPUT` before it is stored (`observations/anomaly.py`).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    PositiveInt,
    TypeAdapter,
    model_validator,
)

from card_market_tracker.infrastructure.sources.tcgdex.contract import TcgdexId, validate_payload
from card_market_tracker.observations.prices import PriceType, VatBasis

CARDMARKET_CURRENCY = "EUR"
_ISO_4217 = re.compile(r"[A-Z]{3}")
# `base`: the card's own printing (holo on a holo rare); `foil`: the `-holo` keys, the extra
# foil printing (usually reverse holo). Resolved to catalog variants in INC-02-06.
Printing = Literal["base", "foil"]
CENT = Decimal("0.01")
# Storable bound, not a plausibility check: the store keeps minor units in a SQLite INTEGER
# (int64, about 9.2e18 cents). Judging an absurd price is `observations/anomaly.py`.
MAX_PRICE = Decimal(10) ** 16


def _price(value: object) -> Decimal | None:
    if value is None:
        return None
    # A JSON number only: a string or boolean price is a schema change.
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise ValueError("expected a JSON number or null")
    try:
        amount = Decimal(str(value))  # shortest repr: 0.17 stays 0.17, never 0.17000000000000001
        if not amount.is_finite() or amount < 0:
            raise ValueError("expected a finite, non-negative price")
        if amount >= MAX_PRICE:  # checked first: `quantize` fails past 28 digits
            raise ValueError("price above the storable bound")
        if amount != amount.quantize(CENT):
            raise ValueError("expected a price in cents (at most two decimals)")
    except ArithmeticError:  # any other `decimal` failure is a contract violation too
        raise ValueError("not a representable price") from None
    return None if amount == 0 else amount  # `trend-holo: 0` on a card with no holo


def _currency(value: str) -> str:
    if not _ISO_4217.fullmatch(value):
        raise ValueError("expected an ISO 4217 currency code")
    if value != CARDMARKET_CURRENCY:
        raise ValueError("Cardmarket prices are EUR: another currency is a schema change")
    return value


def _aware_datetime(value: object) -> datetime:
    # Parsed here: the null checks below run in Python mode, where a strict datetime
    # refuses JSON text (same approach as the catalog contract's dates).
    if not isinstance(value, str):
        raise ValueError("expected an ISO-8601 datetime string")
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        raise ValueError("expected an ISO-8601 datetime string") from None
    if parsed.utcoffset() is None:
        raise ValueError("expected a datetime with a UTC offset")
    return parsed


Price = Annotated[Decimal | None, BeforeValidator(_price)]
AwareTime = Annotated[datetime, BeforeValidator(_aware_datetime)]
Currency = Annotated[str, AfterValidator(_currency)]


class _Strict(BaseModel):
    model_config = ConfigDict(strict=True, extra="ignore", frozen=True)


class CardmarketPricing(_Strict):
    """Required keys may hold `null` (no price); the `-holo` keys may also be absent."""

    updated: AwareTime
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


class _NoNullBlock(_Strict):
    @model_validator(mode="before")
    @classmethod
    def _no_null_blocks(cls, data: object) -> object:
        # An explicit `pricing: null` is a schema change (AC-09). `cardmarket: null` is
        # how TCGdex marks a card not listed on Cardmarket (seen live on sv06.5-095..099,
        # 2026-12-14): like an absent block, no prices.
        if isinstance(data, dict):
            nulls = sorted(k for k in ("pricing",) if k in data and data[k] is None)
            if nulls:
                raise ValueError(f"unexpected null in {', '.join(nulls)}")
        return data


class _PricingBlock(_NoNullBlock):
    cardmarket: CardmarketPricing | None = None


class CardPricing(_NoNullBlock):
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
    printing: Printing
    price_type: PriceType
    window_days: int | None
    amount: Decimal
    currency: str
    observed_at: datetime  # the block's `updated` (TCGdex time, not verified), in UTC
    vat: VatBasis = VatBasis.UNKNOWN  # stated by no source (docs/sources/tcgdex-market.md)


_CARD_PRICING = TypeAdapter(CardPricing)
PRINTINGS: tuple[tuple[Printing, str], ...] = (("base", ""), ("foil", "_holo"))


def parse_card_prices(payload: str | bytes) -> tuple[MarketPrice, ...]:
    """The EUR prices of one card payload; `InvalidPayload` on a contract violation."""
    card: CardPricing = validate_payload(_CARD_PRICING, payload)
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
                    observed_at=block.updated.astimezone(UTC),
                )
            )
    return tuple(prices)
