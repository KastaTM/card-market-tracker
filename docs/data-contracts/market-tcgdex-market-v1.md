# Market: TCGdex card pricing (Cardmarket EUR) — V1

| | |
|---|---|
| Status | Active |
| Boundary | TCGdex REST API `pricing.cardmarket` of `GET /v2/{lang}/cards/{id}` → market ingestion (`infrastructure/sources/tcgdex/pricing.py`) → `MarketPrice` records |
| Supersedes | none |
| Revised | 2026-12-14, still V1 (INC-02-06 live run): `cardmarket: null` means not listed, like an absent block; accepting more is not breaking |
| Contract tests | [`tests/contract/test_market_tcgdex_market_contract.py`](../../tests/contract/test_market_tcgdex_market_contract.py), fixtures in [`tests/fixtures/market/tcgdex-market/`](../../tests/fixtures/market/tcgdex-market/) |

## Purpose
The first market source (OD-07, Owner 2026-12-14: option 3, TCGdex pricing now, the Cardmarket price guide later if its terms allow it). TCGdex re-serves Cardmarket's daily EUR reference prices for singles inside each card payload. This contract fixes what is read from that block and how each value becomes a typed price ([context §5.5](../context.md#55-price-types)). Source terms and the Owner's risk acceptance: [`sources/tcgdex-market.md`](../sources/tcgdex-market.md). The HTTP client, watchlist and CLI are INC-02-06; storing observations is P3.

## Schema
Only `id` and `pricing.cardmarket` are read; every other field of the card payload (the catalog contract's fields, the `tcgplayer` USD block) is ignored here.

| Field | Type | Required | Rules (units, currency, timezone, enum values) |
|---|---|---|---|
| `id` | string | yes | TCGdex card id, same safety rules as [catalog-tcgdex-v1](catalog-tcgdex-v1.md) |
| `pricing` | object | no | absent = no prices; an explicit `null` is rejected |
| `pricing.cardmarket` | object or `null` | no | absent or `null` = the card is not listed on Cardmarket: no prices, not an error (`null` seen live on `sv06.5-095`…`099`, 2026-12-14, INC-02-06) |
| `pricing.cardmarket.updated` | ISO-8601 datetime with offset | yes, not null | TCGdex's timestamp for the block, converted to UTC as `observed_at`. Not a verified Cardmarket refresh time: the `en` and `es` payloads of one card differ by seconds (2026-12-14). INC-02-06 adds the fetch time |
| `pricing.cardmarket.unit` | string | yes, not null | ISO 4217 (`[A-Z]{3}`) and exactly `EUR` |
| `pricing.cardmarket.idProduct` | integer > 0 | yes, not null | Cardmarket product id; the same for every language of a card (verified on `sv03.5-001` `en`/`es`, 2026-12-14) |
| `avg`, `low`, `trend`, `avg1`, `avg7`, `avg30` | JSON number or `null` | yes (key present) | `Decimal`, ≥ 0, finite, in cents (at most 2 decimals); `null` or `0` = no price |
| `avg-holo`, `low-holo`, `trend-holo`, `avg1-holo`, `avg7-holo`, `avg30-holo` | JSON number or `null` | no | same rules; the extra foil printing (usually reverse holo) |

Each non-null, non-zero value becomes one `MarketPrice`:

| Source field | `price_type` (§5.5) | `window_days` |
|---|---|---|
| `low` | `MARKETPLACE_LOWEST` | none |
| `trend` | `MARKETPLACE_TREND` | none |
| `avg` | `MARKETPLACE_AVG_SOLD` | none (window not stated) |
| `avg1`, `avg7`, `avg30` | `MARKETPLACE_AVG_SOLD` | 1, 7, 30 |

`MarketPrice` = `card_id`, `id_product`, `printing` (`base` for the card's own printing, holo included on a holo rare; `foil` for the `-holo` keys), `price_type`, `window_days`, `amount` (`Decimal`), `currency` (`EUR`), `observed_at` (UTC), `vat` (`UNKNOWN`: no source states the VAT basis). The mapping of `avg*` to `MARKETPLACE_AVG_SOLD` follows SPIKE-02-01; Cardmarket's own field definitions were not readable (**not verified**).

## Validation and failure
- **Rejected (`InvalidPayload`, logged as `INVALID_PAYLOAD`)**: malformed JSON or an empty object; a missing required key; `null` in `updated`, `unit` or `idProduct`, or an explicit `null` `pricing` block; an `updated` without a UTC offset; a price that is not a JSON number (a string, a boolean), is negative or not finite, has more than two decimals (so no accepted price loses precision through the JSON float), or is 10^16 EUR or more (the storable bound: minor units must fit the 64-bit integer P3 stores; any other `decimal` arithmetic failure is rejected the same way); a `unit` that is not ISO 4217; any unit other than `EUR` (a currency change is a schema change, never converted). The error lists field paths and error types only, never the input values.
- **Not an error**: a card with no `pricing` block, or with `cardmarket` absent or `null` (TCGdex omits or nulls a provider when the card is not listed); a card whose prices are all `null` or `0`. Both yield no records. A whole run that yields no price at all is `EMPTY_RESULT` (the runner's zero-items rule, INC-02-06).
- **Absurd values**: below the storable bound, a positive, finite price is never rejected for its size (e.g. `9999999.99`). Flagging it `ANOMALOUS_INPUT` is P3 ([context §6.3](../context.md#63-data-quality-and-price-confidence)); this contract only keeps it exact.
- **Pagination**: none; one request per card.
- **Stock semantics**: none in this block (reference prices, not listings).

## Mapping and open points
- **Language (decided, Owner 2026-12-14, option A):** Cardmarket prices a single across languages, so INC-02-06 observes the price for every language's canonical product the catalog holds, marked `language_agnostic` ([`sources/tcgdex-market.md`](../sources/tcgdex-market.md)).
- **Printing (INC-02-06):** `base` resolves to the card's `normal` or `holo` flag, `foil` to `reverse`; none or both → candidate `INCOMPLETE_KEY` / `AMBIGUOUS`.
- **Fetch time (INC-02-06):** each `MarketObservation` also carries `fetched_at` (UTC).
- **Snapshot key (P3):** several fields share `MARKETPLACE_AVG_SOLD`, so a stored observation's key includes `window_days` and the product (printing).

## Compatibility
Breaking (a new version, Lane A): a new required field, a type change, a currency other than EUR, a change of meaning of a price field, or reading the `tcgplayer` block. New optional keys are ignored and are not breaking. Consumers read `MarketPrice` only, never the raw block.
