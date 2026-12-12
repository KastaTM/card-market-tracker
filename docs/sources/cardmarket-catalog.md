# Cardmarket product catalog (`cardmarket-catalog`)

Fields per [context §10](../context.md#10-source-policy); Verdict from [§14.1](../context.md#141-project-skills) (`cmt-source-assessment`), Health status from [§6.6](../context.md#66-observability-from-phase-0).

| Field | Value |
|---|---|
| Type | catalog (also market, assessed separately later) |
| Access method | official API (closed) · public download file (product catalog / price guide pages) |
| Terms of service notes | API: <https://help.cardmarket.com/en/cardmarket-api> — "Currently, we are not accepting applications for access to the Cardmarket API"; credentials may not be shared with third-party apps (checked 2026-12-08). API 2.0 docs mark the Product List (File) request as deprecated and restrict Price Guide (File) to widget / third-party / dedicated powerseller apps. Downloads: Cardmarket news post of 2024-10-28 (<https://news.cardmarket.com/en/FoW/adding-non-singles-and-accessories-to-the-price-guide>) says the price guide and product catalog were made available "to all users on the website", including non-singles (boosters etc.), on separate pages (`/en/<Game>/Data/Product-List`, `/en/<Game>/Data/Price-Guide`). General Terms and Conditions and the Product-List page returned **HTTP 403** to the fetch tool on 2026-12-08 — clauses on automated access and reuse **not verified**. |
| robots.txt status | <https://www.cardmarket.com/robots.txt> (2026-12-08): `User-agent: *` `Allow: /`; `Content-Signal: search=yes,ai-train=no,use=reference`; full `Disallow: /` for many named AI/crawler agents (incl. ClaudeBot, GPTBot, CCBot). Pages actually answer automated fetches with 403. |
| Rate limit | Unknown (not verified). Self-imposed if ever used: one manual file download per day at most. |
| Polling interval | n/a until the Owner verifies the terms |
| Owner module | `catalog` (none built) |
| Verdict | RESTRICTED |
| Health status | DISABLED (no adapter yet) |

## Notes
- **Why RESTRICTED:** it is the only shortlisted source focused on the EU market with sealed products, but (a) API access is closed to new applicants, (b) the download pages and the T&Cs block automated fetches (403) — per context §10 we do not work around this — and (c) the licence/reuse terms of the downloadable files are not verified.
- **Owner requirements:** a Cardmarket account would likely be needed to download the files (**not verified** whether login is required); the Owner must read the T&Cs and the download pages himself and decide whether a manual, periodic download into a curated file is permitted. CMT must never log in or download automatically.
- **Licence:** proprietary; no open licence found. Content-Signal `use=reference` and `ai-train=no`.
- **Coverage (from Cardmarket's own posts, not from the files):** singles and non-singles (sealed, accessories). JP singles have had their own product pages since 2024-09-02 (<https://news.cardmarket.com/en/Pokemon/japanese-pokemon-singles-are-up-to-date-on-cardmarket>), so JP is a separate product. For Western singles, language appears to be a listing attribute, not a separate product — **not verified**. Whether ES sealed (e.g. a Spanish ETB) is a separate product from EN sealed is **not verified**; this matters for §5.2 (language is part of identity).
- **Price files:** reassessed for prices in [`cardmarket-price-guide.md`](cardmarket-price-guide.md) (SPIKE-02-01, 2026-12-12): no login needed for the files, JSON format.
- **File format and fields:** older API docs describe a gzipped CSV product list; the current download format is **not verified**.
