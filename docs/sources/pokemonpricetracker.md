# PokemonPriceTracker API (`pokemonpricetracker`)

Fields per [context §10](../context.md#10-source-policy); Verdict from [§14.1](../context.md#141-project-skills) (`cmt-source-assessment`), Health status from [§6.6](../context.md#66-observability-from-phase-0). Market fields added by SPIKE-02-01 (price types per [§5.5](../context.md#55-price-types)).

| Field | Value |
|---|---|
| Type | market |
| Access method | official API (bearer API key; <https://www.pokemonpricetracker.com/api-reference>) |
| Terms of service notes | <https://www.pokemonpricetracker.com/terms> and <https://www.pokemonpricetracker.com/licensing> (read 2026-12-12 by research subagent): personal non-commercial use allowed; local storage for one's own app allowed; redistribution forbidden on every plan; no specific clause on the Cardmarket-derived data. Whether the free tier's no-revenue rule fits CMT: **not verified**. |
| robots.txt status | `www.pokemonpricetracker.com/robots.txt`: `User-Agent: *` `Allow: /`, `Disallow: /api/` (checked 2026-12-12). The API path is disallowed for crawlers; keyed API use under the terms is a different use, but the Owner should confirm this reading. |
| Rate limit | Free: 100 credits/day, 60 requests/minute, 3 days of history; paid from USD 9.99/month (6 months of history). Credits per request **not verified**. |
| Polling interval | Proposed (OD-10, if chosen): once a day, within 100 credits. |
| Owner module | `observations` (none built) |
| Verdict | RESTRICTED (checked 2026-12-12) |
| Health status | DISABLED |

## Market fields
| Field | Value |
|---|---|
| Price types (§5.5) | Cardmarket (beta): market, low → `MARKETPLACE_LOWEST`, trend → `MARKETPLACE_TREND`, 1/7/30-day averages → `MARKETPLACE_AVG_SOLD` (<https://www.pokemonpricetracker.com/data-coverage>) |
| Currency | EUR for Cardmarket singles; **USD** (TCGplayer) for sealed |
| VAT | Not stated |
| Update frequency | Daily (data-coverage page) |
| Storing history allowed | Yes, locally, for personal use (terms as read by the subagent) |
| Coverage | EUR: English singles only, history from 2026-03-16. Sealed: TCGplayer USD only. No JP in EUR. |

## Notes
- **Why RESTRICTED:** needs an account and API key, an **Owner requirement** (CMT never signs up). EUR covers EN singles only, which TCGdex already gives keyless; it adds no EUR sealed. Its EUR data is itself derived from Cardmarket.
