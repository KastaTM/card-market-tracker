# PriceCharting API (`pricecharting`)

Fields per [context §10](../context.md#10-source-policy); Verdict from [§14.1](../context.md#141-project-skills) (`cmt-source-assessment`), Health status from [§6.6](../context.md#66-observability-from-phase-0). Market fields added by SPIKE-02-01 (price types per [§5.5](../context.md#55-price-types)).

| Field | Value |
|---|---|
| Type | market |
| Access method | official API (40-character token tied to a paid subscription — search snippet only) |
| Terms of service notes | <https://www.pricecharting.com/api-documentation> and the home page: **HTTP 403** to automated fetches (2026-12-12); not worked around. Terms **not verified**. |
| robots.txt status | `www.pricecharting.com/robots.txt`: HTTP 403 (checked 2026-12-12) |
| Rate limit | Not verified |
| Polling interval | n/a |
| Owner module | `observations` (none built) |
| Verdict | REJECTED (checked 2026-12-12) |
| Health status | DISABLED |

## Market fields
| Field | Value |
|---|---|
| Price types (§5.5) | Not verified |
| Currency | USD-oriented (US market); EUR not verified |
| VAT | n/a |
| Update frequency | Not verified |
| Storing history allowed | Not verified |
| Coverage | Not verified |

## Notes
- **Why REJECTED:** pages and robots.txt blocked (403), paid subscription, and no evidence of EUR prices. Not worth an Owner sign-up while EUR candidates exist.
