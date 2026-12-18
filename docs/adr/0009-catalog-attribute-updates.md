# 0009 — Catalog attribute updates and row timestamps

| | |
|---|---|
| Status | Accepted |
| Date | 2026-12-18 |

## Context
P02 INC-02-04 ([PR #50](https://github.com/KastaTM/card-market-tracker/pull/50)) made a catalog authority update the non-key attributes of the entities it links (TD-009, P02 AC-08). The Owner approved four rules for it on 2026-12-12. The approval is recorded in commit `4bb22d6` ("Proposed scope change APPROVED", then in `docs/STATUS.md`) and in the PR #50 Orchestrator review, "Deviations: recorded and Owner-approved":
- migration `0005` adds `updated_at` to `card_set` and `product`;
- the first language present names a TCGdex set;
- a missing value never clears a stored one;
- exclusivity and lifecycle are never updated.

The code has been on `main` since then. The PR #50 Orchestrator review (follow-up 1) asked for an ADR because three accepted records no longer read correctly on their own:
- [ADR-0003](0003-canonical-identity.md) lists the columns of `card_set` and `product` without `updated_at`;
- [ADR-0004](0004-matching-strategy.md), "Idempotency", says "`LINK_EXISTING` through step 3 writes nothing", which reads against the authority's write;
- ADR-0004, "Re-match rules", names the updatable attributes "(name, rarity, release date, MSRP)" without saying whether the list is complete.

The [P03 contract](../phases/P03-observations/contract.md) (AC-03, OD-12) asks this ADR to record those rules. **It adds no behaviour.** Every rule below is checked against the code and its tests:
- `normalization/catalog_service.py` (`_update_set`, `_update_product`, `_keep_if_missing`);
- `infrastructure/db/repositories.py` (`update_attributes`, `_without_attributes`);
- `infrastructure/sources/tcgdex/importer.py` (`_store`, `update_attributes=index == 0`);
- `catalog/entities.py` (`_set_timestamps`);
- migration `0005_catalog_updated_at.py`;
- `tests/integration/test_authority_updates.py`.

## Decision
Accepting this ADR records six rules. They amend ADR-0003 and ADR-0004 without editing them (last part of this section).

### 1. Who may update
- Only the **catalog authority** for that entity (ADR-0004, `CATALOG_AUTHORITIES` in `infrastructure/sources/authorities.py`):
  - a set: the `SET` authority (`tcgdex`);
  - a single: the `SINGLE` authority that covers the product's language (`tcgdex` for `en` and `es`);
  - a sealed product: the `SEALED` authority that covers its language (`curated-sealed` for `en` and `es`).
- Only when a record **links** to an existing entity (`LINK_EXISTING`, through ADR-0004 step 3 or step 5). Creation sets every attribute once. A record that becomes a candidate changes no catalog row.
- Every other source never changes a catalog attribute. That includes market facets ([ADR-0007](0007-market-sources-resolve-through-authority-mappings.md)), which write candidates but never a `card_set` or `product` row, and a TCGdex `ja` record, which becomes a candidate (`test_ja_tcgdex_record_becomes_candidate_and_changes_nothing`).

### 2. What may change (exhaustive)
| Entity | An authority may update | Never changed by automation |
|---|---|---|
| `card_set` | `name`, `release_date` | `game_id`, `print_line`, `code`, `first_seen_at`, `first_seen_source` |
| single (`product`, `kind = SINGLE`) | `name`, `rarity`, `release_date` | `set_id`, `number`, `printed_number`, `language`, `variant`, `lifecycle`, `first_seen_at`, `first_seen_source` |
| sealed (`product`, `kind = SEALED`) | `name`, MSRP (`msrp_amount_minor` and `msrp_currency` as one `Money` value), `release_date` | `set_id`, `product_type`, `language`, `region`, `edition`, `exclusivity`, `lifecycle`, `first_seen_at`, `first_seen_source` |

- The list is complete: name, rarity, release date and MSRP, plus `updated_at`. Nothing else.
- It is enforced twice. The service builds only these changes. Each repository's `update_attributes` then refuses any other difference with a `ValueError`, so automation can never change a natural key (`test_update_attributes_refuses_key_change`).
- `printed_number` is an attribute in ADR-0003, but it is derived from the key and is never updated.
- What each source sends today: TCGdex sets send name and release date; TCGdex singles send name and rarity (no release date); the curated file sends name, MSRP and release date.

### 3. A missing value never clears a stored one
- For `release_date`, `rarity` and MSRP, a value the record does not carry (`None`) keeps the stored value (`_keep_if_missing`; `test_none_never_clears_stored_values`). A missing value in one field does not block a change in another (`test_none_does_not_block_other_changes`).
- `name` is required by both catalog data contracts, so it is always present, and the authority's value is always taken.
- A source can therefore correct a value, but never erase one. Erasing a wrong value needs a person (P5) or a data migration.

### 4. The first language present names a set
- TCGdex serves a set once per language. Per import of a set, the set records are applied in the order `en`, then `es`.
- Only the **first language present in that run** updates the set's `name` and `release_date`: `en` when TCGdex lists the set with cards in `en`, otherwise `es`. Later languages link without updating (`update_attributes=False`).
- A language is present when its set request returns the set with at least one card. A 404 or an empty card list skips it (`catalog.import.set.not_in_language`, `catalog.import.set.empty_in_language`).
- Consequences, already stated in [`catalog-tcgdex-v1`](../data-contracts/catalog-tcgdex-v1.md):
  - a set first imported from `es` only takes its `en` name on the first run that sees `en`;
  - a run in which `en` is missing for one set lets `es` rename it until the next run that sees `en`.
- Singles need no such rule: language is part of a single's identity (ADR-0003), so each card record updates only its own language's product.
- A set skipped by the delta resync (unchanged `cardCount`) is not read, so nothing of it is updated (TD-018).

### 5. What `updated_at` means
On `card_set` and `product`, `updated_at` is **the UTC time of the last change of an attribute in rule 2 by an authority**, in the ADR-0003 text form.
- **At creation** it equals `first_seen_at` (`_set_timestamps`; `test_new_entities_have_updated_at_equal_to_first_seen_at`). Migration `0005` backfilled existing rows the same way, the `misc` sets included.
- **It moves only on a real change.** A link whose values equal the stored ones writes nothing, so a rerun on the same data still writes no row (ADR-0004 idempotency; `test_updated_at_only_on_real_change`, `test_each_single_attribute_change_bumps_updated_at`).
- **It is not a "last seen" time.** No catalog column says when an authority last confirmed a row. Candidates carry `last_seen_at`; products and sets do not.
- **Storage:** nullable in the schema (migration `0005` and the model in `models.py`), because SQLite's `ADD COLUMN` cannot add `NOT NULL` without a constant default. It is never null in the domain: the application always writes it, and the entity maps a missing value to `first_seen_at`.
- `external_id_mapping.updated_at` (ADR-0003) is unchanged by this ADR. Automation never updates or re-points a mapping (ADR-0004), so it equals `created_at`.
- `source_health.updated_at` ([ADR-0005](0005-adapter-architecture.md)) is a different column with its own meaning and is out of scope here.

### 6. Exclusivity and lifecycle are never updated
- Both are set once, when the product is created: `exclusivity` from the curated file, `lifecycle` from the record (`UNKNOWN` unless the curated file states one; TCGdex states none).
- Later records never change them (`test_single_lifecycle_is_never_updated`; the sealed case in `test_authority_updates_non_key_attributes`).
- Why:
  - **lifecycle** is a state axis ([context §5.4](../context.md#54-states-two-separate-axes)). Its changes are the `PREORDER`, `COMING_SOON` and `LAUNCH` events of P5 Discovery, which needs its own rules, not a catalog import;
  - **exclusivity:** a changed exclusivity usually means a different SKU, and ADR-0003 separates those with `edition`. So a changed value in the file is more likely a new product than a correction. A real correction is a deliberate edit by a person.

### Amendments to other decisions
- **ADR-0003 is amended, not edited.** `card_set` and `product` also have `updated_at` (`UtcDateTime`, after `first_seen_source`), with the meaning of rule 5. Read its column lists with this column.
- **ADR-0004 is amended, not edited.**
  - "Idempotency", "`LINK_EXISTING` through step 3 writes nothing", now reads: it writes no mapping, no candidate and no new row. When the link comes from the entity's authority and an attribute of rule 2 changed, only those attributes and `updated_at` are written.
  - "Re-match rules", last bullet: the list "(name, rarity, release date, MSRP)" is exhaustive, under rules 2 to 4 and 6.
- ADR-0002, ADR-0005, ADR-0006, ADR-0007 and ADR-0008 are unchanged.

## Alternatives
- **Leave the rules in code, data contracts and STATUS only.** No ADR to write. Rejected: they are durable identity rules. ADR-0004's "writes nothing" reads against them, and a later reader of ADR-0003 or ADR-0004 alone would miss them (PR #50 review).
- **Edit ADR-0003 and ADR-0004.** The shortest text. Rejected: an Accepted ADR is never edited (template, `AGENTS.md`).
- **Supersede ADR-0003 and ADR-0004 with new full ADRs.** Rejected: it would rewrite two long accepted decisions for a narrow change and lose their review history.
- **Last language wins, or one stored name per language.** Last-wins would rename a set back and forth with the language order. Per-language names need a new table, and nothing reads them before the P10 dashboard. Rejected; see revisit conditions.
- **A missing value clears the stored one** (the source is the whole truth). Rejected: ES completeness is 88.7 % ([`tcgdex.md`](../sources/tcgdex.md)). One partial payload would erase rarity or a release date that an earlier run stored.
- **`updated_at` on every link** ("last confirmed"). Rejected: it writes every linked row on every import (tens of thousands on a full import), grows the WAL, and breaks "a rerun writes nothing". A separate `last_seen_at` column can be added if a need appears.
- **Let the authority update exclusivity and lifecycle.** Rejected for the reasons in the Decision. Lifecycle gets its rules in P5.

## Consequences
- **Easier:**
  - one place states which catalog values can change, who changes them and when;
  - P5 (candidate review, lifecycle) and P10 (dashboard) can rely on `updated_at` meaning "content changed".
- **Harder:**
  - a wrong value can only be corrected by its authority or by a person, never cleared by a source;
  - a set's name can follow `es` for one run when `en` is missing;
  - no column tells when a row was last confirmed by its source.
- **No code change.** The INC-03-03 PR adds `test_p3_adrs_cover_contract_points` entries for this file. The tests named above already cover the rules.
- **Follow-up:** an ADR that later supersedes ADR-0003 or ADR-0004 carries these rules into its own text.

## Revisit conditions
- A source that is not an authority needs to correct a catalog attribute, for example a retailer's MSRP in P4: that needs a new ADR.
- P5 starts lifecycle and discovery: lifecycle changes get their own rules there.
- A stored value found wrong that its authority no longer sends (so it cannot be cleared) more than 3 times in a phase: add an explicit clear path, a person's action in P5.
- A set name changes language (an `en` name replaced by `es`, or back) more than twice in one phase: consider per-language set names.
- A need for "last confirmed by the source" (stale detection, TD-018): add `last_seen_at` with an additive migration.
- A third catalog language, or `ja` with its own authority: re-check the language order of rule 4.

## Owner decision (OD-12)
**Decided by the Owner on 2026-12-18** ([PR #64](https://github.com/KastaTM/card-market-tracker/pull/64#issuecomment-7845346111)): option (a). The options below are kept as the record.

Accepting this ADR records rules the Owner already approved on 2026-12-12. It adds nothing new.
- **(a) Recommended:** accept as written.
- (b) Change one of the rules, for example per-language set names, or letting a missing value clear a stored one. That is new behaviour: a separate Lane A increment with its own tests, outside INC-03-03.
