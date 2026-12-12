# Pokémon TCG API card prices (`pokemontcg-io-market`)

Fields per [context §10](../context.md#10-source-policy); Verdict from [§14.1](../context.md#141-project-skills) (`cmt-source-assessment`), Health status from [§6.6](../context.md#66-observability-from-phase-0). Market fields added by SPIKE-02-01 (price types per [§5.5](../context.md#55-price-types)).

| Field | Value |
|---|---|
| Type | market |
| Access method | official API (the `cardmarket` block of `GET https://api.pokemontcg.io/v2/cards/{id}`) |
| Terms of service notes | No terms page. <https://docs.pokemontcg.io/> (read 2026-12-12): the API is deprecated, new registrations closed, existing keys work through 2027-03-01, keyless use allowed at lower limits. See [`pokemontcg-io.md`](pokemontcg-io.md). |
| robots.txt status | See [`pokemontcg-io.md`](pokemontcg-io.md) (partially verified 2026-12-08). |
| Rate limit | Keyless: 1,000 requests/day, 30/minute (documented). |
| Polling interval | n/a (not recommended) |
| Owner module | `observations` (no adapter planned) |
| Verdict | REJECTED (checked 2026-12-12) |
| Health status | DISABLED |

## Market fields
| Field | Value |
|---|---|
| Price types (§5.5) | `lowPrice` → `MARKETPLACE_LOWEST`; `trendPrice` → `MARKETPLACE_TREND`; `averageSellPrice`, `avg1/7/30` → `MARKETPLACE_AVG_SOLD`; also `germanProLow`, `suggestedPrice`, `lowPriceExPlus`, reverse-holo fields (card object docs, read 2026-12-12) |
| Currency | EUR (Cardmarket block) |
| VAT | Not stated |
| Update frequency | **Stale:** `sv3pt5-199` `cardmarket.updatedAt` = 2025/11/18 (checked 2026-12-12) |
| Storing history allowed | Not stated |
| Coverage | English singles only; no sealed |

## Notes
- **Why REJECTED:** Cardmarket prices have not been refreshed for over a year on the sampled card, the service shuts down on 2027-03-01, and the first request of the check returned HTTP 502.
