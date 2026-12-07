# SPIKE-01-01 — Catalog source assessment: findings

Date of all checks: 2026-12-08. Brief: `docs/phases/P01-catalog/increments.md` (#SPIKE-01-01). Inputs for OD-01 (Q4), OD-02 (Q2), OD-03. Options only; the Owner decides.

Method: docs, terms and robots.txt pages read manually; fewer than 15 API calls in total, all within documented limits; no logins, no keys, no bulk downloads. Anything not checked directly is marked **not verified**.

## Shortlist

| Source | File | Access | Licence of data | Key / account | Verdict |
|---|---|---|---|---|---|
| TCGdex | [`docs/sources/tcgdex.md`](../../sources/tcgdex.md) | Official REST/GraphQL API | MIT | None | ALLOWED |
| Pokémon TCG API | [`docs/sources/pokemontcg-io.md`](../../sources/pokemontcg-io.md) | Official REST API | Not stated | Optional; new keys no longer issued | RESTRICTED (shuts down 2027-03-01) |
| pokemon.com / pokemon.es card database | [`docs/sources/pokemon-com-card-database.md`](../../sources/pokemon-com-card-database.md) | HTML only | Proprietary | — | REJECTED (ToS forbid bots and database downloads) |
| Cardmarket product catalog | [`docs/sources/cardmarket-catalog.md`](../../sources/cardmarket-catalog.md) | API closed; download pages | Proprietary, terms not verified (403) | Account likely needed (not verified) | RESTRICTED |
| TCGCSV (TCGplayer mirror) | [`docs/sources/tcgcsv.md`](../../sources/tcgcsv.md) | Public static JSON | None stated | None | RESTRICTED (unofficial mirror) |

Considered and not shortlisted: Scrydex (successor to pokemontcg.io, paid only, from USD 29/month, account required; JP claimed; sealed not stated) — see notes in `pokemontcg-io.md`.

## Coverage matrix

| | EN | ES | JP |
|---|---|---|---|
| **Singles — sets** | TCGdex 221 sets; pokemontcg.io 177 (newest `me6` 2026-11-06); TCGCSV cat 3, 222 groups | TCGdex 160 sets (up to `me06` Dominio Delta) | TCGdex 204 sets (own JP IDs, e.g. `SV2a`); TCGCSV cat 85 (groups not counted, **not verified**) |
| **Singles — cards / numbers** | TCGdex 24,147 cards, 99.06 % complete (`localId`); pokemontcg.io `number`; TCGCSV `extendedData` Number | TCGdex 19,289 cards, 88.70 % complete; sample `sv03.5-001` has `localId` "001" and Spanish rarity | TCGdex 19,272 cards, 69.33 % complete |
| **Singles — variants** | TCGdex `variants` booleans (normal / reverse / holo / firstEdition / wPromo); TCGCSV price `subTypeName`; pokemontcg.io via price keys (**not verified**) | TCGdex `variants` booleans (verified on sample) | TCGdex `variants` (assumed same schema, **not verified** on a JP card) |
| **Sealed — products** | TCGCSV: yes (sample "151" group: 16 sealed in first 82 of 249 products); Cardmarket non-singles (per Cardmarket post, files **not verified**); TCGdex, pokemontcg.io: none | **No verified source.** Cardmarket may list them, but whether ES sealed is a separate product from EN is **not verified** | TCGCSV cat 85 likely (**not verified**); Cardmarket **not verified** |
| **Sealed — product types** | TCGCSV sample: Booster Pack, Booster Bundle, Booster Bundle Display, ETB, Pokémon Center ETB, Ultra-Premium Collection, Poster / Binder Collection, ex Collection, Mini Tin Display, plus case SKUs. No explicit product-type field: must be derived from the name. | — | — |

Evidence: TCGdex `/status`, `/v2/{en,es,ja}/sets`, `/v2/es/cards/sv03.5-001`, `/v2/ja/sets/SV2a`; pokemontcg.io `/v2/sets?orderBy=-releaseDate`; TCGCSV `/tcgplayer/categories`, `/tcgplayer/3/groups`, `/tcgplayer/3/23237/products`; Cardmarket news posts of 2024-09-02 and 2024-10-28. Details and links in each `docs/sources/*.md`.

## Known gaps

0. **TCGdex's ALLOWED verdict is a judgement call.** Its `robots.txt` says `Disallow: /`, with a comment that it targets crawlers and that programs may use the API. The verdict reads that comment as permission. The Owner should confirm this reading when choosing OD-03.

1. **ES sealed has no verified source at all.** This confirms context Q2: a curated sealed catalog is needed at least for ES.
2. **No source has a product-type field for sealed.** Types must be derived from names (TCGCSV) or curated by hand to fit the §5.3 list.
3. **Set IDs differ between sources** (Delta Reign: TCGdex `me06`, pokemontcg.io `me6`, TCGCSV group 24831). JP sets are different products with their own IDs (TCGdex `SV2a` vs international `sv03.5`). Matching needs the external-ID mapping table (§5.2); set codes cannot be shared keys.
4. **ES and JP completeness** in TCGdex (88.70 % and 69.33 %): incomplete cards exist; which fields are missing was **not verified**.
5. **Variant model is coarse.** TCGdex gives booleans per card, not a list of printings (special reverse patterns, stamped promos — **not verified**).
6. **Cardmarket**: T&Cs and download pages could not be read (403); file format, login requirement, ES/EN sealed separation, all **not verified**.
7. **Volunteer-run sources** (TCGdex, TCGCSV) have no SLA or published rate limits.

## Options for the Owner

### OD-01 — Languages (Q4)

| Option | Pros | Cons |
|---|---|---|
| A. ES only | Smallest catalog; focus on the Spanish market | EN is what most ES retailers also sell; EN singles are the most complete data (99 %); likely many Candidate products from EN listings |
| B. ES + EN | Covers what Spanish shops actually stock; both well covered for singles by TCGdex (89 % / 99 %); same set structure, so matching is simpler | Twice the products; ES sealed still curated by hand |
| C. ES + EN + JP | Full picture, JP is a growing EU market | JP is 69 % complete in TCGdex, has its own sets and IDs (separate identity tree), and JP sealed has no verified source; most extra effort for P01 |
| D. ES + EN now, JP later (deferred to a later phase) | Gets B's value now; language is already in the natural key | Adding JP later still needs its own sets and a JP-to-international set mapping (gap 3), not just a language value; JP alerts unavailable until then |

### OD-02 — Sealed route (Q2)

| Option | Pros | Cons |
|---|---|---|
| A. Curated file (YAML/CSV in repo, maintained by the Owner) | Fully legal; exact EU/ES products; product type and language set by hand; deterministic | Manual work per release (a few products per month); risk of gaps |
| B. Source only | Least manual work | No verified legal source covers ES sealed; TCGCSV is US-only and unofficial; Cardmarket terms unverified |
| C. Mix: curated file as the source of truth, optionally seeded from a reference (TCGCSV names for EN/JP, or a manual Cardmarket download if the Owner verifies its terms) | Less typing, still Owner-controlled; legal risk limited to a one-off human reference | Two paths to maintain; seeding from TCGCSV needs the Owner to accept its licence uncertainty |

### OD-03 — First catalog source

| Option | Pros | Cons |
|---|---|---|
| A. TCGdex | Only ALLOWED source; MIT; no key; EN/ES/JP from one API; actively updated (sets up to 2026-11) | No sealed; volunteer-run, no SLA; partial ES/JP completeness |
| B. pokemontcg.io | Mature, documented limits | Shuts down 2027-03-01; EN only; no sealed |
| C. TCGCSV | Singles + sealed for EN/JP in one feed | RESTRICTED (unofficial mirror, no licence); no ES; USD/US SKUs |
| D. Cardmarket | EU market, sealed, closest to price sources | API closed; terms unverified; automated access blocked |

No option is binding; the Owner decides OD-01, OD-02 and OD-03.

## Not verified (summary)

Cardmarket T&Cs, download format, login requirement and ES-vs-EN sealed separation; licence of pokemontcg.io data repo and verbatim robots.txt of pokemontcg.io; `api.pokemontcg.io/robots.txt`; TCGplayer's redistribution terms behind TCGCSV; TCGCSV JP (cat 85) group and sealed coverage; TCGdex JP variant schema and which fields are missing in incomplete ES/JP cards; whether MIT covers TCGdex `pricing`; card numbers on pokemon.es (JS-rendered).
