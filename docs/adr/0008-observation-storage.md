# 0008 — Observation storage: daily market snapshots, one series per language-agnostic price, and the anomaly rule

| | |
|---|---|
| Status | Proposed |
| Date | 2026-12-18 |

## Context
P3 starts storing CMT's own market-price history, the main asset ([context §8](../context.md#8-production-target-raspberry-pi)). The [P03 contract](../phases/P03-observations/contract.md) (AC-02, OD-11) asks this ADR to fix how, before INC-03-04 builds the store. [Context §6.4](../context.md#64-storage-and-snapshot-strategy-adr-in-phase-3) gives a default proposal; this ADR is the decision it defers to.

Facts that shape the decision:
- **One writer** ([ADR-0002](0002-sqlite-wal-for-mvp.md), [ADR-0006](0006-scheduling.md)): SQLite in WAL mode, every write through the unit of work and the write lock, readers in short transactions. Migrations only add tables, columns and indexes; a table rebuild stops the increment (contract, architectural constraints), and rebuilding a referenced table needs the undecided ADR-0002 foreign-keys exception ([ADR-0003](0003-canonical-identity.md) consequences).
- **Storage forms** (ADR-0003): money as an `INTEGER` in ISO 4217 minor units plus a code, through `Money`; times as 27-character UTC text; stable enums as `CHECK`s, growing ones as lookup tables; `ON DELETE RESTRICT`.
- **The only market source** is `tcgdex-market` ([source](../sources/tcgdex-market.md), [contract](../data-contracts/market-tcgdex-market-v1.md)): Cardmarket EUR reference prices inside each TCGdex card, refreshed daily around 12:30 UTC. Each card block carries one `updated` timestamp, which becomes `observed_at`; CMT adds `fetched_at`. Six fields map to three price types, so `MARKETPLACE_AVG_SOLD` exists with `window_days` none, 1, 7 and 30. Prices have at most 2 decimals, `0` or `null` means no price.
- **Fetch limits** (OD-07 risk acceptance): watchlist only, each set at most once a UTC day, 1 request/s. OD-14 watchlist: 6 sets, 931 cards, daily at 13:15 UTC ± 15 min.
- **The PC service** (OD-15) loses a day when the PC is off all day; a PC that was off at 13:15 UTC may fetch the next morning, before TCGdex's next refresh. Which runs may happen that day is [ADR-0010](../phases/P03-observations/increments.md#inc-03-03)'s decision; this ADR must store whatever they fetch correctly.
- **Language** ([ADR-0007](0007-market-sources-resolve-through-authority-mappings.md), Owner option A): Cardmarket prices a single across languages, so today the adapter fans each price out to every language's product (`en`, `es`) and marks it `language_agnostic`. ADR-0007 asks P3 to decide whether option C (a language-agnostic entity) replaces the fan-out. Choosing option C changes ADR-0003 and stops the increment (contract).
- **Candidates** (ADR-0003, [ADR-0004](0004-matching-strategy.md), ADR-0007): an unresolved printing is observed once against its candidate. A candidate that links is marked `LINKED` to one product (the first language's). A `REJECTED` candidate stands and gets no new observation.
- **Volume** (contract, "Input for ADR-0008"): the `sv06.5` live run gave about 9 prices per card. For 931 cards that is about 8,400 prices a day, or 16,700 rows a day with today's fan-out.
- **Backups** (AC-08): 7 daily, 4 weekly, 6 monthly and 3 pre-migration copies, 20 in all, on one disk (OD-16). The check compares row counts of the history tables against the previous backup.

## Decision
Market reference prices are stored as **one row per series and observed UTC day**, in two new tables, append-only. A language-agnostic price is stored **once** and returned for every language's product when read. A candidate's history stays on the candidate and is **resolved at read time** when it links. The `ANOMALOUS_INPUT` check runs before each insert and its verdict is stored on the row. The details below are complete enough for INC-03-04 to write migration `0007`.

### 1. Tables (migration `0007`)
Two lookup tables (ADR-0003 pattern: `code TEXT PRIMARY KEY`, filled by the migration, one test per table that it holds exactly its domain enum):
- `price_type`: the `PriceType` values (`RETAIL_LISTING`, `MARKETPLACE_LOWEST`, `MARKETPLACE_TREND`, `MARKETPLACE_AVG_SOLD`, `MSRP`). A lookup table, not a `CHECK`, because the list grows through data contracts (context §5.5) and `market_series` will be referenced, so it must never need a rebuild.
- `anomaly_reason`: a new domain enum `AnomalyReason` with `ABOVE_REFERENCE`, `BELOW_REFERENCE`. A lookup table because later quality rules add reasons and `market_snapshot` is the largest table.

**`market_series`**: what is priced over time. Small (about 8,400 rows for the watchlist), immutable once written. `sqlite_autoincrement`.

| Column | Type | Rule |
|---|---|---|
| `id` | `INTEGER` PK `AUTOINCREMENT` | |
| `source` | `TEXT NOT NULL` | source ID from `docs/sources/` (`tcgdex-market`) |
| `price_type` | `TEXT NOT NULL` | FK `price_type.code` |
| `window_days` | `INTEGER NOT NULL` | `CHECK (typeof(window_days) = 'integer' AND window_days BETWEEN 0 AND 365)`; **0 = the source states no window** (`low`, `trend`, `avg`) |
| `currency` | `TEXT NOT NULL` | `CHECK (currency GLOB '[A-Z][A-Z][A-Z]')`; fixed for the life of the series |
| `vat` | `TEXT NOT NULL` | `CHECK` in `VatBasis` (`INCLUDED`, `EXCLUDED`, `UNKNOWN`) |
| `language_agnostic` | `INTEGER NOT NULL` | `CHECK (language_agnostic IN (0, 1))` |
| `product_id` | `INTEGER NULL` | FK `product.id` |
| `candidate_id` | `INTEGER NULL` | FK `candidate_product.id` |
| `created_at` | `TEXT NOT NULL` | `UtcDateTime` |

- `ck_market_series_owner`: `(product_id IS NULL) <> (candidate_id IS NULL)`. Exactly one owner: a canonical product or a candidate, never both, never neither.
- `UNIQUE (product_id, source, price_type, window_days)` and `UNIQUE (candidate_id, source, price_type, window_days)`. Plain, not partial: the owner `CHECK` leaves exactly one of the two non-null, SQLite never matches `NULL`s in a unique index, so rows of the other owner kind never collide, and the planner uses the indexes without partial-index rules.
- `window_days` is `NOT NULL` with the 0 sentinel because a nullable column would let `(product, source, MARKETPLACE_TREND, NULL)` be inserted twice (SQLite treats `NULL`s as distinct). The domain keeps `int | None`; the repository maps `None` to 0 and back.

**`market_snapshot`**: one value of one series on one UTC day. `WITHOUT ROWID` (`sqlite_with_rowid=False`), so the rows are clustered by series and day and the primary key is the only index.

| Column | Type | Rule |
|---|---|---|
| `series_id` | `INTEGER NOT NULL` | FK `market_series.id` |
| `day` | `TEXT NOT NULL` | `IsoDate`; `CHECK (day = substr(observed_at, 1, 10))` |
| `amount_minor` | `INTEGER NOT NULL` | `CHECK (typeof(amount_minor) = 'integer' AND amount_minor > 0)` |
| `observed_at` | `TEXT NOT NULL` | `UtcDateTime`, the source's timestamp (TCGdex `updated`) |
| `fetched_at` | `TEXT NOT NULL` | `UtcDateTime`, when CMT read it |
| `anomaly_reason` | `TEXT NULL` | FK `anomaly_reason.code`; `NULL` = not flagged; set = flagged `ANOMALOUS_INPUT` for that reason |
| `check_reference_minor` | `INTEGER NULL` | `CHECK (check_reference_minor IS NULL OR (typeof(check_reference_minor) = 'integer' AND check_reference_minor > 0))`; the reference the verdict compared against |
| `lasting_move` | `INTEGER NOT NULL DEFAULT 0` | `CHECK (lasting_move IN (0, 1))`; 1 = accepted by the lasting-move rule (section 7) |

- Primary key `(series_id, day)`: the snapshot key. A duplicate is rejected by the database.
- `ck_market_snapshot_verdict`: `NOT (lasting_move = 1 AND anomaly_reason IS NOT NULL) AND ((anomaly_reason IS NOT NULL OR lasting_move = 1) = (check_reference_minor IS NOT NULL))`. A reference is stored exactly when the row is flagged or accepted a lasting move; plain rows carry none (no `NULL` costs a byte of payload).
- All foreign keys `ON DELETE RESTRICT`. Constraint names follow `NAMING_CONVENTION` in `models.py`.

Both tables are **append-only**: automation never updates or deletes a row. That makes the AC-08 "row counts never shrink" check exact, and a stored verdict is never rewritten.

Migration `0007` also adds the six TD-008 indexes (`CREATE INDEX`, no rebuild). One of them, `candidate_product.linked_product_id`, serves the candidate step of the history query (section 8). Downgrade drops the four new tables and the six indexes; the update procedure takes a pre-migration backup first (AC-08).

### 2. Snapshot key and day
- **Key:** owner (a canonical product, which fixes the printing through its variant, or a candidate, whose external ID `card:<id>:<printing>` fixes it), `source`, `price_type`, `window_days`, and `day`. The first four are the series, `day` is the snapshot.
- **The day is the UTC date of `observed_at`**, not of `fetched_at`. The database enforces it (`ck_market_snapshot_day`).
- Example, a missed day under OD-15: the PC is off at 13:15 UTC on 2026-12-20 and fetches at 07:05 UTC on 2026-12-21. TCGdex still serves the block of 2026-12-20 (`updated` 12:30 UTC). The rows are stored for **2026-12-20**, which fills the missed day with its true value. If ADR-0010 also lets the 13:15 run happen on 2026-12-21, its rows (`updated` 2026-12-21) are stored for 2026-12-21. Both days are complete and correct.
- Both timestamps are stored on every row: `observed_at` gives the day and the age of a value, `fetched_at` shows when CMT learned it (a late fetch is visible as a gap between the two).

### 3. Changes within a day, and no change between days
- **Same key, same amount** (a rerun, a replay, or TCGdex re-stamping an unchanged block on the same day): nothing is written. Counted as `already_stored`. This makes reruns idempotent (AC-05).
- **Same key, different amount** (a second refresh of the same UTC day reaching CMT): **the stored row wins**, nothing is written, counted as `conflicting`, and logged `observation.same_day_conflict` at WARNING with series and day. Under the OD-07 limit of one fetch per set per day this should not happen; when it does, it is visible, and the stored history is never rewritten.
- **TCGdex did not refresh** (`updated` still yesterday's): the key exists, so nothing is written. The day stays without a row: the source published nothing new, and the latest value's age (now minus `observed_at`) grows.
- **Unchanged value with a fresh `updated`:** a new row with the same amount. One row per observed day, whether or not the value moved.
- **Telling a gap from an unchanged price:** a missing day is a gap (no fetch, or no refresh at the source); a row with the same amount as the day before is a confirmed unchanged price. No row ever stands for more than one day.

### 4. Language-agnostic prices: one stored series (amends ADR-0007)
- A price the source states across languages is stored **once**, in a series with `language_agnostic = 1` owned by one **anchor product**.
- **Sibling group** of a single: the `SINGLE` products with the same `set_id`, `number` and `variant`, in any language. In an `INTERNATIONAL` set that is its `en` and `es` products. A `JAPAN` set is a different `set_id`, so Japanese products are never siblings, which matches Cardmarket (JP singles are separate products). Sealed products have no sibling group; a language-agnostic series for a sealed product is refused by the domain until an ADR defines one.
- **Anchor rule (writer):** the products resolved for a printing come in catalog language order (`en`, then `es`), as in ADR-0007. If a product of the sibling group of the first one already owns a language-agnostic series with that `source`, `price_type` and `window_days`, the rows go there; otherwise a new series is created for the first product. So an `es` product imported before `en` keeps its series when `en` arrives, and the history never splits.
- **Invariant:** per sibling group and (`source`, `price_type`, `window_days`), at most one product-owned language-agnostic series. The single writer enforces it inside the card's transaction; `qa` tests it. A database constraint cannot, because the group lives in the `product` rows.
- **Read rule:** asking for product P returns P's own series and the language-agnostic series of P's siblings, each row marked `language_agnostic`. A language-specific series (`language_agnostic = 0`) is returned only for its own product. So a fanned-out price is never presented as language-specific and never stored or counted twice.
- **Why this is not option C:** a series is storage, not identity. It has no natural key, no external-ID mapping, is never matched, and is owned by an existing product or candidate, which is what ADR-0003 already allows observations to reference. `product`, `external_id_mapping` and `candidate_product` do not change, so ADR-0003 does not change.

### 5. Candidate history
- An unresolved printing writes to a series owned by its candidate (`candidate_id`), as ADR-0007 already does in memory.
- **When the candidate becomes `LINKED`,** nothing moves. The read rule for product P also returns the series of every candidate `LINKED` to P, and, when the series is language-agnostic, of every candidate `LINKED` to a sibling of P. New prices from then on go to the product's series (section 4).
- **Order inside the card's transaction:** link the candidate first, then write. The writer skips day D when any series that the read rule returns for P and that key already has day D (for example the candidate's row from an earlier fetch the same day), so one logical price never has two rows for a day.
- **`REJECTED`:** a person's decision stands. No new row is written for that printing (ADR-0007). Rows written while the candidate was `OPEN` stay stored, are never deleted, and are never resolved to any product.
- If a person later corrects a link (P5), the history follows the new `linked_product_id` with no data change.

### 6. Money and time
- The writer converts with `Money(amount, currency).to_minor_units()` and the reader with `Money.from_minor_units(amount_minor, series.currency)`: exact, no rounding, no `REAL`, no `float`. TCGdex prices have at most 2 decimals and EUR has 2 minor units, so **minor units** lose nothing; the ADR-0003 revisit condition on finer precision does not apply.
- An observation whose currency differs from its series' currency is refused and the card's unit fails (`INVALID_PAYLOAD`): a currency change is a breaking contract change, never a conversion.
- `amount_minor > 0`: the contract turns `0` and `null` into "no price", so a stored zero would be a bug.
- `observed_at` and `fetched_at` use the ADR-0003 text form; `day` uses the `IsoDate` form.

### 7. Anomaly rule (`ANOMALOUS_INPUT`)
A pure function in `observations/` (INC-03-06). Input: the new amount v (minor units), its day D, and the rows of the **same stored series** with `day` in [D − 30, D − 1], newest first. Output: `anomaly_reason`, `check_reference_minor`, `lasting_move`. It never changes the amount. All arithmetic is on integers.

| Parameter | Value |
|---|---|
| Lookback | 30 days before D |
| Reference | median of the **last 7 eligible values** in the lookback; for an even count, the lower middle value |
| Minimum history | 3 eligible values; fewer → no verdict, stored unflagged, `check_reference_minor` `NULL` |
| High | v ≥ 4 × ref **and** v − ref ≥ 100 minor units (1.00 EUR) → `ABOVE_REFERENCE` |
| Low | 4 × v ≤ ref **and** ref − v ≥ 100 minor units → `BELOW_REFERENCE` |
| Lasting move | the value would be flagged, the 2 most recent rows in the lookback are flagged with the **same** reason, and the three values are within a factor 1.5 of each other (2 × max ≤ 3 × min) → stored **unflagged** with `lasting_move = 1` and the old reference |

- **Eligible values:** unflagged rows. A flagged value never enters the reference, except through the lasting-move rule: once the latest `lasting_move` row L exists, rows older than the 2 rows immediately before L are ineligible, and those 2 flagged rows become eligible. The reference restarts at the new level.
- **Zero history:** a new series, or one with no row in the last 30 days, is not checked until it has 3 eligible values.
- The 1.00 EUR floor keeps bulk cards quiet; the factor 4 is above normal daily moves and far below the decimal-shift errors (×10, ×100) this check exists for.
- A series that starts when a candidate links begins with no history, so its first 3 values are not checked.
- Logs and counts: `anomalies_flagged_total` per flagged row; the run log counts `flagged` and `lasting_moves`; each lasting move is logged `observation.lasting_move` at WARNING, because the same rule also accepts a source error that lasts 3 days.

Worked examples (EUR, one series each):
1. **80 → 0.80.** Last 7 eligible: 79.00, 80.50, 80.00, 81.20, 79.80, 80.10, 80.40; median 80.10 (8010). v = 80: 4 × 80 = 320 ≤ 8010 and 8010 − 80 = 7930 ≥ 100 → `BELOW_REFERENCE`, reference 8010 stored. Next day 80.30: the 0.80 is not eligible, the reference is still 80.10 → not flagged.
2. **0.02 → 0.10.** Eligible: 0.02, 0.02, 0.03, 0.02, 0.02; reference 2. v = 10 ≥ 4 × 2, but 10 − 2 = 8 < 100 → not flagged. Against that reference, only a value of 1.02 EUR or more is flagged.
3. **A real lasting doubling, 20.00 → 40.00.** 4000 < 4 × 2000 → not flagged on day 1. On the following days at 40–41 the reference stays 20.00 while most of the last 7 values are old, and becomes 40.00 from day 5, once 4 of the last 7 are new. Never flagged.
4. **A move above ×4, 3.00 → 15.00 (shows the lasting-move rule).** Day 1: 15.00 vs 3.00 → `ABOVE_REFERENCE`. Day 2: 14.50 vs 3.00 (flagged values are not eligible) → `ABOVE_REFERENCE`. Day 3: 15.20 would be flagged; the 2 rows before are flagged `ABOVE_REFERENCE`; 2 × 1520 = 3040 ≤ 3 × 1450 = 4350 → stored unflagged, `lasting_move = 1`, reference 300. Day 4: eligible are 15.00, 14.50, 15.20; reference 15.00; 15.40 → not flagged.
5. **No history.** A new series stores 120.00, 0.50 and 118.00 unflagged. The fourth value is checked against median(120.00, 0.50, 118.00) = 118.00: one bad value among three does not move the median.

### 8. Main queries and indexes
The history query (by product, source, price type, window, day range), for INC-03-07:
1. P's sibling group: `product WHERE kind = 'SINGLE' AND set_id = ? AND number = ? AND variant = ?` (uses `uq_product_single_key`). A sealed product is its own group.
2. Candidates linked to the group: `candidate_product WHERE status = 'LINKED' AND linked_product_id IN (…)` (TD-008 index).
3. Series: `UNION ALL` of `product_id IN (group)` and `candidate_id IN (linked)`, each with `source`, `price_type`, `window_days`; series of another product or of a candidate linked to another product are kept only when `language_agnostic = 1`. Each side uses its unique index.
4. Snapshots: `market_snapshot WHERE series_id IN (…) AND day BETWEEN ? AND ?`, `anomaly_reason IS NULL` unless anomalies are asked for, `ORDER BY day`. Uses the primary key. The latest value with its age is the same with `ORDER BY day DESC LIMIT 1` per series.

`EXPLAIN QUERY PLAN` on a scratch database with this schema and one year of rows: every step is a `SEARCH` on an index or the primary key, no `SCAN`. Step 4 adds a temporary B-tree only to merge several series (at most a few hundred rows). A single `OR` across both owner columns made SQLite skip-scan one index, so step 3 uses `UNION ALL`. No other index is needed in P3.

### 9. Raw payload retention
Decided here, built in P4 (contract, out of scope; registered as debt by INC-03-02):
- **Where:** files under `<data dir>/raw/<source>/<UTC date>/`, one gzip file per response, named by run ID and sequence. Never in the database and never in backups, so the 20 copies stay small.
- **What:** the response body, the HTTP status and the URL without its query string (TD-014). Never request headers, cookies or keys.
- **How long:** 7 days, or until the whole `raw/` folder passes 1 GB, oldest day first, whichever comes first. A maintenance job prunes; it deletes only folders whose names match the date pattern.
- **Terms:** a source whose terms forbid keeping responses has retention 0, stated in its `docs/sources/` file.
- **Fixtures:** a person, or an agent inside an increment, promotes a sanitized sample to `tests/fixtures/`; never automatic.
- Until P4, no raw payload is kept; TCGdex payloads are validated and dropped, and live-run captures for tests are made by hand (INC-03-05).

### 10. Size projection
Measured on 2026-12-18 with Python's `sqlite3` (SQLite 3.49.1, page size 4096): this schema, its indexes, rows written day by day in card order, realistic amounts and both timestamps in full, 0.2 % flagged.

| Layout | Rows a year | Bytes per row | One year |
|---|---|---|---|
| **This ADR**: one series per price, `WITHOUT ROWID` | 3,066,000 (8,400 a day) | **93.0** (80.5 after `VACUUM`) | **285 MB** |
| Same tables, today's fan-out | 6,095,500 (16,700 a day) | 93.0 | 567 MB |
| One flat rowid table (all columns on each row) plus its unique key index, fan-out | 6,095,500 | 265.2 | 1,616 MB |

- An online backup of each file had exactly the file's size.
- With the catalog (17.6 MB today), the live database is about **0.30 GB after one year**, growing about 0.8 MB a day.
- **With the 20 copies of AC-08:** at most 21 × 0.30 = **6.4 GB** after one year. More precisely, the 6 monthly copies are older and smaller, so about 6.0 GB. Each further year adds about 6 GB.
- Today's fan-out would need 12.3 GB the first year; the flat layout 34 GB.
- The two timestamps are most of each row: the same table without `fetched_at` measured 60.5 bytes per row (60 days, 504,000 rows). That is the first lever if the size ever matters (revisit conditions).

### 11. Retail listings (P4)
Retail listings are stored on change, with `last_seen_at`, in P4's own listing tables, per context §6.4. They reuse `price_type`, `Money` and the anomaly reasons where they fit; they do not reuse `market_snapshot`, whose key is per day. P4 will need its own ADR.

### Amendments to other decisions
- **ADR-0007 is amended, not edited.** Its Language rule ("the price is observed for every language's canonical product") now means: stored once per printing against an anchor product and returned for every language's product when read (section 4). The fan-out moves from write to read; `TcgdexMarketAdapter` stops creating one observation per product (INC-03-05). Its revisit condition "P3 starts storing observations: decide whether option C replaces the fan-out" is settled: option C is not adopted. Its candidate and rejection rules are unchanged.
- **Context §6.4** said "at most one snapshot per product, source and price type per day, unless the value changes". Under the once-a-day fetch limit, an intraday change cannot be observed, so the stored row wins (section 3). Context is not edited.
- **The market data contract** closes its four "Open points for P3" in INC-03-05, pointing here. `MarketObservation` keeps its fields; `product_id` now names the anchor.
- ADR-0002, ADR-0003, ADR-0004 and ADR-0006 are unchanged.

## Alternatives
- **Language: fan-out per product (today).** Every history read is a direct product lookup and nothing new is needed. Rejected: twice the rows (12.3 GB against 6.4 GB with backups after one year). Every future aggregate must remove the duplicates by hand. Histories diverge when a language is imported later: the new product starts empty, so the anomaly check can flag a value on `en` and not on `es`. A candidate links to one product (ADR-0003), so the other language would never see the candidate's history.
- **Language: ADR-0007 option C, a language-agnostic market reference entity.** Clean in principle, but it adds an identity above products and changes ADR-0003, which stops this increment (contract). The one-series rule gives the same storage and the same "never counted twice" guarantee without touching identity. Rejected.
- **Language: one series resolved through a link table filled by the writer** (series ↔ products). Explicit, but the series then has no single owner the database can check, which AC-04's owner constraints need. Closer to an entity grouping products, which is option C. Rejected for the sibling rule, which reads the catalog's existing natural key.
- **Day from `fetched_at`.** Simple, but the morning-after fetch stores 2026-12-20's prices as 2026-12-21. The 20th stays a gap, and a 13:15 run the same day then hits the morning rows' key, so the fresh prices of the 21st are dropped. Rejected.
- **Moving a candidate's history to the product when it links** (rewrite owners). One series afterwards and simpler reads, but it rewrites stored history. It cannot be undone when a person later corrects a wrong link (ADR-0004 calls a wrong link worse than none). It collides when the product already has rows for the same key. It reaches only the one linked product, not its other language. Rejected for read-time resolution through `linked_product_id`.
- **Writing only on change with a "last seen" date.** Fewer rows when prices stand still, but every unchanged day becomes an `UPDATE`. A gap inside a run of equal prices needs an extra rule (extend only if last seen is yesterday). The anomaly reference and P9 averages must expand intervals back into days. The saving is unknown: `avg1`, `avg7`, `avg30` and `trend` move on most days. Rejected; see revisit conditions.
- **Last value of the day wins** (update the row on a same-day change). Fresher, but it rewrites history and breaks append-only. Rejected while the fetch limit makes it unobservable.
- **One flat table with a rowid and a unique key index.** One table, no join, every row self-describing. Measured at 2.85 times the bytes per row (265.2 against 93.0). The key index repeats the long text columns, and rows are not clustered by series. Rejected.
- **Nullable `window_days`.** Truer to the source, but `NULL`s are distinct in a SQLite unique index, so duplicate snapshots of `low` and `trend` would pass. A unique expression index on `coalesce(window_days, 0)` would work, but every query would have to repeat the expression to use it. Rejected for the 0 sentinel.
- **Anomaly flag and reason as `CHECK` enums.** One pattern with the catalog, but a new reason would rebuild the largest table. Rejected for the lookup table.
- **Anomaly rule on mean and standard deviation (z-score).** Common, but one outlier moves both mean and deviation, it needs more history, and it is not integer arithmetic. Rejected for the median.
- **A percentage band (for example ±50 %).** Flags normal moves of `low` and `avg1` on illiquid cards every day. Rejected for the factor plus floor.
- **Raw payloads in the database.** One store, but they would be copied 20 times by the backups and need deletes on the main file. Rejected for files.

## Consequences
- **Easier:** reruns and replays add no rows. Backups compare row counts of two append-only tables. A language imported later sees the full history at once. A link (or a corrected link) changes what a product shows without touching stored data. Each price is checked once, with one verdict.
- **Harder:** every read goes through the sibling and linked-candidate steps (section 8). The query interface (INC-03-07) is the only way in, so no client repeats them. The sibling invariant relies on the single writer and on `qa` tests, not on a constraint. The anchor of a series may be the `es` product.
- **Accepted risks:** a source error that lasts 3 days is accepted as a lasting move (logged at WARNING). A day with the PC off all day stays a gap (OD-15). The first 3 values of any new series are not checked. Flags are never revised after the fact.
- **Follow-up:**
  - INC-03-04: migration `0007`, models, `AnomalyReason` enum, repository interface and SQL implementation, close TD-008.
  - INC-03-05: anchor and read rules in the writer, run counts `stored`, `already_stored`, `conflicting`, close the four open points of the market contract.
  - INC-03-06: the rule of section 7 with the examples as `qa` tests.
  - INC-03-07: the query of section 8.
  - INC-03-08: `market_series` and `market_snapshot` are the history tables of the backup row-count check.
  - TECHNICAL_DEBT: raw-payload retention (section 9), built in P4 (INC-03-02).

## Revisit conditions
- **Volume:** stored rows above 12,000 a day on a 7-day average (estimate 8,400), or the live database above 1 GB: re-project, then consider dropping `fetched_at` (60.5 against 93.0 bytes per row measured) or storing on change.
- **Disk:** the database plus backups above 25 % of the free space of the data drive, or one backup taking more than 5 minutes.
- **Day rule:** any `updated` within 30 minutes of 00:00 UTC in a run, or any `observed_at` later than its `fetched_at` by more than 10 minutes.
- **Same-day conflicts:** `conflicting` above 0 on 3 days within 30.
- **Thresholds:** flagged rows above 0.5 % of a day's stored rows on 3 days within 30; more than 20 lasting moves in 30 days; or one confirmed false flag or missed absurd value reported by the Owner.
- **Language:** a second language-agnostic source, a language-agnostic price for sealed products, a sibling group found with two product-owned series for one key, or one confirmed case where siblings by natural key differ from the authority's mappings.
- **History query:** more than 1 s for one product over one year on the production host.
- **Raw payloads:** the 1 GB cap reached in under 7 days.
- **Referencing rows:** P4 events or P8 signals need one integer ID per snapshot (today the key is `(series_id, day)`).

## Owner decision (OD-11)
Accepting this ADR decides the points below. Each has a recommendation; the alternatives are viable.

1. **Language-agnostic prices.**
   - **(a) Recommended:** one stored series, returned for every language's product when read (section 4); amends ADR-0007.
   - (b) Keep today's fan-out per product: simpler reads, twice the rows, divergent histories (Alternatives).
   - Option C is not offered: it changes ADR-0003 and would stop this increment.
2. **Anomaly thresholds** (section 7).
   - **(a) Recommended:** reference = median of the last 7 eligible values in 30 days, at least 3; flag at ×4 or ÷4 and at least 1.00 EUR apart; a lasting move is accepted on its 3rd consecutive day within ×1.5.
   - (b) More sensitive: ×3 and 0.50 EUR.
   - (c) Slower to accept a move: 5th day instead of 3rd (a real move stays hidden from default reads for 4 days, a lasting source error is accepted later).
3. **Raw payload retention** (section 9).
   - **(a) Recommended:** gzip files outside the database, 7 days or 1 GB, not backed up.
   - (b) 30 days, same cap.
   - (c) Only the payloads of failed units.
4. **Disk on the PC** (fact needed, not a design choice): the data drive of the PC instance should have at least 15 GB free for the first year (6.4 GB projected, kept under 50 %). Please confirm, or name the drive and its free space.
