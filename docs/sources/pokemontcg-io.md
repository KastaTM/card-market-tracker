# Pokémon TCG API (`pokemontcg-io`)

Fields per [context §10](../context.md#10-source-policy); Verdict from [§14.1](../context.md#141-project-skills) (`cmt-source-assessment`), Health status from [§6.6](../context.md#66-observability-from-phase-0).

| Field | Value |
|---|---|
| Type | catalog |
| Access method | official API (REST `https://api.pokemontcg.io/v2/`) |
| Terms of service notes | No terms-of-use page found (checked 2026-12-08). <https://docs.pokemontcg.io/> states the API "is deprecated", new registrations are closed, existing keys work until **2027-03-01**, users should migrate to Scrydex. Data repo <https://github.com/PokemonTCG/pokemon-tcg-data>: legacy project, "scheduled to be taken offline on March 1, 2027". Not affiliated with Nintendo / TPC. Checked 2026-12-08. |
| robots.txt status | <https://pokemontcg.io/robots.txt> returned a Cloudflare content-signals notice (search / ai-input / ai-train); the fetch tool did not report any `Disallow` rule. Verbatim file not captured — **partially verified**. `api.pokemontcg.io/robots.txt` **not checked**. Checked 2026-12-08. |
| Rate limit | Documented (<https://docs.pokemontcg.io/getting-started/rate-limits>, 2026-12-08): without key 1,000 requests/day and 30/minute; with key 20,000/day. |
| Polling interval | n/a (not recommended as a primary source; at most a one-off cross-check before 2027-03-01) |
| Owner module | `catalog` (no adapter planned) |
| Verdict | RESTRICTED |
| Health status | DISABLED (no adapter yet) |

## Notes
- **Why RESTRICTED:** usable keyless today within documented limits, but deprecated with a fixed shutdown date (2027-03-01), roughly three months away. Building an adapter on it is wasted work. Keys can no longer be obtained (no Owner requirement to record, because none can be created).
- **Licence:** no licence stated on the docs site; the GitHub data repo licence was **not verified** (the fetched README did not show one).
- **Languages:** English only (data folder `cards/en`; sets endpoint lists English names). No ES or JP.
- **Coverage check (2026-12-08):** `GET /v2/sets?orderBy=-releaseDate&pageSize=3` → `totalCount` 177; newest `me6` Delta Reign (2026-11-06, 141 cards), `me55` 30th Celebration and `me55c` Classic Collection (2026-09-16). Still being updated.
- **Singles:** set, number, rarity, name; variants only implicitly via TCGplayer price keys (normal / holofoil / reverseHolofoil) — **not verified** this session.
- **Sealed:** none (docs list only cards, sets, types, subtypes, supertypes, rarities).
- **Successor (Scrydex, <https://scrydex.com/>):** paid only (Starter USD 29/month, 5,000 credits); claims JP coverage; sealed coverage not stated; terms (<https://scrydex.com/terms>, no effective date) forbid redistribution/mirroring and reserve the right to impose quotas. Requires an account — would be an **Owner requirement and cost decision**; not shortlisted as a candidate because a free option exists.
