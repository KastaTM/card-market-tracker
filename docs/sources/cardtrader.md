# CardTrader marketplace API (`cardtrader`)

Fields per [context §10](../context.md#10-source-policy); Verdict from [§14.1](../context.md#141-project-skills) (`cmt-source-assessment`), Health status from [§6.6](../context.md#66-observability-from-phase-0). Market fields added by SPIKE-02-01 (price types per [§5.5](../context.md#55-price-types)).

| Field | Value |
|---|---|
| Type | marketplace |
| Access method | official API (`https://api.cardtrader.com/api/v2`, bearer token from a user profile) |
| Terms of service notes | <https://www.cardtrader.com/en/terms> and the API docs <https://www.cardtrader.com/en/docs/api/full/reference>: **HTTP 403** to automated fetches (2026-12-12); not worked around. Facts below come from search-result snippets only. |
| robots.txt status | `www.` and `api.cardtrader.com/robots.txt`: `User-agent: *`, `Disallow: /uploads/` and `/kaboom` only (checked 2026-12-12). |
| Rate limit | 200 requests per 10 s across endpoints (search snippet; **not verified**) |
| Polling interval | n/a until terms are read |
| Owner module | `observations` (none built) |
| Verdict | RESTRICTED (checked 2026-12-12) |
| Health status | DISABLED |

## Market fields
| Field | Value |
|---|---|
| Price types (§5.5) | Live listings → `MARKETPLACE_LOWEST` at most; no trend or sold averages seen (**not verified**) |
| Currency | EUR marketplace (Italy-based); API price fields **not verified** |
| VAT | Not verified |
| Update frequency | Live listings (**not verified**) |
| Storing history allowed | Not verified |
| Coverage | Endpoints filter by expansion, blueprint, language, foil (snippet); Pokémon singles and sealed **not verified** |

## Notes
- **Why RESTRICTED:** a real EU EUR marketplace and a second opinion to Cardmarket, but it needs an account token (**Owner requirement**) and its terms and docs could not be read.
