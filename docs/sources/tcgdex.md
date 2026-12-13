# TCGdex (`tcgdex`)

Fields per [context §10](../context.md#10-source-policy); Verdict from [§14.1](../context.md#141-project-skills) (`cmt-source-assessment`), Health status from [§6.6](../context.md#66-observability-from-phase-0).

| Field | Value |
|---|---|
| Type | catalog |
| Access method | official API (REST `https://api.tcgdex.net/v2/{lang}/...`, also GraphQL and SDKs) |
| Terms of service notes | No terms-of-use page found (checked 2026-12-08). FAQ <https://tcgdex.dev/faq>: "free to use and requires no API key"; "no published hard rate limits, but please be considerate"; recommends caching locally instead of re-fetching. Repo <https://github.com/tcgdex/cards-database> README: "The Database is licensed under the MIT License"; not affiliated with Nintendo / The Pokémon Company. Checked 2026-12-08. |
| robots.txt status | <https://api.tcgdex.net/robots.txt>: `User-agent: * Disallow: /`, with a comment that it targets crawlers only and that robots may "logically" use the API. API use is therefore consistent with the file; crawling HTML is not. Checked 2026-12-08. |
| Rate limit | None documented. Self-imposed proposal: ≤ 1 request/s, sequential, honest User-Agent, local cache, full catalog resync at most daily. |
| Polling interval | Decided (OD-10, Owner 2026-12-13): delta resync daily at 04:00 UTC ± 15 min (`cmt run`, `[sources.tcgdex.schedule]` in `config/sources.toml`): it reads the `en` and `es` set lists and fetches only sets that are new or whose `cardCount.total` changed (skip rule, TD-015). About 2 requests on a quiet day, about 400 on a release day; scheduled budget 2,000 requests / 45 min. The full import is never automatic: manual `cmt catalog import --source tcgdex` only (option a), with the manual budget. |
| Owner module | `catalog` (adapter in `infrastructure/sources/tcgdex/`) |
| Verdict | ALLOWED (robots.txt reading accepted by the Owner 2026-12-08, OD-03) |
| Health status | Tracked in `source_health` (ADR-0005), shown by `cmt sources status`; scheduled by `cmt run` (ADR-0006) |

## Notes
- **Catalog authority (ADR-0004):** `SET`; `SINGLE` in `en`, `es`. It may create canonical sets and singles; JP (`ja`) is not loaded in P01 (OD-01). Code: `CATALOG_AUTHORITIES` in `src/card_market_tracker/infrastructure/sources/authorities.py`.
- **Licence:** data under MIT (README of `tcgdex/cards-database`, checked 2026-12-08). Card names, artwork and images remain Pokémon / Nintendo IP; MIT covers the compiled database, not that IP. The `pricing` block (Cardmarket EUR, TCGplayer USD) is third-party price data; whether MIT covers it is **not verified** — do not treat it as a market source without a separate assessment. Assessed in [`tcgdex-market.md`](tcgdex-market.md) (SPIKE-02-01, RESTRICTED).
- **Languages (from `https://api.tcgdex.net/status`, checked 2026-12-08):** EN 23,919 / 24,147 cards complete (99.06 %); ES 17,110 / 19,289 (88.70 %); JA 13,361 / 19,272 (69.33 %). Spanish (Latin America) tracked separately (1,804 / 1,864). Per-language set counts from `/v2/{lang}/sets`: EN 221, ES 160, JA 204.
- **Singles fields** (sample `GET /v2/es/cards/sv03.5-001`): `id`, `localId` (card number "001"), `name`, localised `rarity` ("Común"), `set` (id, name, official/total counts), `variants` booleans (`normal`, `reverse`, `holo`, `firstEdition`, `wPromo`), `pricing` (updated 2026-12-07).
- **JP:** Japanese sets use their own IDs (e.g. `SV2a` "ポケモンカード151", 210 cards, release 2023-06-16) — not the same set IDs as the international releases, so JP ↔ EN/ES linking needs a mapping.
- **TCG Pocket:** TCGdex also serves Pokémon TCG Pocket (digital game) sets, `serie.id` `tcgp` (`A1`, `B1`, `P-A`…). They are not physical cards and are excluded from the import (Owner, 2026-12-11).
- **Empty languages:** many old sets exist in `es` with an empty `cards` list (checked `basep` 2026-12-11: 53 cards in `en`, 0 in `es`).
- **Sealed:** no sealed products. REST resources are only cards, sets and series (<https://tcgdex.dev/rest>, checked 2026-12-08). Some "sets" (trainer kits, McDonald's collections) are card sets, not sealed products.
- **Quirks:** set IDs differ from other sources (TCGdex `me06` vs pokemontcg.io `me6` for Delta Reign); `variants` is a set of booleans, not a list of distinct printings (e.g. no separate entry for special reverse patterns — **not verified**). Completion < 100 % means some cards have missing fields; an adapter must treat missing required fields as a validation failure, not a silent default.
- **Failure modes:** volunteer-run project with no SLA; schema changes possible without notice; no published limits means the operator could throttle at any time.
