# 0008 — Observation storage: daily market snapshots, one series per language-agnostic price, and the anomaly rule

| | |
|---|---|
| Status | Accepted |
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
Market reference prices are stored as **one row per series and observed UTC day**, in two new tables, append-only. A language-agnostic price is stored **once** and returned for every language's product when read. A candidate's history stays on the candidate and is **resolved at read time** when it links. Writer, anomaly check and reads all work on one **logical series** per product and key (section 5). The `ANOMALOUS_INPUT` check runs before each insert and its verdict is stored on the row. The details below are complete enough for INC-03-04 to write migration `0007`, and they assume the recommended options of the OD-11 section.

### 1. Tables (migration `0007`)
Two lookup tables (ADR-0003 pattern: `code TEXT PRIMARY KEY`, filled by the migration, one test per table that it holds exactly its domain enum):
- `price_type`: the `PriceType` values (`RETAIL_LISTING`, `MARKETPLACE_LOWEST`, `MARKETPLACE_TREND`, `MARKETPLACE_AVG_SOLD`, `MSRP`). A lookup table, not a `CHECK`, because the list grows through data contracts (context §5.5) and `market_series` is referenced by `market_snapshot`, so it must never need a rebuild.
- `anomaly_reason`: a new domain enum `AnomalyReason` with `ABOVE_REFERENCE`, `BELOW_REFERENCE`. A lookup table because later quality rules add reasons and `market_snapshot` is the largest table.
- Lookup rows are never deleted (`ON DELETE RESTRICT`, and no code path deletes them), so the foreign-key columns `market_series.price_type` and `market_snapshot.anomaly_reason` get no index: a delete of a parent row is the only operation that would scan them, the reasoning of TD-008.

**`market_series`**: what is priced over time. Small (about 8,400 rows for the watchlist), immutable once written. `sqlite_autoincrement`.

| Column | Type | Rule |
|---|---|---|
| `id` | `INTEGER` PK `AUTOINCREMENT` | |
| `source` | `TEXT NOT NULL` | source ID from `docs/sources/` (`tcgdex-market`) |
| `price_type` | `TEXT NOT NULL` | FK `price_type.code` |
| `window_days` | `INTEGER NOT NULL` | `ck_market_series_window_days`: `typeof(window_days) = 'integer' AND window_days BETWEEN 0 AND 365`; **0 = the source states no window** (`low`, `trend`, `avg`) |
| `currency` | `TEXT NOT NULL` | `ck_market_series_currency`: `currency GLOB '[A-Z][A-Z][A-Z]'`; fixed for the life of the series |
| `vat` | `TEXT NOT NULL` | `ck_market_series_vat`: `vat IN ('INCLUDED', 'EXCLUDED', 'UNKNOWN')` (`VatBasis`); fixed for the life of the series |
| `language_agnostic` | `INTEGER NOT NULL` | `ck_market_series_language_agnostic`: `language_agnostic IN (0, 1)` |
| `product_id` | `INTEGER NULL` | FK `product.id` |
| `candidate_id` | `INTEGER NULL` | FK `candidate_product.id` |
| `created_at` | `TEXT NOT NULL` | `UtcDateTime` |

- `ck_market_series_owner`: `(product_id IS NULL) <> (candidate_id IS NULL)`. Exactly one owner: a canonical product or a candidate, never both, never neither.
- `uq_market_series_product_id_source_price_type_window_days` and `uq_market_series_candidate_id_source_price_type_window_days`: `UNIQUE` on each owner column plus `source`, `price_type`, `window_days`. Plain, not partial: the owner `CHECK` leaves exactly one of the two non-null, SQLite never matches `NULL`s in a unique index, so rows of the other owner kind never collide, and the planner uses the indexes without partial-index rules.
- `window_days` is `NOT NULL` with the 0 sentinel because a nullable column would let `(product, source, MARKETPLACE_TREND, NULL)` be inserted twice (SQLite treats `NULL`s as distinct). The domain keeps `int | None` and **refuses 0**: `MarketObservation.window_days` is `None` or 1–365. The repository maps `None` to 0 and 0 back to `None`, so the mapping is exact both ways.

**`market_snapshot`**: one value of one series on one UTC day. `WITHOUT ROWID` (`sqlite_with_rowid=False`), so the rows are clustered by series and day and the primary key is the only index.

| Column | Type | Rule |
|---|---|---|
| `series_id` | `INTEGER NOT NULL` | FK `market_series.id` |
| `day` | `TEXT NOT NULL` | `IsoDate`; `ck_market_snapshot_day`: `day = substr(observed_at, 1, 10)` |
| `amount_minor` | `INTEGER NOT NULL` | `ck_market_snapshot_amount_minor`: `typeof(amount_minor) = 'integer' AND amount_minor > 0` |
| `observed_at` | `TEXT NOT NULL` | `UtcDateTime`, the source's timestamp (TCGdex `updated`) |
| `fetched_at` | `TEXT NOT NULL` | `UtcDateTime`, when CMT read it |
| `anomaly_reason` | `TEXT NULL` | FK `anomaly_reason.code`; `NULL` = not flagged; set = flagged `ANOMALOUS_INPUT` for that reason |
| `check_reference_minor` | `INTEGER NULL` | `ck_market_snapshot_check_reference_minor`: `check_reference_minor IS NULL OR (typeof(check_reference_minor) = 'integer' AND check_reference_minor > 0)`; the reference the check compared against; `NULL` = not checked (not enough history) |
| `lasting_move` | `INTEGER NOT NULL DEFAULT 0` | `ck_market_snapshot_lasting_move`: `lasting_move IN (0, 1)`; 1 = accepted by the lasting-move rule (section 7) |

- Primary key `pk_market_snapshot` `(series_id, day)`: the stored snapshot key. A duplicate is rejected by the database.
- `ck_market_snapshot_verdict`: `NOT (lasting_move = 1 AND anomaly_reason IS NOT NULL) AND (check_reference_minor IS NOT NULL OR (anomaly_reason IS NULL AND lasting_move = 0))`. A flagged row and a lasting-move row always carry their reference; any other row may carry one. The writer stores the reference on **every checked row**, so `NULL` means "not checked".
- All foreign keys `ON DELETE RESTRICT`. In `models.py` every `CHECK` above is a `CheckConstraint` with the short name after the table prefix (`name="window_days"`, `"owner"`, `"verdict"`, …), so `NAMING_CONVENTION` yields exactly the names listed here; unique, foreign-key and primary-key names come from the same convention.

Both tables are **append-only**: automation never updates or deletes a row. That makes the AC-08 "row counts never shrink" check exact, and a stored verdict is never rewritten.

Migration `0007` also adds the six TD-008 indexes (`CREATE INDEX`, no rebuild). One of them, `candidate_product.linked_product_id`, serves the candidate step of the history query (section 8). Downgrade drops the four new tables and the six indexes; the update procedure takes a pre-migration backup first (AC-08).

### 2. Snapshot key and day
- **Stored key:** owner (a canonical product, which fixes the printing through its variant, or a candidate, whose external ID `card:<id>:<printing>` fixes it), `source`, `price_type`, `window_days`, and `day`. The first four are the series, `day` is the snapshot. **Logical key:** the logical series of section 5 plus `day`; the writer never stores two rows for one logical key.
- **The day is the UTC date of `observed_at`**, not of `fetched_at`. The database enforces it (`ck_market_snapshot_day`).
- Example, a missed day under OD-15: the PC is off at 13:15 UTC on 2026-12-20 and fetches at 07:05 UTC on 2026-12-21. TCGdex still serves the block of 2026-12-20 (`updated` 12:30 UTC). The rows are stored for **2026-12-20**, which fills the missed day with its true value. If ADR-0010 also lets the 13:15 run happen on 2026-12-21, its rows (`updated` 2026-12-21) are stored for 2026-12-21. Both days are complete and correct.
- **A future `observed_at` is invalid input.** The adapter checks it at the boundary: `observed_at > fetched_at + 10 minutes` fails the card's unit with `INVALID_PAYLOAD`, and nothing of that card is written. INC-03-05 adds the rule to the market data contract's validation list as a V1 revision. A PC clock more than 10 minutes behind therefore fails every card visibly instead of storing prices under a wrong day.
- Both timestamps are stored on every row: `observed_at` gives the day and the age of a value, `fetched_at` shows when CMT learned it (a late fetch is visible as a gap between the two).
- **Evidence asked of INC-03-05:** its live run records `fetched_at − observed_at` for every card (minimum, median, maximum) in the PR body, to confirm that `updated` is a daily refresh time and not the time of the response (revisit conditions).

### 3. Changes within a day, and no change between days
The writer compares the new amount with the row the logical series already holds for that day, if any (the row chosen by the precedence of section 5):
- **No row for that day:** inserted. Counted as `stored`.
- **A row with the same amount** (a rerun, a replay, TCGdex re-stamping an unchanged block on the same day, or TCGdex not refreshing at all, so `updated` is still yesterday's): nothing is written. Counted as `unchanged`, the contract's run-log term; here it means "this logical key is already stored with this amount", not "same amount as yesterday". This makes reruns idempotent (AC-05).
- **A row with a different amount** (a second refresh of the same UTC day reaching CMT): **the stored row wins**, nothing is written, counted as `conflicting`, and logged `observation.same_day_conflict` at WARNING with series and day. Under the OD-07 limit of one fetch per set per day this should not happen; when it does, it is visible, and the stored history is never rewritten.
- **Unchanged value with a fresh `updated`:** a new day, so a new row with the same amount. One row per observed day, whether or not the value moved.
- **Telling a gap from an unchanged price:** a missing day is a gap (no fetch, or no refresh at the source); a row with the same amount as the day before is a confirmed unchanged price. No row ever stands for more than one day.

### 4. Language-agnostic prices: one stored series (amends ADR-0007)
- A price the source states across languages is stored **once**, in a series with `language_agnostic = 1` owned by one **anchor product**.
- **Sibling group** of a single: the `SINGLE` products with the same `set_id`, `number` and `variant`, in any language. In an `INTERNATIONAL` set that is its `en` and `es` products. A `JAPAN` set is a different `set_id`, so Japanese products are never siblings, which matches Cardmarket (JP singles are separate products). Sealed products have no sibling group; a language-agnostic series for a sealed product is refused by the domain until an ADR defines one.
- **Who picks the anchor:** the SQL observation repository, inside the card's unit-of-work transaction. The adapter passes the products it resolved through the authority's mappings, in catalog language order (`en`, then `es`, as in ADR-0007), with the card's prices; it never queries series itself.
- **Anchor rule:** if a product of the sibling group of the first resolved product already owns a language-agnostic series with that `source`, `price_type` and `window_days`, the rows go there; otherwise a new series is created for the first product. So an `es` product imported before `en` keeps its series when `en` arrives, and the history never splits.
- **Mapping and sibling group disagree:** if a resolved product is not in the sibling group of the first one, the price is still stored once, in the anchor's series. The repository logs `observation.sibling_mismatch` at WARNING (card, products) and the run counts `sibling_mismatches`. That product does not see the price until the catalog is corrected (revisit conditions).
- **Invariant:** per sibling group and (`source`, `price_type`, `window_days`), at most one product-owned language-agnostic series. The single writer enforces it inside the card's transaction; `qa` tests it. A database constraint cannot, because the group lives in the `product` rows. If it is ever broken, the precedence of section 5 still returns one value per day.
- **Language-specific series** (`language_agnostic = 0`, no source today) belong to their own product only.
- **Why this is not option C:** a series is storage, not identity. It has no natural key, no external-ID mapping, is never matched, and is owned by an existing product or candidate, which is what ADR-0003 already allows observations to reference. `product`, `external_id_mapping` and `candidate_product` do not change, so ADR-0003 does not change.

### 5. Logical series and candidate history
**Definition.** For a product P and a key K = (`source`, `price_type`, `window_days`), the logical series L(P, K) is the set of stored series with key K that are:
1. owned by P;
2. owned by a sibling of P, with `language_agnostic = 1`;
3. owned by a candidate `LINKED` to P;
4. owned by a candidate `LINKED` to a sibling of P, with `language_agnostic = 1`.

For a candidate that is `OPEN` or `REJECTED`, L is its own series only.

**One value per day.** When several rows of L share a day, the precedence above picks one: the lower item number wins (a product-owned series over a candidate's, P's own over a sibling's), and within one item the lowest `market_series.id` wins (the oldest series). The precedence applies before the anomaly filter: if the chosen row is flagged, a default read has no value that day; it is never filled from a lower row. The other rows stay stored and are never returned. Two rows on one day appear only after a corrected link (P5) or a broken sibling invariant; `qa` covers it with `test_relink_with_overlapping_days_returns_one_value_per_day`.

**Who uses it:**
- the writer's same-day comparison (section 3), on L(anchor, K);
- the anomaly reference (section 7), on L(anchor, K), so a product's first values after a candidate links are checked against the candidate's history;
- every read and the latest value with its age (section 8): one latest value per logical series, not per stored series (AC-07).

**Candidates:**
- An unresolved printing writes to a series owned by its candidate (`candidate_id`), as ADR-0007 already does in memory.
- **When the candidate becomes `LINKED`,** nothing moves: items 3 and 4 bring its history into the product's logical series. New prices from then on go to the anchor's series (section 4).
- **Order inside the card's transaction:** link the candidate first, then compare and write, so a day the candidate already holds is counted `unchanged` or `conflicting`, never stored twice.
- **`REJECTED`:** a person's decision stands. No new row is written for that printing (ADR-0007). Rows written while the candidate was `OPEN` stay stored, are never deleted, and are never resolved to any product.
- If a person later corrects a link (P5), the history follows the new `linked_product_id` with no data change.

### 6. Money, VAT and time
- The writer converts with `Money(amount, currency).to_minor_units()` and the reader with `Money.from_minor_units(amount_minor, series.currency)`: exact, no rounding, no `REAL`, no `float`. TCGdex prices have at most 2 decimals and EUR has 2 minor units, so **minor units** lose nothing; the ADR-0003 revisit condition on finer precision does not apply.
- An observation whose `currency` or `vat` differs from its series' is refused and the card's unit fails (`INVALID_PAYLOAD`): a change of either is a breaking contract change, never a conversion and never a second series.
- `amount_minor > 0`: the contract turns `0` and `null` into "no price", so a stored zero would be a bug.
- `observed_at` and `fetched_at` use the ADR-0003 text form; `day` uses the `IsoDate` form.

### 7. Anomaly rule (`ANOMALOUS_INPUT`)
A pure function in `observations/` (INC-03-06). Input: the new amount v (minor units), its day D, the series' currency, and the rows of the **logical series** L(anchor, K) (section 5) with `day` in [D − 30, D − 1], one per day after precedence, newest first. Output: `anomaly_reason`, `check_reference_minor`, `lasting_move`. It never changes the amount. All arithmetic is on integers.

| Parameter | Value |
|---|---|
| Lookback | 30 days before D |
| Reference | median of the **last 7 eligible values** in the lookback; for an even count, the lower middle value |
| Minimum history | 3 eligible values; fewer → not checked, stored unflagged, `check_reference_minor` `NULL` |
| Floor | 100 minor units (1.00 EUR). Defined for EUR only: the function refuses a currency without a floor, so a new currency needs an amendment of this ADR |
| High | v ≥ 4 × ref **and** v − ref ≥ floor → `ABOVE_REFERENCE` |
| Low | 4 × v ≤ ref **and** ref − v ≥ floor → `BELOW_REFERENCE` |
| Lasting move | the value would be flagged, the 2 most recent rows in the lookback are flagged with the **same** reason, and the three values are within a factor 1.5 of each other (2 × max ≤ 3 × min) → stored **unflagged** with `lasting_move = 1` and the old reference |

- Every checked row stores its reference in `check_reference_minor`, flagged or not.
- **Eligible values:** unflagged rows of the lookback. If the lookback holds a `lasting_move` row, let L be the latest one: rows older than the 2 rows immediately before L are ineligible, and those 2 flagged rows become eligible. The reference restarts at the new level. A flagged value enters the reference only this way.
- **Zero history:** a new logical series, or one with no row in the last 30 days, is not checked until it has 3 eligible values.
- The 1.00 EUR floor keeps bulk cards quiet; the factor 4 is above normal daily moves and far below the decimal-shift errors (×10, ×100) this check exists for.
- **Inverse cost of the lasting-move rule:** a source error that lasts 3 days is accepted on its third day, and the correct prices that follow are then flagged for 2 days before the same rule accepts them again (example 6). If the returning prices vary by more than ×1.5 from day to day, they stay flagged until the error rows leave the 30-day lookback; the series is then unchecked until it has 3 eligible values again. So it heals without a person in at most about 30 days.
- Logs and counts: `anomalies_flagged_total` per flagged row; the run log counts `flagged` and `lasting_moves`; each lasting move is logged `observation.lasting_move` at WARNING, because the rule cannot tell a real move from a lasting source error.

Worked examples (EUR, one logical series each):
1. **80 → 0.80.** Last 7 eligible: 79.00, 80.50, 80.00, 81.20, 79.80, 80.10, 80.40; median 80.10 (8010). v = 80: 4 × 80 = 320 ≤ 8010 and 8010 − 80 = 7930 ≥ 100 → `BELOW_REFERENCE`, reference 8010 stored. Next day 80.30: the 0.80 is not eligible, the reference is still 80.10 → not flagged.
2. **0.02 → 0.10.** Eligible: 0.02, 0.02, 0.03, 0.02, 0.02; reference 2. v = 10 ≥ 4 × 2, but 10 − 2 = 8 < 100 → not flagged. Against that reference, only a value of 1.02 EUR or more is flagged.
3. **A real lasting doubling, 20.00 → 40.00.** 4000 < 4 × 2000 → not flagged on day 1. On the following days at 40–41 the reference stays 20.00 while most of the last 7 values are old, and becomes 40.00 from day 5, once 4 of the last 7 are new. Never flagged.
4. **A move above ×4, 3.00 → 15.00 (the lasting-move rule).** Day 1: 15.00 vs 3.00 → `ABOVE_REFERENCE`. Day 2: 14.50 vs 3.00 (flagged values are not eligible) → `ABOVE_REFERENCE`. Day 3: 15.20 would be flagged; the 2 rows before are flagged `ABOVE_REFERENCE`; 2 × 1520 = 3040 ≤ 3 × 1450 = 4350 → stored unflagged, `lasting_move = 1`, reference 300. Day 4: eligible are 15.00, 14.50, 15.20; reference 15.00; 15.40 → not flagged.
5. **No history.** A new logical series stores 120.00, 0.50 and 118.00 unchecked. The fourth value is checked against median(120.00, 0.50, 118.00) = 118.00: one bad value among three does not move the median.
6. **A 3-day source error, 80.00 → 0.80 → 80.00.** Days 1–2: 0.80 → `BELOW_REFERENCE`. Day 3: 0.80 → lasting move, accepted. Day 4: 80.00 against reference 0.80 → `ABOVE_REFERENCE`. Day 5: the row before (day 3) is not flagged → `ABOVE_REFERENCE`. Day 6: 80.00, days 4–5 flagged `ABOVE_REFERENCE`, within ×1.5 → lasting move, accepted; the reference is back at 80.00 from day 7. Two correct days stay flagged.

### 8. Main queries and indexes
The history query (by product, source, price type, window, day range), for INC-03-07:
1. P's sibling group: `product WHERE kind = 'SINGLE' AND set_id = ? AND number = ? AND variant = ?` (uses `uq_product_single_key`). A sealed product is its own group.
2. The logical series, as one `UNION ALL`:
   - `market_series WHERE product_id IN (group) AND source = ? AND price_type = ? AND window_days = ? AND (product_id = P OR language_agnostic = 1)`;
   - `candidate_product c JOIN market_series ON candidate_id = c.id WHERE c.status = 'LINKED' AND c.linked_product_id IN (group) AND source = ? AND price_type = ? AND window_days = ? AND (c.linked_product_id = P OR language_agnostic = 1)`.
   The result carries each series' precedence item (section 5).
3. Snapshots: `market_snapshot WHERE series_id IN (…) AND day BETWEEN ? AND ? ORDER BY day`, then one row per day by precedence, then `anomaly_reason IS NULL` unless anomalies are asked for. Uses the primary key.
4. **Latest value with its age:** the newest day of the logical series after precedence and, by default, without flagged rows; its age is now minus its `observed_at`. One per logical series.

The anomaly reference (section 7) reads the same logical series with `day BETWEEN D − 30 AND D − 1`.

`EXPLAIN QUERY PLAN` on a scratch database with this schema and one year of rows (3,068,000 snapshots, `en` and `es` siblings, 200 linked candidates), both as created and after `ANALYZE`: every step is a `SEARCH` on an index or the primary key, never a `SCAN`. Step 3 and the reference read add a temporary B-tree for `ORDER BY` when they read several series (at most a few hundred rows). A single `OR` over both owner columns also used both indexes on that data; `UNION ALL` is kept because the candidate side needs the join that applies the language filter to `linked_product_id`. No other index is needed in P3.

### 9. Raw payload retention
Decided here, built in P4 (contract, out of scope; registered as debt by INC-03-02):
- **Where:** files under `<data dir>/raw/<source>/<UTC date>/`, one gzip file per response, named by run ID and sequence. Never in the database and never in backups, so the 20 copies stay small.
- **What:** the response body, the HTTP status and the URL without its query string (TD-014). Never request headers, cookies or keys.
- **How long:** 7 days, or until the whole `raw/` folder passes 1 GB, oldest day first, whichever comes first. A maintenance job prunes; it deletes only folders whose names match the date pattern.
- **Terms:** a source whose terms forbid keeping responses has retention 0, stated in its `docs/sources/` file.
- **Fixtures:** a person, or an agent inside an increment, promotes a sanitized sample to `tests/fixtures/`; never automatic.
- Until P4, no raw payload is kept; TCGdex payloads are validated and dropped, and live-run captures for tests are made by hand (INC-03-05).

### 10. Size projection
Measured on 2026-12-18 with Python's `sqlite3` (SQLite 3.49.1, page size 4096): this schema, its indexes, rows written day by day in card order, realistic amounts, both timestamps in full, a reference on every checked row, 0.2 % flagged, `en` and `es` siblings and 200 linked candidates.

| Layout | Rows a year | Bytes per row | One year |
|---|---|---|---|
| **This ADR**: one series per price, `WITHOUT ROWID` | 3,068,000 (8,400 a day) | **94.0** | **288 MB** |
| Same tables, today's fan-out | 6,097,500 (16,700 a day) | 94.0 | 573 MB |
| One flat rowid table (all columns on each row) plus its unique key index, fan-out | 6,095,500 | 265.2 | 1,616 MB |

- An online backup of each file had exactly the file's size.
- With the catalog (17.6 MB today), the live database is about **0.31 GB after one year**, growing about 0.8 MB a day.
- **With the 20 copies of AC-08:** at most 21 × 0.31 = **6.4 GB** after one year. More precisely, the 6 monthly copies are older and smaller, so about 6.0 GB. Each further year adds about 6 GB.
- Today's fan-out would need 12.4 GB the first year; the flat layout 34 GB.
- **Cost of the reference on every checked row:** 2.2 bytes per row, 2.4 % (A/B on the same data, 120 days: 92.8 against 90.6 bytes per row).
- The two timestamps are most of each row: the same table without `fetched_at` measured 62.7 bytes per row against 94.3 (60 days, 506,000 rows). That is the first lever if the size ever matters (revisit conditions).

### 11. Retail listings (P4)
Retail listings are stored on change, with `last_seen_at`, in P4's own listing tables, per context §6.4. They reuse `price_type`, `Money` and the anomaly reasons where they fit; they do not reuse `market_snapshot`, whose key is per day. P4 will need its own ADR.

### Amendments to other decisions
- **ADR-0007 is amended, not edited.** Its Language rule ("the price is observed for every language's canonical product") now means: stored once per printing against an anchor product and returned for every language's product when read (sections 4 and 5). The fan-out moves from write to read; `TcgdexMarketAdapter` stops creating one observation per product (INC-03-05). Its revisit condition "P3 starts storing observations: decide whether option C replaces the fan-out" is settled: option C is not adopted. Its candidate and rejection rules are unchanged.
- **Context §6.4** says "at most one snapshot per product, source and price type per day, unless the value changes". Under the once-a-day fetch limit an intraday change cannot be observed, so the stored row wins (section 3). Context is edited only by the Owner: the Orchestrator proposes a Lane A diff of §6.4 to the Owner so that it points to this ADR. Until then this ADR is the decision §6.4 defers to.
- **The market data contract** closes its four "Open points for P3" in INC-03-05, pointing here, and gains the future-`observed_at` rule (section 2) as a V1 revision. `MarketObservation` keeps its fields; `product_id` now names the anchor, and `window_days` refuses 0.
- ADR-0002, ADR-0003, ADR-0004 and ADR-0006 are unchanged.

## Alternatives
- **Language: fan-out per product (today).** Every history read is a direct product lookup and nothing new is needed. Rejected: twice the rows (12.4 GB against 6.4 GB with backups after one year). Every future aggregate must remove the duplicates by hand. Histories diverge when a language is imported later: the new product starts empty, so the anomaly check can flag a value on `en` and not on `es`. A candidate links to one product (ADR-0003), so the other language would never see the candidate's history.
- **Language: ADR-0007 option C, a language-agnostic market reference entity.** Clean in principle, but it adds an identity above products and changes ADR-0003, which stops this increment (contract). The one-series rule gives the same storage and the same "never counted twice" guarantee without touching identity. Rejected.
- **Language: one series resolved through a link table filled by the writer** (series ↔ products). Explicit, but the series then has no single owner the database can check, which AC-04's owner constraints need. Closer to an entity grouping products, which is option C. Rejected for the sibling rule, which reads the catalog's existing natural key.
- **Day from `fetched_at`.** Simple, but the morning-after fetch stores 2026-12-20's prices as 2026-12-21. The 20th stays a gap, and a 13:15 run the same day then hits the morning rows' key, so the fresh prices of the 21st are dropped. Rejected.
- **Moving a candidate's history to the product when it links** (rewrite owners). One series afterwards and simpler reads, but it rewrites stored history. It cannot be undone when a person later corrects a wrong link (ADR-0004 calls a wrong link worse than none). It collides when the product already has rows for the same key. It reaches only the one linked product, not its other language. Rejected for read-time resolution through `linked_product_id`.
- **Anomaly reference on the stored series only.** A simpler query for INC-03-06, but a product's first 3 values after a candidate links would go unchecked although their history exists. Rejected for the logical series (OD-11 point 6).
- **Writing only on change with a "last seen" date.** Fewer rows when prices stand still, but every unchanged day becomes an `UPDATE`. A gap inside a run of equal prices needs an extra rule (extend only if last seen is yesterday). The anomaly reference and P9 averages must expand intervals back into days. The saving is unknown: `avg1`, `avg7`, `avg30` and `trend` move on most days. Rejected; see revisit conditions.
- **Last value of the day wins** (update the row on a same-day change). Fresher, but it rewrites history and breaks append-only. Rejected while the fetch limit makes it unobservable.
- **Database triggers that refuse `UPDATE` and `DELETE` on the history tables.** They would make append-only a database guarantee. Rejected for P3: no code path updates or deletes these rows, the AC-08 backup check catches any shrink, and triggers live outside the SQLAlchemy models, so `test_migrated_schema_sql_matches_models` would need a special case. See revisit conditions.
- **One flat table with a rowid and a unique key index.** One table, no join, every row self-describing. Measured at 2.82 times the bytes per row (265.2 against 94.0). The key index repeats the long text columns, and rows are not clustered by series. Rejected.
- **Nullable `window_days`.** Truer to the source, but `NULL`s are distinct in a SQLite unique index, so duplicate snapshots of `low` and `trend` would pass. A unique expression index on `coalesce(window_days, 0)` would work, but every query would have to repeat the expression to use it. Rejected for the 0 sentinel.
- **Reference stored only on flagged and lasting-move rows.** Saves 2.2 bytes per row, but "checked and normal" and "not checked" look the same, and adding it later relaxes a `CHECK` on the largest table, which is a rebuild. Rejected (OD-11 point 5).
- **Anomaly flag and reason as `CHECK` enums.** One pattern with the catalog, but a new reason would rebuild the largest table. Rejected for the lookup table.
- **Anomaly rule on mean and standard deviation (z-score).** Common, but one outlier moves both mean and deviation, it needs more history, and it is not integer arithmetic. Rejected for the median.
- **A percentage band (for example ±50 %).** Flags normal moves of `low` and `avg1` on illiquid cards every day. Rejected for the factor plus floor.
- **Raw payloads in the database.** One store, but they would be copied 20 times by the backups and need deletes on the main file. Rejected for files.

## Consequences
- **Easier:** reruns and replays add no rows. Backups compare row counts of two append-only tables. A language imported later sees the full history at once. A link (or a corrected link) changes what a product shows without touching stored data. Each price is checked once, with one verdict, against its whole logical history.
- **Harder:** every read, the writer's comparison and the anomaly reference go through the logical series (sections 5 and 8). The query interface (INC-03-07) and one repository function are the only ways in, so nothing repeats the rule. The sibling invariant relies on the single writer and on `qa` tests, not on a constraint. The anchor of a series may be the `es` product.
- **Accepted risks:** a source error that lasts 3 days is accepted as a lasting move and then costs 2 flagged days of correct prices (logged at WARNING). A day with the PC off all day stays a gap (OD-15). The first 3 values of a brand-new logical series are not checked. Flags are never revised after the fact. A PC clock more than 10 minutes behind fails every card.
- **Follow-up:**
  - INC-03-04: migration `0007`, models, `AnomalyReason` enum, `window_days` refusing 0, repository interface and SQL implementation (anchor rule, logical series), close TD-008.
  - INC-03-05: the writer, the future-`observed_at` check, run counts `stored`, `unchanged`, `conflicting`, `sibling_mismatches`; `fetched_at − observed_at` from the live run; close the four open points of the market contract.
  - INC-03-06: the rule of section 7 with the six examples as `qa` tests, on the logical series.
  - INC-03-07: the query of section 8, with `test_relink_with_overlapping_days_returns_one_value_per_day`.
  - INC-03-08: `market_series` and `market_snapshot` are the history tables of the backup row-count check.
  - TECHNICAL_DEBT: raw-payload retention (section 9), built in P4 (INC-03-02).
  - Orchestrator: the Lane A diff of context §6.4.

## Revisit conditions
- **Volume:** stored rows above 12,000 a day on a 7-day average (estimate 8,400), or the live database above 1 GB: re-project, then consider dropping `fetched_at` (62.7 against 94.3 bytes per row measured) or storing on change.
- **Disk:** less than 5 GB free on the data drive, the database plus its backups above 10 GB, or one backup taking more than 5 minutes.
- **Day rule:** any `updated` within 30 minutes of 00:00 UTC in a run; or, in INC-03-05's live run or later, `observed_at` within 60 seconds of `fetched_at` for more than half of a run's cards (then `updated` is the response time, not a daily refresh, and the day rule fails).
- **Same-day conflicts:** `conflicting` above 0 on 3 days within 30.
- **Thresholds:** flagged rows above 0.5 % of a day's stored rows on 3 days within 30; more than 20 lasting moves in 30 days; a lasting move followed by 2 flagged days in the opposite direction (example 6) more than twice in 30 days; or one confirmed false flag or missed absurd value reported by the Owner.
- **Language:** a second language-agnostic source, a language-agnostic price for sealed products, a logical series with two rows on one day outside a corrected link, or one `observation.sibling_mismatch` confirmed as a catalog or mapping error.
- **History query:** more than 1 s for one product over one year on the production host.
- **Append-only:** any code path or person found updating or deleting a history row: add the refusing triggers.
- **Raw payloads:** the 1 GB cap reached in under 7 days.
- **Referencing rows:** P4 events or P8 signals need one integer ID per snapshot (today the key is `(series_id, day)`).

## Owner decision (OD-11)
**Decided by the Owner on 2026-12-18** ([PR #63](https://github.com/KastaTM/card-market-tracker/pull/63#issuecomment-7835993745)): every recommended option, 1(a), 2(a), 3(a), 5(a) and 6(a), and point 4 confirmed. The options below are kept as the record.

Accepting this ADR decides the points below. Each has a recommendation, and the Decision is written for the recommended options, so accepting them needs no further edit. The alternatives are viable.

1. **Language-agnostic prices.**
   - **(a) Recommended:** one stored series, returned for every language's product when read (section 4); amends ADR-0007.
   - (b) Keep today's fan-out per product: simpler reads, twice the rows, divergent histories (Alternatives).
   - Option C is not offered: it changes ADR-0003 and would stop this increment.
2. **Anomaly thresholds** (section 7).
   - **(a) Recommended:** reference = median of the last 7 eligible values in 30 days, at least 3; flag at ×4 or ÷4 and at least 1.00 EUR apart; a lasting move is accepted on its 3rd consecutive day within ×1.5.
   - (b) More sensitive: ×3 and 0.50 EUR.
   - (c) Slower to accept a move: 5th day instead of 3rd (a real move stays hidden from default reads for 4 days, a lasting source error is accepted later, and the correct prices after it stay flagged for 4 days).
3. **Raw payload retention** (section 9).
   - **(a) Recommended:** gzip files outside the database, 7 days or 1 GB, not backed up.
   - (b) 30 days, same cap.
   - (c) Only the payloads of failed units.
4. **Disk on the PC** (fact needed, not a design choice): the data drive of the PC instance should have at least 15 GB free. The first year takes about 6.4 GB with backups, which leaves more than the 5 GB of the revisit line; the 10 GB line is reached during the second year. Please confirm, or name the drive and its free space.
5. **Reference on every checked row** (section 1, `ck_market_snapshot_verdict`).
   - **(a) Recommended, yes:** `check_reference_minor` required when flagged or lasting move, stored on every checked row; `NULL` means "not checked". Measured cost 2.2 bytes per row (2.4 %).
   - (b) No: reference only on flagged and lasting-move rows, with the stricter `CHECK` `(anomaly_reason IS NOT NULL OR lasting_move = 1) = (check_reference_minor IS NOT NULL)`. Adding it later then needs a rebuild of `market_snapshot`, which this ADR accepts in advance.
6. **What the anomaly check reads** (sections 5 and 7).
   - **(a) Recommended:** the logical series, so a product's first values after a candidate links are checked against the candidate's history.
   - (b) The stored series only: a simpler query, and the first 3 values after a link go unchecked.
