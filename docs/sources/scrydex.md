# Scrydex API (`scrydex`)

Fields per [context §10](../context.md#10-source-policy); Verdict from [§14.1](../context.md#141-project-skills) (`cmt-source-assessment`), Health status from [§6.6](../context.md#66-observability-from-phase-0). Market fields added by SPIKE-02-01 (price types per [§5.5](../context.md#55-price-types)).

| Field | Value |
|---|---|
| Type | market |
| Access method | official API (paid credits; account required) |
| Terms of service notes | <https://scrydex.com/terms> (read 2026-12-12 by research subagent; no effective date): redistribution, mirroring and resale need written permission; automated high-volume use restricted; no caching rule found. Plans <https://scrydex.com/pricing>: Starter USD 29/month (5,000 credits), Growth USD 99, Professional USD 399. |
| robots.txt status | `scrydex.com/robots.txt`: `User-agent: *` `Allow: /` (checked 2026-12-12) |
| Rate limit | Credit-based quotas (per plan) |
| Polling interval | n/a |
| Owner module | `observations` (none built) |
| Verdict | REJECTED (checked 2026-12-12) |
| Health status | DISABLED |

## Market fields
| Field | Value |
|---|---|
| Price types (§5.5) | Not verified (USD samples only) |
| Currency | USD; no EUR or Cardmarket prices seen |
| VAT | n/a |
| Update frequency | Not verified |
| Storing history allowed | Not stated |
| Coverage | Singles (EN, JP); sealed not mentioned |

## Notes
- **Why REJECTED:** no EUR prices found, paid only, account required. Successor of pokemontcg.io (see [`pokemontcg-io.md`](pokemontcg-io.md)).
