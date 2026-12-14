"""INC-02-05 (AC-09): `docs/data-contracts/market-tcgdex-market-v1.md`.

The Cardmarket EUR block of a TCGdex card (`pricing.cardmarket`) parses into
price records tagged with a §5.5 price type; prices are `Decimal`, never `float`.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from card_market_tracker.infrastructure.sources.tcgdex.contract import InvalidPayload
from card_market_tracker.infrastructure.sources.tcgdex.pricing import (
    MarketPrice,
    parse_card_prices,
)
from card_market_tracker.observations.prices import PriceType, VatBasis

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "market" / "tcgdex-market"


def load(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


def by_key(prices: tuple[MarketPrice, ...]) -> dict[tuple[str, PriceType, int | None], Decimal]:
    return {(p.printing, p.price_type, p.window_days): p.amount for p in prices}


def test_price_is_decimal_with_currency() -> None:
    prices = parse_card_prices(load("card-sv03.5-001-en.json"))
    assert prices
    for price in prices:
        assert type(price.amount) is Decimal
        assert price.currency == "EUR"
        assert price.vat is VatBasis.UNKNOWN  # no source states the VAT basis
        assert price.observed_at == datetime(2026, 12, 14, 12, 29, 57, 818000, tzinfo=UTC)
        assert (price.card_id, price.id_product) == ("sv03.5-001", 733596)
    keys = by_key(prices)
    assert keys[("base", PriceType.MARKETPLACE_TREND, None)] == Decimal("0.16")
    assert keys[("base", PriceType.MARKETPLACE_LOWEST, None)] == Decimal("0.02")
    assert keys[("base", PriceType.MARKETPLACE_AVG_SOLD, None)] == Decimal("0.17")
    assert keys[("base", PriceType.MARKETPLACE_AVG_SOLD, 30)] == Decimal("0.15")
    assert keys[("foil", PriceType.MARKETPLACE_TREND, None)] == Decimal("0.43")
    assert len(prices) == 12  # 6 base + 6 foil


def test_every_price_carries_a_section_5_5_type() -> None:
    types = {p.price_type for p in parse_card_prices(load("card-sv03.5-001-en.json"))}
    assert types == {
        PriceType.MARKETPLACE_LOWEST,
        PriceType.MARKETPLACE_TREND,
        PriceType.MARKETPLACE_AVG_SOLD,
    }


def test_null_and_zero_mean_no_price() -> None:
    """`avg-holo: null` and `trend-holo: 0` on a card with no holo printing: no record."""
    prices = parse_card_prices(load("card-sv03.5-199-en.json"))
    assert {p.printing for p in prices} == {"base"}
    assert by_key(prices)[("base", PriceType.MARKETPLACE_TREND, None)] == Decimal("314.49")


def test_cardmarket_prices_are_the_same_product_in_every_language() -> None:
    """Cardmarket prices a single across languages: ES and EN carry the same product."""
    en = parse_card_prices(load("card-sv03.5-001-en.json"))
    es = parse_card_prices(load("card-sv03.5-001-es.json"))
    assert {p.id_product for p in en} == {p.id_product for p in es} == {733596}
    assert by_key(en) == by_key(es)


def test_all_null_prices_give_no_records() -> None:
    assert parse_card_prices(load("all-null-prices.json")) == ()


def test_observed_at_is_converted_to_utc() -> None:
    payload = mutate(lambda block: block.update(updated="2026-12-14T14:29:57+02:00"))
    (first, *_) = parse_card_prices(payload)
    assert first.observed_at.utcoffset() == timedelta(0)
    assert first.observed_at == datetime(2026, 12, 14, 12, 29, 57, tzinfo=UTC)


def mutate(change: Callable[[dict[str, Any]], object], root: bool = False) -> bytes:
    card = json.loads(load("card-sv03.5-001-en.json"))
    change(card if root else card["pricing"]["cardmarket"])
    return json.dumps(card).encode()


@pytest.mark.parametrize(
    ("change", "root", "problem"),
    [
        (lambda b: b.update(unit=None), False, "pricing.cardmarket.unit"),
        (lambda b: b.update(idProduct=None), False, "pricing.cardmarket.idProduct"),
        (lambda b: b.update(low=True), False, "pricing.cardmarket.low"),
        (lambda b: b.update(low=0.123), False, "pricing.cardmarket.low"),  # not cents
        (lambda b: b.pop("avg"), False, "pricing.cardmarket.avg: missing"),
        (lambda b: b.update(updated="2026-12-14T12:29:57"), False, "pricing.cardmarket.updated"),
        (lambda c: c.update(pricing=None), True, "<root>: value_error"),
        (lambda c: c["pricing"].update(cardmarket=None), True, "pricing: value_error"),
    ],
)
def test_more_contract_violations(
    change: Callable[[dict[str, Any]], object], root: bool, problem: str
) -> None:
    with pytest.raises(InvalidPayload) as error:
        parse_card_prices(mutate(change, root))
    assert problem in str(error.value)


def test_non_finite_price_is_rejected() -> None:
    payload = load("card-sv03.5-001-en.json").replace(b'"trend": 0.16', b'"trend": 1e400')
    with pytest.raises(InvalidPayload, match=r"pricing\.cardmarket\.trend"):
        parse_card_prices(payload)


@pytest.mark.parametrize("raw", [b"1e30", b"1" + b"0" * 39, b"10000000000000000"])
def test_price_above_the_storable_bound_is_rejected(raw: bytes) -> None:
    """RW-01: a huge number is a contract violation (`InvalidPayload`), never a raw
    `decimal` error, and the message never carries the value."""
    payload = load("card-sv03.5-001-en.json").replace(b'"trend": 0.16', b'"trend": ' + raw)
    with pytest.raises(InvalidPayload, match=r"pricing\.cardmarket\.trend") as error:
        parse_card_prices(payload)
    assert raw.decode() not in str(error.value)


def test_empty_body_is_rejected() -> None:
    with pytest.raises(InvalidPayload, match="id: missing"):
        parse_card_prices(load("empty-body.json"))


@pytest.mark.parametrize("name", ["no-cardmarket.json", "no-pricing.json"])
def test_card_without_a_cardmarket_block_has_no_prices(name: str) -> None:
    """TCGdex omits a provider when the card is not listed there: not an error per card."""
    assert parse_card_prices(load(name)) == ()


@pytest.mark.parametrize(
    ("name", "problem"),
    [
        ("missing-unit.json", "pricing.cardmarket.unit: missing"),
        ("null-updated.json", "pricing.cardmarket.updated"),
        ("price-as-string.json", "pricing.cardmarket.trend"),
        ("non-eur.json", "pricing.cardmarket.unit"),
        ("non-iso-currency.json", "pricing.cardmarket.unit"),
        ("negative-price.json", "pricing.cardmarket.low"),
        ("malformed.json", "json_invalid"),
    ],
)
def test_contract_violations_are_rejected(name: str, problem: str) -> None:
    with pytest.raises(InvalidPayload, match="contract violation") as error:
        parse_card_prices(load(name))
    assert problem in str(error.value)


def test_violation_message_never_carries_the_input_value() -> None:
    with pytest.raises(InvalidPayload) as error:
        parse_card_prices(load("non-iso-currency.json"))
    assert "Euro" not in str(error.value)


def test_absurd_price_parses_and_is_left_to_anomaly_detection() -> None:
    """A positive, finite price is never rejected for its size here: flagging it
    `ANOMALOUS_INPUT` is P3 (context §6.3); the contract only keeps it exact."""
    keys = by_key(parse_card_prices(load("absurd-price.json")))
    assert keys[("base", PriceType.MARKETPLACE_TREND, None)] == Decimal("9999999.99")


def test_fixtures_are_small() -> None:
    assert all(path.stat().st_size < 4_000 for path in FIXTURES.iterdir())
