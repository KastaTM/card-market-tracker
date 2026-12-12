# Catalog: TCGdex sets and singles — V1

| | |
|---|---|
| Status | Active |
| Boundary | TCGdex REST API (`https://api.tcgdex.net/v2/{lang}/…`) → catalog ingestion records → matching input ([ADR-0004](../adr/0004-matching-strategy.md)) |
| Supersedes | none |
| Revised | 2026-12-11, still V1 (after the first full import): IDs may contain `!` and `%` (stored external IDs can now hold them); a language with no cards is skipped; series `tcgp` excluded. External-ID composition unchanged |
| Contract tests | [`tests/contract/test_catalog_tcgdex_contract.py`](../../tests/contract/test_catalog_tcgdex_contract.py); mapper: [`tests/unit/test_tcgdex_mapper.py`](../../tests/unit/test_tcgdex_mapper.py) |

## Purpose
TCGdex ([source file](../sources/tcgdex.md), OD-03) is the catalog authority for Pokémon sets and singles in `en` and `es` (OD-01). This contract fixes what CMT reads from three endpoints, how it is validated, and how it becomes the source-neutral match input. Code: `src/card_market_tracker/infrastructure/sources/tcgdex/` (`contract.py` models, `mapper.py`). Fixtures: `tests/fixtures/catalog/tcgdex/` (captured 2026-12-08 within the source's limits; `pricing` and third-party price IDs removed).

`{lang}` is `en`, `es` or `ja`. It is not in the payload: the caller passes the language it requested. P01 requests only `en` and `es`.

## Schema
Only the fields below are read; every other field is ignored. Strings are trimmed and must not be blank. Types are strict (no `"1"` for `1`, no `"true"` for `true`). Every TCGdex `id` (set, card, `set.id`) goes into composed external IDs and URL paths. Allowed characters as sent: letters, digits, `.`, `_`, `-`, `!` and `%` (a `?` only percent-encoded, as TCGdex sends it), never only dots. Once percent-decoded the ID may contain only letters, digits, `.`, `_`, `-`, `!` and `?`, and not only dots, so no `/`, `:`, `%` or whitespace survives a second decoding. A few TCGdex IDs contain a literal `%` (`exu-%3F`, the Unown "?" card). The ID is stored as sent and becomes one fully encoded path segment, `%` included (`exu-%3F` → `/cards/exu-%253F`, `exu-!` → `/cards/exu-%21`; both checked against the live API on 2026-12-11).

**`GET /v2/{lang}/sets`**: a JSON array of set summaries.

| Field | Type | Required | Rules |
|---|---|---|---|
| `id` | string | yes | TCGdex set ID (`me06`, `sv03.5`) |
| `name` | string | yes | localized |
| `cardCount.total`, `cardCount.official` | integer ≥ 0 | yes | |

**`GET /v2/{lang}/sets/{id}`**: one set.

| Field | Type | Required | Rules |
|---|---|---|---|
| `id`, `name` | string | yes | as above |
| `cardCount.total`, `cardCount.official` | integer ≥ 0 | yes | |
| `cards[]` | array of card summaries | yes, non-empty | only `cards[].id` is required; `localId` and `name` are optional here (an incomplete card must not fail its set). No variants here: each card is fetched by `id` |
| `serie.id`, `serie.name` | string | no | |
| `releaseDate` | `YYYY-MM-DD` | no | calendar date, no time zone |

**`GET /v2/{lang}/cards/{id}`**: one card.

| Field | Type | Required | Rules |
|---|---|---|---|
| `id` | string | yes | TCGdex card ID, the same in every language (`sv03.5-001`) |
| `name` | string | yes | localized. Assumption (not verified): incomplete ES cards lack key fields, not the name; the INC-01-07 live run checks it |
| `set.id`, `set.name` | string | yes | `set.id` must equal the set whose card list named the card |
| `localId` | string | no | printed collector number (`001`, `TG05`); natural-key input |
| `variants` | object of string → boolean | no | flags `normal`, `holo`, `reverse`, `firstEdition`, `wPromo`; natural-key input |
| `rarity` | string | no | localized (`Común`); attribute only |

**Mapping to the match input** (`mapper.py`):

| Match input | From |
|---|---|
| Set `external_id` | `set:<print line>:<set id>`: `INTERNATIONAL` for `en`/`es`, `JAPAN` for `ja` ([ADR-0003](../adr/0003-canonical-identity.md)) |
| Set key | game `pokemon`, the print line above, code = set `id` (lowercased by matching) |
| Single `external_id` | `card:<card id>:<lang>:<variant flag>`, one record per flag that is `true`; `none` as the flag when no flag is `true` or `variants` is absent (that record is a known orphan: if TCGdex later fills `variants`, the new per-flag records do not close the `none` candidate; it stays `OPEN` until P5 resolution) |
| Single set reference | the set `external_id` above, resolved through the mapping |
| Single key | language = `{lang}`; number = `localId`; variant = `normal`→`NORMAL`, `holo`→`HOLO`, `reverse`→`REVERSE_HOLO`, `firstEdition`→`FIRST_EDITION`, `wPromo`→`PROMO_STAMP`; any other `true` flag is passed as `tcgdex:<flag>`, which never parses as a canonical variant |
| Attributes | set `name`, `releaseDate`; card `name`, `rarity` |
| Candidate `record` | the validated card (fields above, absent optional fields omitted) plus `language` and `variant_flag` (`none` when no flag is `true`) |

## Validation and failure
- **Contract violation → `INVALID_PAYLOAD`** (`InvalidPayload`): invalid JSON, a missing required field, a wrong type, a blank string, a negative count, or an explicit `null` in any field (TCGdex omits absent fields, so a `null` signals a schema change). The import that met it fails and its transaction rolls back.
- **Zero items → `EMPTY_RESULT`** (`EmptyResult`): an empty set list, or a set with no cards in **any** requested language. A set that has cards in one language and an empty `cards` list in another (TCGdex lists many old `es` sets with no cards) is imported in the languages that have cards; the empty language is logged (`catalog.import.set.empty_in_language`). Never an empty success.
- **Excluded series:** sets whose `serie.id` is `tcgp` (Pokémon TCG Pocket, a digital game, not physical cards) are skipped and counted as `excluded_sets` (Owner decision 2026-12-11). Their cards are never fetched.
- **Incomplete key → candidate, not a failure:** a card without `localId` or without any `true` variant validates and becomes one record with an empty number or variant; matching sends it to the queue as `INCOMPLETE_KEY` (TCGdex is 88.70 % complete for ES). An unknown `true` flag becomes `UNSUPPORTED_VALUE`. A card summary without `localId` or `name` does not fail its set.
- **Language:** the caller passes `{lang}`; the mapper refuses anything but `en`, `es`, `ja`, and matching rejects singles in a language no authority covers (in P01, `ja`). Set records do not go through that language check, so the P01 import must not request `ja`: it would create `JAPAN` sets. A set's canonical `name` is the one of the first language imported; the import requests `en` before `es`. On every run only the first language present for that set in the run (`en`, else `es`) updates the set's `name` and `releaseDate` (Owner, 2026-12-12), so an `en` answer that is missing for one run lets `es` rename the set until the next run; and each card record updates its single's `name` and `rarity` (ADR-0004 authority updates, P02 INC-02-04); a missing value never clears a stored one.
- **Card in the wrong set:** a card whose `set.id` differs from the set being imported is `INVALID_PAYLOAD`.
- **Pagination:** v1 does not paginate: list endpoints are read whole (TCGdex returns the whole list unless asked to page). A paginated response has the same item shape and is accepted by the same model, but v1 defines no stop condition, so an empty page is `EMPTY_RESULT`. Paging is a new contract version.
- **Not read:** `pricing` (third-party price data, licence not verified, see the source file), images, attacks and other gameplay fields.

## Compatibility
Excluding or re-including a series is a behaviour change recorded here as a revision, not a new version: it changes which sets are read, not the shape of any record.

Breaking (a new version, Lane A): renaming or removing a required field, changing a type, a new meaning for a variant flag, a change in the external-ID composition, or reading a new endpoint. Not breaking: new fields TCGdex adds (ignored), new optional fields this contract starts to read, new variant flags (they arrive as `UNSUPPORTED_VALUE` candidates until `SingleVariant` and the flag table are extended).
