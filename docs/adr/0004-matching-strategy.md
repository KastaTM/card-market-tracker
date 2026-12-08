# 0004 — Matching strategy: exact, deterministic, never forced

| | |
|---|---|
| Status | Accepted |
| Date | 2026-12-08 |

## Context
Every source record has to end in exactly one of three places: an existing canonical entity, a new canonical entity, or the candidate review queue ([context §5.2](../context.md#52-canonical-identity), [§3 principle 4](../context.md#3-product-principles)). A wrong link is worse than no link: it merges the price history of two products (a Spanish and an English ETB, a normal and a reverse holo) and later produces false alerts. The [P01 contract](../phases/P01-catalog/contract.md) (AC-03, AC-10) asks this ADR to fix the match methods, the meaning of `match_confidence`, what links automatically, idempotency and re-match rules before INC-01-05 implements them.

Facts that shape the decision:
- Identity, natural keys, the mapping table and the candidate table are fixed by [ADR-0003](0003-canonical-identity.md).
- [SPIKE-01-01](../phases/P01-catalog/spike-01-01-findings.md): source set IDs differ, TCGdex is 88.70 % complete for ES cards, variants are coarse booleans, and no source types sealed products. Incomplete or unfamiliar records will be common.
- In P01 only two sources write to the catalog, both chosen by the Owner: TCGdex for sets and singles (OD-03) and the curated sealed file (OD-02). Retailer and marketplace sources arrive in P2–P4 and must never create catalog entries on their own.
- The engine is pure domain code in `normalization/`; a `catalog` service applies its outcome in one transaction (single writer, [ADR-0002](0002-sqlite-wal-for-mvp.md)).

## Decision
**Input.** The engine receives a source-neutral match input: `source`, `external_id`, entity type, the set reference (the source's set external ID), and each natural-key field of ADR-0003 as one value, no value, or several possible values. It also receives which sources are **catalog authorities**, per entity type and language, from the source's file in `docs/sources/`: in P01, `tcgdex` for sets and singles in `en` and `es`, `curated-sealed` for sealed in `en` and `es`. No other source is an authority.

**Normalization.** Before comparing, key fields are normalized by the single functions that also produce stored values (ADR-0003): collector number rule, lowercase slugs, enum parsing. Names, rarity and dates never take part in matching.

**Steps for a product record, in order, first that applies wins:**
1. **Unusable input.** A key field with no value → candidate `INCOMPLETE_KEY`. A key field with several possible values → candidate `AMBIGUOUS`. A value outside a closed set (unknown variant, product type, region or language) → candidate `UNSUPPORTED_VALUE`; so is a language that no authority covers for this entity type (in P01, anything but `en` and `es`).
2. **Set.** Resolve the set through the source's set mapping; the curated sealed file may name the canonical set code directly. No set → candidate `SET_NOT_FOUND`.
3. **Existing mapping.** If `(source, external_id)` has a mapping, compare the input's normalized key with the mapped entity's key. Equal → `LINK_EXISTING`. Different → candidate `KEY_CONFLICT`; the mapping and the entity are left unchanged.
4. **Previously rejected.** If the most recent candidate for `(source, external_id)` is `REJECTED` and has the same `normalized_key` (ADR-0003) → candidate `PREVIOUSLY_REJECTED`: a person's decision is not overridden by creation or by a later exact match.
5. **Exact natural key.** The unique natural key finds at most one entity. One → `LINK_EXISTING` and a new mapping with method `EXACT_NATURAL_KEY`.
6. **No match.** If the source is an authority for this entity type and language → `CREATE_CANONICAL` and a mapping with method `CREATED_FROM_SOURCE`. Otherwise → candidate `NO_MATCH`.

**Set records** follow steps 3, 5 and 6 on the set natural key `(game, print_line, code)`; only an authority creates sets, and sets are never candidates. Set records are read only from authorities. A set record from an authority with a missing or unknown key value, or whose key differs from the set its mapping points to (the set form of `KEY_CONFLICT`), is an invalid payload: the import fails with `error_category=INVALID_PAYLOAD` and its transaction is rolled back. P01 imports sets only from TCGdex, so every set record comes from an authority. The `misc` sets are never matched from a source record; they exist from the data migration (ADR-0003).

There is no other step: no fuzzy names, no "closest" number, no fallback to another language, variant, region or edition. **Never force-match**: when in doubt, the record becomes a candidate.

**Outcome.** A closed `MatchOutcome`: `LINK_EXISTING(entity)`, `CREATE_CANONICAL(key)` or `CANDIDATE(reason)`, plus the method and confidence for any new mapping. The engine reads; it never writes.

**Match methods** (closed enum, stored in `external_id_mapping.match_method`):
| Method | Set by | Confidence |
|---|---|---|
| `CREATED_FROM_SOURCE` | Step 6, authority source | 1.000 |
| `EXACT_NATURAL_KEY` | Step 5 | 1.000 |
| `MANUAL` | A person resolving a candidate (P5) | 1.000 |

**`match_confidence`** is the method's stated certainty that the mapping is correct, a `Decimal` from 0.000 to 1.000 with three decimals, stored as an `INTEGER` in thousandths (0–1000, `CHECK`). It is not a probability estimated from data. Only mappings with confidence 1.000 from the methods above link automatically. Any future method with confidence below 1.000 (fuzzy, ML, name similarity) needs a new ADR that supersedes this one, and its matches go to the queue until a person confirms them.

**Candidate reasons** (closed enum): `INCOMPLETE_KEY`, `AMBIGUOUS`, `UNSUPPORTED_VALUE`, `SET_NOT_FOUND`, `KEY_CONFLICT`, `PREVIOUSLY_REJECTED`, `NO_MATCH`.

**Idempotency.** The outcome depends only on the input and the stored state. Applying it:
- `LINK_EXISTING` through step 3 writes nothing. `updated_at` changes only when a row's content changes.
- `CANDIDATE` updates the `OPEN` candidate for `(source, external_id)` if one exists (`record`, `reason`, `last_seen_at`) instead of inserting a second one.
- A `REJECTED` candidate is a person's decision and is sticky. `PREVIOUSLY_REJECTED` only refreshes `last_seen_at` on that rejected row. The same applies to any other candidate outcome: if the most recent candidate for `(source, external_id)` is `REJECTED` with the same `normalized_key` (both `NULL` counts as the same), no new `OPEN` candidate is inserted. A new `OPEN` candidate appears only when the normalized key changes.
- When a later run links a `(source, external_id)` that has an `OPEN` candidate, by `LINK_EXISTING` or by `CREATE_CANONICAL` (for example, its set has since been imported), the service marks the candidate `LINKED` with `linked_product_id`.
- So a second run on the same input creates no rows, mappings or candidates.

**Re-match rules.**
- **Source changes an external ID, same natural key:** no mapping for the new ID, step 5 links it to the existing entity. The old mapping stays; several mappings per entity are allowed.
- **Source changes a natural key, same external ID** (renumbered card, corrected language): step 3 yields `KEY_CONFLICT`. Automation never re-points a mapping and never edits a natural key; a person resolves it (P5) with method `MANUAL`.
- **Both change:** the record looks new. An authority creates a new entity; anyone else produces `NO_MATCH`. A possible duplicate is accepted as the price of never force-matching, and counted (see revisit conditions).
- **Record disappears from a source:** nothing is deleted and the lifecycle is not changed by absence in P01.
- Non-key attributes (name, rarity, release date, MSRP) may be updated only by the authority source for that entity; other sources never overwrite them.

## Alternatives
- **Fuzzy or name-based matching with a confidence threshold:** finds more links, but names differ by language and source, and a wrong link silently merges histories. The candidate queue already catches what exact matching misses. Rejected for P01; a later ADR may add it with person-confirmed links.
- **Natural key first, mapping second:** a source that fixes a key would silently move its records to another entity. Rejected: the mapping is the stable link, and a disagreement is surfaced as `KEY_CONFLICT`.
- **Any source may create canonical entities:** retailers would fill the catalog with their naming and duplicates. Rejected: only Owner-chosen authorities create.
- **Automatically re-pointing a mapping when the key changes:** convenient, but it rewrites history without a person seeing it. Rejected.
- **Confidence as a free float:** float equality is unreliable for the "exactly 1.000" rule and tests. Rejected for integer thousandths.

## Consequences
- No false merges from automation: every automatic link is an exact key or a mapping a person or an authority created.
- More candidates, especially from ES records with missing fields and from unfamiliar variants. They are visible and counted; the resolution workflow is P5.
- The engine is a small pure function, easy to test exhaustively (INC-01-05, tests by `qa`).
- Data contracts must pass every natural-key field explicitly and must not guess a missing one; guessing belongs nowhere.
- Follow-up: INC-01-04 creates the `match_method`, `reason` and `status` enums and the confidence column; INC-01-05 implements the steps; each source's `docs/sources/<id>.md` states whether it is an authority, for which entity types and languages.

## Revisit conditions
- Open candidates exceed 10 % of a source's records in one import, or 500 in total: consider another match method through a new ADR.
- `KEY_CONFLICT` appears more than 20 times in one import: the source's external-ID composition or its key data is unstable; review its data contract.
- More than five duplicate canonical entities are found in a phase (the "both change" case).
- A retailer or marketplace source (P2–P4) needs to create catalog entries.
- JP support starts and international-to-JP set equivalence is used for matching.
