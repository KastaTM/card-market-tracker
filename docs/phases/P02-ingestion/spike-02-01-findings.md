# SPIKE-02-01 — Market-price source assessment + cadence: findings

Checks made on 2026-12-12 unless a source file says otherwise (some carried over from SPIKE-01-01, 2026-12-08: Cardmarket and TCGdex robots.txt, TCGdex `/status` counts). Brief: `docs/phases/P02-ingestion/increments.md` (#SPIKE-02-01), AC-03. Inputs for OD-07 (Q1) and OD-10 (Q5). Options only; the Owner decides.

Method: docs, terms and robots.txt pages read (part by two research subagents, cited in each source file); about 20 direct requests in total: TCGdex card/set/GraphQL samples, pokemontcg.io one card, Cardmarket files by `HEAD` and byte-range reads of at most 150 KB (no full download). **Open point for the Orchestrator:** `cardmarket-catalog.md` records that CMT must not download Cardmarket files automatically until the Owner verifies the terms, and the T&Cs and Data pages answer 403. The S3 files themselves answered 200 with no login, cookie or key; still, reaching them directly may count as going around the blocked pages (§10). No further requests were made after this was raised; the Orchestrator should rule on it. No logins, sign-ups or keys. Pages that answered 403 were recorded and not worked around. Anything not checked directly is **not verified**.

## Result in one line
**No candidate is `ALLOWED`.** Two could be used only after an Owner decision: TCGdex pricing (EUR singles, keyless) and the Cardmarket price guide files (EUR singles + sealed, terms unreadable). Per the contract, INC-02-05 and INC-02-06 are `BLOCKED` until the Owner either upgrades one of them after reading its terms, or amends the contract.

## Candidates

| Source | File | Access | EUR | Singles | Sealed | Storing history | Key / account | Verdict |
|---|---|---|---|---|---|---|---|---|
| TCGdex pricing | [`tcgdex-market.md`](../../sources/tcgdex-market.md) | API, 1 request per card | Yes (Cardmarket) | Yes | No | Not stated | None | RESTRICTED |
| Cardmarket price guide | [`cardmarket-price-guide.md`](../../sources/cardmarket-price-guide.md) | 3 public JSON files | Yes (inferred) | Yes | **Yes** | Not verified (T&Cs 403) | None for the files | RESTRICTED |
| Pokémon TCG API prices | [`pokemontcg-io-market.md`](../../sources/pokemontcg-io-market.md) | API | Yes | EN only | No | Not stated | None | REJECTED (stale since 2025-11-18; shuts 2027-03-01) |
| PokemonPriceTracker | [`pokemonpricetracker.md`](../../sources/pokemonpricetracker.md) | API | EN singles only | Yes | USD only | Yes, personal | **Key** | RESTRICTED |
| CardTrader | [`cardtrader.md`](../../sources/cardtrader.md) | API | Yes (marketplace) | Not verified | Not verified | Not verified (403) | **Token** | RESTRICTED |
| JustTCG | [`justtcg.md`](../../sources/justtcg.md) | API | No (USD) | Yes | Not verified | Not on free tier | **Key** | REJECTED |
| Scrydex | [`scrydex.md`](../../sources/scrydex.md) | API (paid) | No (USD) | Yes | Not stated | Not stated | **Account** | REJECTED |
| PriceCharting | [`pricecharting.md`](../../sources/pricecharting.md) | API (paid) | Not verified | Not verified | Not verified | Not verified (403) | **Token** | REJECTED |

Screened out: TCGCSV (USD only, see [`tcgcsv.md`](../../sources/tcgcsv.md)); Scrydex ([`scrydex.md`](../../sources/scrydex.md)) and PriceCharting ([`pricecharting.md`](../../sources/pricecharting.md)) have files, both REJECTED; scraper resellers (Apify actors, pokemon-api.com) — scraping-based, against §10.

## Coverage matrix (EUR only)

| Price type (§5.5) | Singles | Sealed |
|---|---|---|
| `MARKETPLACE_LOWEST` | TCGdex `low`; Cardmarket file `low`; PokemonPriceTracker `low`; CardTrader listings (not verified) | Cardmarket file `low` |
| `MARKETPLACE_TREND` | TCGdex `trend`; Cardmarket file `trend`; PokemonPriceTracker `trend` | Cardmarket file `trend` |
| `MARKETPLACE_AVG_SOLD` | TCGdex / Cardmarket file `avg`, `avg1`, `avg7`, `avg30`; PokemonPriceTracker 1/7/30-day | Cardmarket file `avg*` |
| `RETAIL_LISTING`, `MSRP` | none (retail is P4; MSRP from the curated catalog) | none |

All EUR figures trace back to Cardmarket. Mapping of `avg*` to `MARKETPLACE_AVG_SOLD` is proposed; Cardmarket's own field definitions were not readable (help article 404). VAT is stated by no source. Holo / reverse-holo prices come as `-holo` keys, a printing variant, not a separate product.

## Options for OD-07 (first market source)

1. **TCGdex pricing.** Pro: keyless, client and mapping already exist (P01), EUR, daily, carries Cardmarket `idProduct` for later joins. Con: singles only; per-card requests (watchlist only); no licence or storage terms for prices; the data is Cardmarket's. Needs: an Owner risk acceptance that explicitly covers storing the price history (the contract's threat-model row requires an `ALLOWED` verdict covering it), recorded in the source file — similar to OD-03.
2. **Cardmarket price guide files.** Pro: primary source, singles and sealed, all products in 3 requests/day. Con: T&Cs unreadable by CMT (403), so automated fetching and storing history are unknown; 16 MB file exceeds the current 2 MB response limit (Lane A change in INC-02-06); ES/EN sealed not distinguishable in the sample. Needs: the Owner reads the T&Cs or asks Cardmarket, records the answer in the source file, and explicitly lifts the "never download automatically" constraint in `cardmarket-catalog.md`; until then no automated fetch is allowed, so the cadence below is conditional.
3. **1 now, 2 later.** Start with TCGdex singles; add the Cardmarket files when (and if) the Owner clears the terms; `idProduct` links both. Sealed EUR stays uncovered until then.
4. **PokemonPriceTracker.** Needs an Owner account and key; adds nothing over option 1 in EUR. Not recommended for P2.
5. **None.** Keep INC-02-05 and INC-02-06 `BLOCKED`; amend the contract.

## Cadence proposal for OD-10 (sized for the Pi)

Assumptions: sequential requests, ≤ 1 request/s for TCGdex (current `tcgdex_policy`), measured TCGdex response 0.16–0.19 s and 3–23 KB. Card counts from TCGdex `/status` (2026-12-08): EN 24,147, ES 19,289; sets EN 221, ES 160.

| Source | Proposed schedule | Requests per day | Run time on the Pi |
|---|---|---|---|
| TCGdex catalog resync (delta) | Daily, 04:00 UTC ± 15 min jitter: fetch set lists (EN, ES); fetch cards only for new sets or sets whose `cardCount` changed | 2 on a quiet day; ≈ 400 on a release day (one ~200-card set × 2 languages) | < 5 s; ≈ 7 min on a release day |
| TCGdex catalog resync (full) | Option a: never automatic (manual `cmt catalog import`). Option b: rolling, 1/30 of all sets per night | a: 0; b: ≈ 1,460 | b: ≈ 25 min/night (a full pass is ≈ 43,800 requests ≈ 12 h at 1 req/s) |
| TCGdex pricing (if OD-07 = 1) | Daily after 13:00 UTC (TCGdex prices refreshed ~12:30 UTC), watchlist of sets | ≈ 200 per watched set (e.g. 5 sets ≈ 1,000) | ≈ 3–4 min per set (≈ 17 min for 5); full EN would be 6.7 h — not proposed |
| Cardmarket price guide (only if OD-07 = 2 **and** the Owner lifts the no-automatic-download constraint) | Daily, 03:30 UTC ± 15 min, conditional GET (`If-Modified-Since`) | 3 (≈ 31 MB) | Download seconds on home broadband; JSON parse of 16 MB **not measured** on the Pi — measure in INC-02-06 |
| Market schedule default | Ships `DISABLED` (AC-11) | 0 | — |

Storage note for P3 (§6.4): a full Cardmarket price guide is ≈ 65,000 products per day; storing all of it daily is ≈ 24 million product-rows a year, or ≈ 240 million rows if each of the ~10 price fields is a separate row. Track a watchlist, or store only changes.

## Known gaps
1. No source states that storing a price history is allowed for EUR prices other than PokemonPriceTracker (key required, EN singles only).
2. Cardmarket T&Cs and price-guide field definitions not read (403 / 404).
3. VAT basis of every EUR price unknown; the data contract must carry `vat: unknown`.
4. ES vs EN sealed identity on Cardmarket not verified (§5.2).
5. CardTrader's Pokémon coverage and price fields not verified (docs 403).
