# Curated sealed catalog (`curated-sealed`)

Fields per [context §10](../context.md#10-source-policy); Verdict from [§14.1](../context.md#141-project-skills) (`cmt-source-assessment`), Health status from [§6.6](../context.md#66-observability-from-phase-0).

| Field | Value |
|---|---|
| Type | catalog |
| Access method | local files in the repo (`data/catalog/sealed/*.json`), maintained by hand by the Owner (OD-02) |
| Terms of service notes | Not applicable: no remote access. Each entry cites the page where the Owner confirmed it (`provenance.url`); only names and facts are copied, never images or descriptions. |
| robots.txt status | Not applicable: CMT never fetches the provenance pages. |
| Rate limit | Not applicable. |
| Polling interval | On demand: `cmt catalog import --source curated-sealed` after the Owner edits the files. |
| Owner module | `catalog` (adapter in `infrastructure/sources/curated_sealed/`) |
| Verdict | ALLOWED (Owner decision OD-02, 2026-12-08) |
| Health status | Not tracked: a request-free source, outside the adapter framework under the ADR-0005 exception of [ADR-0010](../adr/0010-runtime-amendments.md) (closes TD-016); the import runs on demand |

## Notes
- **Catalog authority (ADR-0004):** `SEALED` in `en`, `es`. It may create canonical sealed products and name a canonical set directly. Code: `CATALOG_AUTHORITIES` in `src/card_market_tracker/infrastructure/sources/authorities.py`.
- **Data contract:** [catalog-sealed-curated-v1](../data-contracts/catalog-sealed-curated-v1.md).
- **Seed list (2026-12-12):** 12 entries, ETB, Booster Bundle and Booster Display of Mega Evolution (`me01`) and Phantasmal Flames (`me02`) in `en` and `es`, checked on the official expansion pages at `tcg.pokemon.com` (`en-us` and `es-es`). The product pages on `www.pokemon.com` answered with an anti-bot page and were not used.
- **Failure modes:** human error in the file (caught by validation, the import writes nothing); a set not yet imported from TCGdex (the entry becomes a `SET_NOT_FOUND` candidate).
