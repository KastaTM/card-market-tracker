# TCGdex card pricing (`tcgdex-market`)

Fields per [context §10](../context.md#10-source-policy); Verdict from [§14.1](../context.md#141-project-skills) (`cmt-source-assessment`), Health status from [§6.6](../context.md#66-observability-from-phase-0). Market fields added by SPIKE-02-01 (price types per [§5.5](../context.md#55-price-types)).

| Field | Value |
|---|---|
| Type | market |
| Access method | official API (the `pricing` block of `GET https://api.tcgdex.net/v2/{lang}/cards/{id}`; not in set listings; not queryable through GraphQL — "Cannot query field pricing", checked 2026-12-12) |
| Terms of service notes | No terms page (see [`tcgdex.md`](tcgdex.md)). <https://tcgdex.dev/markets-prices> (read 2026-12-12) names the sources as Cardmarket (EUR) and TCGplayer (USD); Cardmarket refreshed daily; a provider is omitted when the card is not listed. No licence, attribution or storage terms for the pricing data. The MIT licence of `tcgdex/cards-database` does not mention prices. Checked 2026-12-12. |
| robots.txt status | Same host as the catalog: `Disallow: /` aimed at crawlers, API use accepted by the Owner (OD-03). Checked 2026-12-08. |
| Rate limit | None documented. Self-imposed: ≤ 1 request/s, sequential (current `tcgdex_policy`). One request per card. |
| Polling interval | Manual only in P2: `cmt market fetch --source tcgdex-market [--set <code>]` (one request per card, ≤ 1 request/s, manual budget). The market schedule in `config/sources.toml` ships `enabled = false` (AC-11); its cadence (SPIKE-02-01 proposed once a day after 13:00 UTC, watchlist only) is not decided: an Owner decision before it is enabled. |
| Owner module | `observations` (`MarketObservation`); adapter in `infrastructure/sources/tcgdex/market.py`, `cmt market fetch --source tcgdex-market [--set <code>]` |
| Verdict | ALLOWED under the Owner's risk acceptance (OD-07, 2026-12-14; was RESTRICTED, checked 2026-12-12) |
| Health status | Tracked in `source_health` (ADR-0005), shown by `cmt sources status`; the schedule ships disabled (AC-11) |

## Market fields
| Field | Value |
|---|---|
| Price types (§5.5) | `cardmarket.low` → `MARKETPLACE_LOWEST`; `trend` → `MARKETPLACE_TREND`; `avg`, `avg1`, `avg7`, `avg30` → `MARKETPLACE_AVG_SOLD` with a window (mapping proposed; Cardmarket's own definitions **not verified**). `-holo` keys are the holo / reverse-holo printing. TCGplayer block is USD (out of scope). |
| Currency | `cardmarket.unit` = `EUR` (verified on `sv03.5-001`, `sv03.5-199`) |
| VAT | Not stated |
| Update frequency | Daily per tcgdex.dev; sample `updated` 2026-12-12T12:30Z. Not uniform within a set: at 19:52 UTC on 2026-12-18, 57 of the 122 cards of `me04` still said 10:14 and 65 said 12:30 (cause not known: a cache or replica, or a partial refresh). A card can therefore miss a day; measuring how often, before the schedule is enabled, is proposed for INC-03-09 |
| Storing history allowed | **Not stated** by the source; accepted as a risk by the Owner for personal, non-commercial use (OD-07, below) |
| Coverage | Singles only (EN and ES cards carry Cardmarket `idProduct`, e.g. 733794; JP singles are separate Cardmarket products). ES and EN of a card carry the same `idProduct` and the same prices (`sv03.5-001`, checked 2026-12-14): Cardmarket prices a single across languages. No sealed. |

## Notes
- **Mapping (Owner, 2026-12-14, INC-02-06):** the price comes inside the TCGdex card, so a priced printing reuses the TCGdex catalog's mapping `card:<id>:<language>:<flag>` (source `tcgdex`), read only; `tcgdex-market` creates no mapping. One price counts for every language's canonical product the catalog holds (option A); it is stored once, marked `language_agnostic` ([ADR-0008](../adr/0008-observation-storage.md) §4). `base` = the card's `normal` or `holo` printing, `foil` = `reverse`. Unmatched printings go to the review queue under `tcgdex-market`, external ID `card:<id>:<printing>`; a card with another printing flagged (`firstEdition`, `wPromo`) is `AMBIGUOUS`; a `REJECTED` candidate stays rejected. Rules in the [data contract](../data-contracts/market-tcgdex-market-v1.md#mapping-inc-02-06-owner-decisions-2026-12-14). Rule recorded in [ADR-0007](../adr/0007-market-sources-resolve-through-authority-mappings.md) (market facets of a catalog authority).
- **Watchlist:** `watchlist` in `[sources.tcgdex-market]` of `config/sources.toml` (set codes) is what `cmt market fetch` reads without `--set`; it ships empty until the Owner picks the sets.
- **OD-07 and risk acceptance (Owner, 2026-12-14):** option 3 of SPIKE-02-01: TCGdex pricing now, the Cardmarket price guide later if its terms allow it. The Owner accepts using the EUR prices TCGdex serves (Cardmarket data, with no published licence or storage terms) and storing their history for personal, non-commercial use; only a watchlist of sets is queried, once a day, at ≤ 1 request/s; if TCGdex or Cardmarket forbid it or block access, the source becomes `DISABLED` and is never worked around. The verdict moves from RESTRICTED to ALLOWED under this acceptance. Data contract: [`market-tcgdex-market-v1.md`](../data-contracts/market-tcgdex-market-v1.md).
- **Why RESTRICTED:** keyless, already integrated, EUR, daily; but the prices are Cardmarket's data re-served by a volunteer project with no stated licence or permission to store a history. Same kind of judgement call as OD-03; the Owner can accept the risk explicitly.
- `idProduct` is Cardmarket's product id, so it doubles as an external-ID mapping to [`cardmarket-price-guide`](cardmarket-price-guide.md).
- Null and zero values occur (`avg-holo: null`, `trend-holo: 0` on a card with no holo printing): zero must be read as "no price", never as €0.
- **Load:** a full EN pass is ~24,147 requests (≈ 6.7 h at 1 req/s) per day: too heavy for a volunteer API; only a watchlist is reasonable.
