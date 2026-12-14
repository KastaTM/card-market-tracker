# Cardmarket price guide files (`cardmarket-price-guide`)

Fields per [context §10](../context.md#10-source-policy); Verdict from [§14.1](../context.md#141-project-skills) (`cmt-source-assessment`), Health status from [§6.6](../context.md#66-observability-from-phase-0). Market fields added by SPIKE-02-01 (price types per [§5.5](../context.md#55-price-types)).

| Field | Value |
|---|---|
| Type | market |
| Access method | public download file (static JSON on `https://downloads.s3.cardmarket.com/productCatalog/`: `priceGuide/price_guide_6.json`, `productList/products_singles_6.json`, `productList/products_nonsingles_6.json`; game 6 = Pokémon). `HEAD` returned 200 with no login, no cookie, no key (2026-12-12). |
| Terms of service notes | General T&Cs <https://www.cardmarket.com/en/Pokemon/Terms>: **HTTP 403** to automated fetches (2026-12-12); not worked around, clauses **not verified**. News post of 2024-10-28 (<https://news.cardmarket.com/en/FoW/adding-non-singles-and-accessories-to-the-price-guide>): price guide and product catalog made available to all users on the website, now including non-singles. Help page <https://help.cardmarket.com/en/Downloads> (read 2026-12-12): nothing on licence, login or frequency. API closed to new applicants (<https://help.cardmarket.com/en/cardmarket-api>, read 2026-12-12). |
| robots.txt status | `www.cardmarket.com/robots.txt`: `User-agent: *` `Allow: /`, `Content-Signal: search=yes,ai-train=no,use=reference`, `Disallow: /` for named AI crawlers (2026-12-08). `downloads.s3.cardmarket.com/robots.txt`: 403 (no file served), 2026-12-12. |
| Rate limit | Unknown. Self-imposed: one conditional GET per file per day (`If-Modified-Since`). |
| Polling interval | n/a until the Owner clears the terms and lifts the no-automatic-download constraint of [`cardmarket-catalog.md`](cardmarket-catalog.md). If cleared, proposed (OD-10): once a day at ~03:30 UTC (price guide `Last-Modified` 01:44 UTC on 2026-12-12). |
| Owner module | `observations` (none built) |
| Verdict | RESTRICTED (checked 2026-12-12) |
| Health status | DISABLED (no adapter) |

## Market fields
| Field | Value |
|---|---|
| Price types (§5.5) | `low` → `MARKETPLACE_LOWEST`; `trend` → `MARKETPLACE_TREND`; `avg`, `avg1`, `avg7`, `avg30` → `MARKETPLACE_AVG_SOLD` (proposed; definitions **not verified**, the help article returned 404); `-holo` variants. |
| Currency | EUR (Cardmarket's market currency; the file carries no currency field — **inferred**, to be checked against TCGdex's `unit: EUR` for the same `idProduct`) |
| VAT | Not stated (private and professional sellers mixed: **not verified**) |
| Update frequency | Daily (`createdAt` 2026-12-12T02:44+01:00; product lists 2026-12-11) |
| Storing history allowed | **Not verified** (T&Cs unreadable) |
| Coverage | Singles **and sealed** (non-singles categories seen in a 150 KB sample: Booster, Display, Elite Trainer Boxes, Box Set, Tins, Theme Decks, Trainer Kits, Coins). |

## Notes
- **Ruling (Orchestrator review of PR #43, 2026-12-15):** no further automated requests to these files, `HEAD` and range reads included, until the Owner clears the Cardmarket terms (OD-07 part 2).
- **Why RESTRICTED:** the only candidate with EUR prices for sealed, the primary source, and cheap to poll (3 requests/day); but the T&Cs could not be read, so the right to fetch automatically and to store a history is unknown. The Owner must read the T&Cs in person (or ask Cardmarket); CMT never logs in.
- **Spike requests (disclosed):** 4 `HEAD` and 3 byte-range reads (≤ 150 KB) on 2026-12-12, no login or key. Whether direct file access is compatible with the 403 on the Data pages is an open point for the Orchestrator (findings).
- **Updates [`cardmarket-catalog.md`](cardmarket-catalog.md):** the files themselves need no login and are JSON (not gzipped CSV).
- Sizes on 2026-12-12: price guide 16.0 MB (≈ 65,000 entries, estimated from size), singles list 14.0 MB, non-singles 1.0 MB. Above the current `HttpPolicy.max_response_bytes` (2 MB).
- Data quirk: `low` can exceed `avg` (e.g. idProduct 271440: low 3600, avg 2103) — low is a current listing, avg a past figure.
- Sealed names in the sample carry no language (e.g. "Base Set Booster Box"): ES vs EN sealed separation **not verified** (§5.2).
- Join key: `idProduct`, also exposed by TCGdex pricing.
