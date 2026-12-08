# 0003 — Canonical identity scheme for the catalog

| | |
|---|---|
| Status | Proposed |
| Date | 2026-12-08 |

## Context
[Context §5.2](../context.md#52-canonical-identity) requires internal surrogate IDs, external IDs kept only in a mapping table, natural keys that help matching but are not the identity, language as part of identity for singles and sealed, and a candidate queue for anything that cannot be matched. The [P01 contract](../phases/P01-catalog/contract.md) (AC-02) asks this ADR to fix the exact shapes before INC-01-03 builds the schema.

Facts that shape the decision:
- [SPIKE-01-01](../phases/P01-catalog/spike-01-01-findings.md): set IDs differ between sources (Delta Reign is TCGdex `me06`, pokemontcg.io `me6`, TCGCSV group 24831), so set codes cannot be shared keys. TCGdex uses **one card ID for every language** (`sv03.5-001` under `/en` and `/es`) and gives variants as booleans on one card, so one source record can stand for several canonical singles. Japanese sets are different products with their own IDs (TCGdex `SV2a` against international `sv03.5`). No source has a sealed product-type field.
- Owner decisions of 2026-12-08: OD-01 loads ES + EN in P01 and defers JP to a later phase, which will need JP sets and a JP-to-international set mapping; OD-02 makes a curated file the sealed route; OD-03 makes TCGdex the first catalog source.
- [ADR-0002](0002-sqlite-wal-for-mvp.md): SQLite, `foreign_keys=ON` on every connection, reversible Alembic migrations. SQLite has no decimal type (SQLAlchemy `Numeric` goes through binary float) and no timezone-aware datetime type.
- Later phases attach observations, listings, watch rules and alerts to "a product, canonical or candidate" ([§5.1](../context.md#51-data-pipeline-canonical-terms)), so one ID space for products saves a polymorphic reference in every later table.

## Decision
**Surrogate IDs.** Every canonical table has `id INTEGER PRIMARY KEY AUTOINCREMENT`. `AUTOINCREMENT` keeps SQLite from reusing the ID of a deleted row, so an ID that appeared in a log or an alert never points at another entity. IDs carry no meaning, are assigned only by CMT and never come from a source.

**Game.** A `game` table (`id`, `code`, `name`). `code` is a lowercase slug, unique and immutable (`pokemon`). A game is data, not an enum; rows are added by a data migration. P01 loads only `pokemon`.

**Set.** A `card_set` table (`id`, `game_id`, `print_line`, `code`, `name`, `release_date`, `first_seen_at`, `first_seen_source`). Natural key, unique: `(game_id, print_line, code)`.
- `print_line` is a closed enum of separate printing families with their own sets and numbering: `INTERNATIONAL`, `JAPAN`. ES and EN cards of one expansion belong to the same `INTERNATIONAL` set; a JP expansion is a different `JAPAN` set, never a language variant of an international one.
- `code` is the canonical set code, set once at creation from the creating source's set ID, lowercased (`sv03.5`, `me06`, JP `sv2a`), and never changed. Other sources' set IDs live in the mapping table.
- Sealed products that belong to no single set (multi-set tins, generic promos) use one set per game and print line with the reserved code `misc`. The `misc` sets are created by a data migration together with the `game` row, because no source is an authority that may create them ([ADR-0004](0004-matching-strategy.md)). No source set may take the code `misc`.
- The link between a JP set and its international counterpart(s) is a separate relation table added with JP support. It never merges or renumbers sets, so P01 does not block JP.

**Product.** One `product` table for singles and sealed (single-table inheritance), with `kind` (`SINGLE` | `SEALED`), `set_id`, `language`, `name`, `release_date`, `lifecycle` ([§5.4](../context.md#54-states-two-separate-axes), default `UNKNOWN`), `first_seen_at`, `first_seen_source`, and the kind-specific columns below. `CHECK` constraints require the columns of each kind and forbid those of the other. `game` is part of the natural key through `set_id` (a set belongs to one game), so the product row does not repeat it.
- `language`: closed enum of ISO 639-1 codes, initial values `en`, `es`, `ja`. `ja` exists from the start so JP needs no identity change; P01 loads only `en` and `es`. A product's language must belong to its set's print line (`ja` only in `JAPAN` sets, `en`/`es` only in `INTERNATIONAL` sets); the domain enforces this, not the database (a `CHECK` cannot reach the set's row). `region` and `language` are deliberately not constrained against each other: an English product made for the Japanese market is a real SKU.
- **Single** natural key, unique where `kind='SINGLE'`: `(set_id, number, language, variant)`.
  - `number` is the canonical collector number: the printed number before any `/`, trimmed, uppercased, with leading zeros removed from every digit run but its last digit (`001` → `1`, `000` → `0`, `1/165` → `1`, `TG05` → `TG5`). The printed form is kept as the attribute `printed_number`. This rule lives in one normalization function used both when storing and when matching ([ADR-0004](0004-matching-strategy.md)).
  - `variant`: closed set of values, initial `NORMAL`, `HOLO`, `REVERSE_HOLO`, `FIRST_EDITION`, `PROMO_STAMP` (from TCGdex's variant flags). It is stored as a foreign key to a lookup table (see Storage forms), because the spike (gap 5) makes new printings likely. A printing outside the set is not stored as a guess; it becomes a candidate until a value is added.
  - Condition and the raw/graded flag ([§5.3](../context.md#53-product-attributes)) are not identity: they belong to observations and listings (P2+). Rarity is an attribute.
- **Sealed** natural key, unique where `kind='SEALED'`: `(set_id, product_type, language, region, edition)`.
  - `product_type`: closed set of the [§5.3](../context.md#53-product-attributes) sealed types, stored as a foreign key to a lookup table, because the curated file (OD-02) is likely to meet new product types.
  - `region`: closed enum, the market the SKU is made for: `GLOBAL` (default), `EU`, `NA`, `JP`.
  - `edition`: a lowercase slug, default `standard`, that separates products sharing type, set, language and region (`pokemon-center`, `charizard-ex`). The curated sealed file (OD-02) sets it.
  - Exclusivity and MSRP are attributes, not identity.
- `kind`, `set_id`, `language`, `lifecycle` and `name` are `NOT NULL` for every row. The key columns of each kind are `NOT NULL` when `kind` is that kind and `NULL` otherwise, enforced by the per-kind `CHECK`. The two unique indexes are partial (`WHERE kind = ...`), so a `NULL` from the other kind never takes part in them and no `NULL` can bypass them (SQLite treats `NULL`s as distinct).

**External-ID mapping.** One table `external_id_mapping`: `id`, `source`, `external_id`, `entity_type` (`SET` | `PRODUCT`), `set_id` and `product_id` (nullable foreign keys, a `CHECK` requires exactly the one that matches `entity_type`), `match_method`, `match_confidence` (both per ADR-0004), `created_at`, `updated_at`. `(source, external_id)` is unique; several mappings may point to one canonical entity.
- `source` is the source ID from `docs/sources/` (`tcgdex`, and `curated-sealed` for the OD-02 file).
- `external_id` is the source's stable record key **as composed by that source's data contract**, prefixed with the entity kind and extended with whatever the source needs to address exactly one canonical entity. It is built from the source's own values, not from canonical ones, so it exists even when a value is outside CMT's closed sets. For TCGdex a single is `card:<card id>:<language>:<TCGdex variant flag>` (`card:sv03.5-001:es:reverse`) and a set is `set:<print_line>:<set id>` (`set:INTERNATIONAL:me06`, later `set:JAPAN:SV2a`), so a set ID reused between TCGdex's JP and international catalogs cannot collide. Each data contract (INC-01-06, INC-01-08) defines its composition.
- External IDs appear nowhere else: no catalog table has one as a primary key, a foreign key or a natural-key column.

**Candidate.** One table `candidate_product`: `id` (surrogate), `source`, `external_id`, `record` (the validated ingestion record as JSON), `normalized_key` (the source-neutral normalized natural key as canonical text, for example `INTERNATIONAL|me06|1|es|REVERSE_HOLO`; `NULL` when the key is incomplete), `reason` and `status` (closed enums, `status` at least `OPEN`, `LINKED`, `REJECTED`), `linked_product_id` (nullable foreign key, set when `LINKED`), `first_seen_at`, `last_seen_at`. A partial unique index on `(source, external_id) WHERE status = 'OPEN'` allows at most one open candidate per source record. A candidate is not a canonical product and its ID is not a product ID; later phases that observe candidates reference `candidate_product.id`. Sets are never candidates (ADR-0004 says what happens to an unusable set record).

**Storage forms in SQLite.**
- Timestamps: `TEXT` in one fixed UTC form, `YYYY-MM-DDTHH:MM:SS.ffffffZ` (27 characters, sorts as text in time order), through a SQLAlchemy type that rejects naive datetimes on write and returns aware UTC datetimes on read. Calendar dates (`release_date`) are `TEXT` `YYYY-MM-DD` with no time zone.
- Money: an `INTEGER` amount in the currency's ISO 4217 minor units plus a `TEXT` ISO 4217 code: `msrp_amount_minor`, `msrp_currency`, with `CHECK`s that both are set or both are null, that the amount is `>= 0` and that the code has 3 characters. The domain `Money` (`Decimal` + currency) converts exactly and rejects an amount with more decimals than the currency has (no rounding). No `REAL` or `Numeric` column holds money.
- Closed enums that rarely change (`kind`, `print_line`, `language`, `region`, `lifecycle`, and the ADR-0004 enums): `TEXT` columns with a named `CHECK` constraint listing the values (naming convention of `infrastructure/db/models.py`). Closed sets likely to grow (`variant`, `product_type`): lookup tables `single_variant` and `sealed_product_type` with a `code TEXT PRIMARY KEY`, filled by data migrations; `product` references them by foreign key. Adding a value is an `INSERT` in a migration plus the matching domain enum value, with no table rebuild. A test checks that each lookup table holds exactly its domain enum's values.
- Foreign keys: `ON DELETE RESTRICT` everywhere, never `CASCADE`. Canonical rows and mappings are not deleted by automation.

## Alternatives
- **UUID (v4 or v7) as surrogate ID:** globally unique and non-guessable, but 16 bytes or 36 text characters per key and index in SQLite, with no need today: one database, one writer, no public API. Rejected for the MVP; see revisit conditions.
- **Natural key as primary key:** simple, but any correction to a key field (a renumbered card) would rewrite every reference. Rejected by §5.2.
- **Separate `single` and `sealed_product` tables:** clean columns, but two ID spaces; every later table that points to "a product" would need two nullable foreign keys. Rejected.
- **Supertype `product` table plus subtype tables:** one ID space, but the natural keys span two tables and SQLite cannot enforce a unique constraint across tables without copying columns. Rejected.
- **Set code shared across sources, or one set per language:** sources disagree on set codes (SPIKE gap 3), and ES/EN cards of one expansion share numbering, so a set per language would duplicate every set. Rejected.
- **Source card ID as the mapping key without composition:** TCGdex's card ID is the same for every language and variant, so it cannot be unique per canonical single. Rejected.
- **Money as decimal `TEXT`:** exact and any scale, but text cannot be compared or summed correctly in SQL, which price history (P3) needs. Rejected.
- **Timestamps as integer epoch microseconds:** compact and sortable, but unreadable in the `sqlite3` shell during incidents. Rejected.
- **`CHECK` enums for every closed set, including `variant` and `product_type`:** one pattern everywhere, but each new printing or product type would rebuild `product`, the most referenced table (see Consequences). Rejected for those two.
- **Lookup tables for every enum:** no rebuilds at all, but a table, a foreign key and a seed per enum, for values that change about once per phase. Rejected for the stable enums.

## Consequences
- One product ID space serves observations, listings, watch rules and alerts in later phases.
- Language and variant mismatches can never collapse into one row: they are different natural keys.
- JP arrives as data: `JAPAN` sets, `ja` products, and a new set-equivalence table. No existing row changes.
- Source adapters must compose external IDs exactly as their data contract says; a change in composition is a breaking contract change.
- Changing a `CHECK` enum, or any constrained column, needs an Alembic batch migration, which rebuilds the table. **On a table that other tables reference, the rebuild drops the old table; with `foreign_keys=ON` that fails as soon as child rows exist.** `PRAGMA foreign_keys` is a no-op inside a transaction, and the migration environment runs in one (`transactional_ddl`), so the only workable form is: switch foreign keys off on the DBAPI connection before the transaction starts, rebuild, run `PRAGMA foreign_key_check` (must return no rows) before commit, switch them back on. That is an exception to ADR-0002's "every connection" and needs a new ADR, accepted by the Owner, before the first migration that rebuilds `game`, `card_set` or `product` (for example adding a language or a region). Creating tables in INC-01-03 and INC-01-04 and extending the lookup tables do not need it.
- Alembic autogenerate does not compare `CHECK` constraints, the `WHERE` of partial indexes or `sqlite_autoincrement`, so `test_models_match_migrations` alone cannot catch drift in them. INC-01-03 adds a check that compares the `sqlite_master` SQL of a migrated database with that of `metadata.create_all`.
- Follow-up: INC-01-03 builds `game` and the `misc` sets, `card_set`, `product`, the lookup tables, the UTC timestamp and minor-unit money types; INC-01-04 builds `external_id_mapping` and `candidate_product`; INC-01-06 and INC-01-08 define external-ID composition per source.

## Revisit conditions
- A second database host or writer, or a public read API where enumerable integer IDs leak information (P3+ API, P10 dashboard): consider UUIDv7.
- More than two migrations that rebuild a referenced table in one phase: consider lookup tables for more enums.
- JP support starts: add the set-equivalence relation and confirm the `print_line` values.
- A source needs a money precision finer than ISO 4217 minor units (for example FX-converted prices): revisit the money storage form in the P3 snapshot ADR.
- Two canonical products found to be the same item in practice (duplicate created from a source key change), more than five times in a phase: revisit the natural keys.
- A sealed product that `(set, product_type, language, region, edition)` cannot tell apart from another.
