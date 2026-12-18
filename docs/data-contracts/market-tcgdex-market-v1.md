# Market: TCGdex card pricing (Cardmarket EUR) — V1

| | |
|---|---|
| Status | Active |
| Boundary | TCGdex REST API `pricing.cardmarket` of `GET /v2/{lang}/cards/{id}` → market ingestion (`infrastructure/sources/tcgdex/pricing.py`) → `MarketPrice` records |
| Supersedes | none |
| Revised | 2026-12-14, still V1 (INC-02-06 live run): `cardmarket: null` means not listed, like an absent block; accepting more is not breaking. 2026-12-18, still V1 (INC-03-05): prices are stored ([ADR-0008](../adr/0008-observation-storage.md)); an `updated` more than 10 minutes after the fetch is rejected, which no valid payload can be |
| Contract tests | [`tests/contract/test_market_tcgdex_market_contract.py`](../../tests/contract/test_market_tcgdex_market_contract.py), fixtures in [`tests/fixtures/market/tcgdex-market/`](../../tests/fixtures/market/tcgdex-market/); the live `cardmarket: null` payload in [`tests/regression/test_tcgdex_market_live_run_bugs.py`](../../tests/regression/test_tcgdex_market_live_run_bugs.py) |

## Purpose
The first market source (OD-07, Owner 2026-12-14: option 3, TCGdex pricing now, the Cardmarket price guide later if its terms allow it). TCGdex re-serves Cardmarket's daily EUR reference prices for singles inside each card payload. This contract fixes what is read from that block and how each value becomes a typed price ([context §5.5](../context.md#55-price-types)). Source terms and the Owner's risk acceptance: [`sources/tcgdex-market.md`](../sources/tcgdex-market.md). The HTTP client, watchlist and CLI are INC-02-06; storage is INC-03-05.

## Schema
Only `id` and `pricing.cardmarket` are read; every other field of the card payload (the catalog contract's fields, the `tcgplayer` USD block) is ignored here.

| Field | Type | Required | Rules (units, currency, timezone, enum values) |
|---|---|---|---|
| `id` | string | yes | TCGdex card id, same safety rules as [catalog-tcgdex-v1](catalog-tcgdex-v1.md) |
| `pricing` | object | no | absent = no prices; an explicit `null` is rejected |
| `pricing.cardmarket` | object or `null` | no | absent or `null` = the card is not listed on Cardmarket: no prices, not an error (`null` seen live on `sv06.5-095`…`099`, 2026-12-14, INC-02-06) |
| `pricing.cardmarket.updated` | ISO-8601 datetime with offset | yes, not null | TCGdex's timestamp for the block, converted to UTC as `observed_at`. Not a verified Cardmarket refresh time: the `en` and `es` payloads of one card differ by seconds (2026-12-14), and the cards of one set do not share it: at 19:52 UTC on 2026-12-18, 57 cards of `me04` said 10:14 and 65 said 12:30, with no pattern by number or printing. So a block can be hours older than the last refresh. CMT adds the fetch time |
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
- **Dated after its fetch** (`INVALID_PAYLOAD`, checked by the adapter, not the parser): `updated` more than 10 minutes after CMT read a card with at least one price. It would fill a day that has not happened; a PC clock running behind looks the same (ADR-0008 §2). The message names both times.
- **A change of terms** (`SCHEMA_CHANGED`, [ADR-0010](../adr/0010-runtime-amendments.md) §8.4): a price whose currency or VAT basis differs from the series already stored. It fails that card only, and nothing of the card is stored.
- **A wrong catalog mapping**, with a valid payload:
  - the printing's first product is not a single: the card fails as `INVALID_PAYLOAD`, on every run until the mapping is corrected;
  - another of its products is not the same card in another language: not a failure. The price is stored once, that product does not see it, and the printing is counted in `sibling_mismatches` with a WARNING.
- **Absurd values**: below the storable bound, a positive, finite price is never rejected for its size (e.g. `9999999.99`). This contract keeps it exact; before it is stored it is compared with the recent history of its series, and an outlier is stored flagged `ANOMALOUS_INPUT` ([ADR-0008](../adr/0008-observation-storage.md) §7, [context §6.3](../context.md#63-data-quality-and-price-confidence)).
- **Pagination**: none; one request per card.
- **Stock semantics**: none in this block (reference prices, not listings).

## Mapping (INC-02-06, Owner decisions 2026-12-14)
- **Identity:** a priced printing resolves through the TCGdex catalog's mapping `card:<id>:<language>:<flag>` (source `tcgdex`), read only; `tcgdex-market` creates no mapping, set or product.
- **Language (option A):** the price counts for every language's canonical product the catalog holds (`en`, `es`). It is stored once, marked `language_agnostic`, and read for each of them (ADR-0008 §4). The card is read once, in the first catalog language that lists the set, and its `variants` flags are assumed the same in every language.
- **Printing:** `base` → the card's `normal` or `holo` flag, `foil` → `reverse`. No flag → `INCOMPLETE_KEY`; both `normal` and `holo`, or any other printing flagged (`firstEdition`, `wPromo`, an unknown flag) → `AMBIGUOUS` (Cardmarket may price those printings together; a wrong link would merge histories).
- **Candidate external ID** (part of this contract; changing it is breaking): `card:<TCGdex card id>:<printing>` under source `tcgdex-market`, e.g. `card:sv06.5-010:base`. Reasons: `INCOMPLETE_KEY`, `AMBIGUOUS`, `SET_NOT_FOUND` (the catalog has not imported the set), `NO_MATCH`. A later run that links the printing marks the `OPEN` candidate `LINKED` to the first language's product (ADR-0003: one linked product per candidate); a `REJECTED` candidate stays rejected and gets no new price.
- **Fetch time:** each `MarketObservation` also carries `fetched_at` (UTC).

## Storage (INC-03-05, ADR-0008)
The four points this contract left open for P3 are settled:
- **Snapshot key:** one value per series and UTC day of `updated`. A series is the product or candidate (which fixes the printing), the source, the price type and `window_days`. Within a day the stored value stays: the same amount is counted `unchanged`, another one `conflicting` with a WARNING. Neither is a failure. A conflict can happen with one fetch a day, when today's fetch reads a block that was stamped later on a day already stored.
- **Language-agnostic prices:** `language_agnostic` is stored on the series. The price has one row, so it is never counted twice and never reads as language-specific.
- **Candidate history:** prices of an unresolved printing are stored against its candidate. When the candidate is `LINKED`, its history is read as the product's, with no data moved. A printing that was linked and stops resolving goes to a new `OPEN` candidate with its new prices; the product keeps its earlier days, and reads the rest when that candidate links. The run that creates that candidate logs `market.printing.unlinked` at WARNING. The exception: a printing linked without ever being a candidate, whose catalog mapping is gone as well, leaves no trace and is not reported.
- **Money:** stored in minor units through `Money`, exactly.

One card is one transaction: if any of its prices fails, nothing of the card is stored, its candidate changes included.

## Compatibility
Breaking (a new version, Lane A): a new required field, a type change, a currency other than EUR, a change of meaning of a price field, or reading the `tcgplayer` block. New optional keys are ignored and are not breaking. Consumers read `MarketPrice` only, never the raw block.
