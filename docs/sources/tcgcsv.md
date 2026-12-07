# TCGCSV, TCGplayer catalog mirror (`tcgcsv`)

Fields per [context §10](../context.md#10-source-policy); Verdict from [§14.1](../context.md#141-project-skills) (`cmt-source-assessment`), Health status from [§6.6](../context.md#66-observability-from-phase-0).

| Field | Value |
|---|---|
| Type | catalog (also market, USD) |
| Access method | public feed (static JSON/CSV: `https://tcgcsv.com/tcgplayer/{categoryId}/groups`, `/{groupId}/products`, `/prices`) |
| Terms of service notes | <https://tcgcsv.com/docs> (checked 2026-12-08): no licence or formal terms; usage guidelines only — data refreshed "exactly once per day", check `last-updated.txt` before syncing, 100 ms sleep between requests, custom User-Agent required, "more than 10,000 requests in a 24 hour period may be banned", back-end use only. Data is described as a direct export of TCGplayer API endpoints; site run by an individual, not by TCGplayer. TCGplayer's own terms on redistribution of its API data **not verified**. |
| robots.txt status | <https://tcgcsv.com/robots.txt>: `User-agent: *` `Allow: /` (checked 2026-12-08). |
| Rate limit | Documented guidance: ≤ 10,000 requests/day, 100 ms between requests, once-per-day sync. |
| Polling interval | Proposed: daily, only if `last-updated.txt` changed. |
| Owner module | `catalog` (none built) |
| Verdict | RESTRICTED |
| Health status | DISABLED (no adapter yet) |

## Notes
- **Why RESTRICTED:** technically open and well documented, and the best sealed coverage found, but it is an unofficial third-party mirror of TCGplayer data with no stated licence. The upstream rights holder (TCGplayer / eBay) has not been shown to permit redistribution — **not verified**. Suitable at most as a reference to seed or cross-check a curated sealed list, pending Owner acceptance of that risk.
- **Licence:** none stated (unknown).
- **Languages / markets:** US market. Category 3 "Pokemon" (English, 222 groups) and category 85 "Pokemon Japan" (checked `/tcgplayer/categories`, 94 categories in total). **No Spanish** products (TCGplayer does not list ES product lines — inferred from the category list; **not verified** product by product).
- **Sealed (verified sample):** group 23237 "SV: Scarlet & Violet 151" — 249 products; the first 82 read contained 16 sealed items (Booster Pack, Booster Bundle, Booster Bundle Display, ETB, Pokémon Center ETB, Ultra-Premium Collection, Poster / Binder Collections, ex Collections, Mini Tin Display, and case SKUs). Sealed is mixed into the same product list as singles; distinguishing them requires the absence of a card `Number` in `extendedData`.
- **Singles:** card number, rarity, text in `extendedData`; printing variants via price `subTypeName` (e.g. Normal, Holofoil, Reverse Holofoil).
- **Category 85 (JP) groups and sealed coverage:** **not verified** (not fetched).
- **Quirks:** US-specific SKUs (cases, displays, retailer exclusives) do not map 1:1 to EU products; prices are USD.
