# JustTCG API (`justtcg`)

Fields per [context §10](../context.md#10-source-policy); Verdict from [§14.1](../context.md#141-project-skills) (`cmt-source-assessment`), Health status from [§6.6](../context.md#66-observability-from-phase-0). Market fields added by SPIKE-02-01 (price types per [§5.5](../context.md#55-price-types)).

| Field | Value |
|---|---|
| Type | market |
| Access method | official API (`X-API-Key` header; free key needs an account) |
| Terms of service notes | <https://justtcg.com/terms> (read 2026-12-12 by research subagent): free tier personal non-commercial with no storage rights; paid tiers allow caching and history for one's own app; no redistribution. |
| robots.txt status | `justtcg.com/robots.txt`: `Allow: /`, `Disallow: /api/` (website path); `api.justtcg.com/robots.txt` 403 (checked 2026-12-12). |
| Rate limit | Free: 1,000 calls/month, 100/day, 10/minute; paid from USD 19/month (homepage summary; pricing page not opened) |
| Polling interval | n/a |
| Owner module | `observations` (none built) |
| Verdict | REJECTED (checked 2026-12-12) |
| Health status | DISABLED |

## Market fields
| Field | Value |
|---|---|
| Price types (§5.5) | TCGplayer-style market / low (**not verified** in detail) |
| Currency | USD only (no EUR found) |
| VAT | n/a (US market) |
| Update frequency | Not verified |
| Storing history allowed | Not on the free tier; paid tiers only |
| Coverage | Sealed **not verified**; no Cardmarket data seen |

## Notes
- **Why REJECTED:** no EUR prices, and the free tier forbids storing history — fails both Q1 conditions.
