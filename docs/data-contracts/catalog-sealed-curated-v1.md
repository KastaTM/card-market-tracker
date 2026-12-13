# Catalog: curated sealed products — V1

| | |
|---|---|
| Status | Active |
| Boundary | Owner-curated files `data/catalog/sealed/*.json` → catalog ingestion (`infrastructure/sources/curated_sealed/`) → matching input (`SealedMatchInput`) |
| Supersedes | none |
| Contract tests | `tests/contract/test_catalog_sealed_curated_contract.py`, `tests/integration/test_sealed_import.py` |

## Purpose
No assessed source covers Spanish sealed products (SPIKE-01-01), so the Owner keeps a curated list in the repo (OD-02, route (a)). Each entry is one sealed SKU in one language. The source ID is `curated-sealed`, the catalog authority for `SEALED` in `en` and `es` (ADR-0004): it may create canonical sealed products and name a canonical set directly.

The import reads every `*.json` file in `<data dir>/catalog/sealed/`, in file-name order. With the default data dir (`data`) that is the folder in the repo.

## Schema
A file is a JSON object (UTF-8, at most 1 MB) with exactly these keys:

| Field | Type | Required | Rules |
|---|---|---|---|
| `contract` | text | yes | exactly `catalog-sealed-curated/v1` |
| `products` | list of entries | yes | may be empty in one file; all files together must have at least one entry |

Each entry:

| Field | Type | Required | Rules |
|---|---|---|---|
| `id` | text | yes | the entry's stable ID and its external ID in `external_id_mapping`: lower-case letters and digits, separated by single `.`, `_` or `-`; ≤ 80 chars; unique across all files; never reused for another product. Convention: `<set>-<type>-<lang>`, e.g. `me01-etb-es` |
| `set` | object | yes | the canonical set: `game` (game code, `pokemon`), `print_line` (`INTERNATIONAL` or `JAPAN`), `code` (canonical set code, e.g. the TCGdex set ID `me01`) |
| `product_type` | text | yes | one of the `SealedProductType` values: `BOOSTER_PACK`, `BOOSTER_BUNDLE`, `BOOSTER_BOX`, `ELITE_TRAINER_BOX`, `ULTRA_PREMIUM_COLLECTION`, `COLLECTION_BOX`, `TIN`, `BLISTER`, `SPECIAL_COLLECTION`, `PROMO`, `RETAILER_REGIONAL_EXCLUSIVE`. A 36-pack "Booster Display" is `BOOSTER_BOX` |
| `language` | text | yes | `en` or `es` (OD-01) |
| `region` | text | yes | `GLOBAL`, `EU`, `NA` or `JP`: the market the SKU is made for. Always explicit |
| `edition` | text | yes | lower-case slug, ≤ 40 chars, e.g. `standard`, `pokemon-center`. Always explicit |
| `name` | text | yes | the official product name in the entry's language, 1–200 chars |
| `release_date` | text | no | `YYYY-MM-DD` |
| `msrp` | object | no | `amount`: decimal **string** with at most 7 integer digits and 2 decimals (`"59.99"`, never a JSON number); `currency`: `EUR` |
| `exclusivity` | text | no | free text, e.g. a retailer, 1–200 chars |
| `lifecycle` | text | no | `ANNOUNCED`, `RELEASED`, `DISCONTINUED` or `UNKNOWN` (default) |
| `provenance` | object | yes | where the Owner confirmed the entry: `url` (an `https://` page, ideally official) and `confirmed_on` (`YYYY-MM-DD`) |

The natural key (ADR-0003) is `set` + `product_type` + `language` + `region` + `edition`.

## Validation and failure
- Every file and entry is validated before anything is written. The first violation stops the import with `INVALID_PAYLOAD` and writes nothing; the message names the file, the entry index and its ID, and the field path, never the field's value.
- Violations: an unknown field; a missing required field; an explicit `null` (omit the field instead); a duplicated JSON key; a value outside the rules above; non-UTF-8 or invalid JSON (`NaN` and `Infinity` included); a file over 1 MB, unreadable, or not a regular file; an entry ID or a natural key used twice, in the same or another file.
- No entries at all, or no directory, is `EMPTY_RESULT`.
- A valid entry goes through the matching engine (ADR-0004) in one transaction for the whole import. A set that is not in the catalog makes the entry a candidate (`SET_NOT_FOUND`); import the set from TCGdex first.
- Re-running is idempotent: an entry already mapped is linked, not created again. A changed `name`, `msrp` or `release_date` of an existing entry updates the product (this source is the sealed authority, ADR-0004); a missing value never clears a stored one, and `exclusivity` and `lifecycle` are never updated (P02, INC-02-04). Changing a natural-key field of an existing `id` links the `id` to its first product; give the new SKU a new `id`.

## Compatibility
Breaking (a new version, Lane A): removing or renaming a field, making an optional field required, narrowing allowed values, changing the meaning of `id`. Adding an optional field or a new enum value that the domain already has is a revision of V1, recorded here.
