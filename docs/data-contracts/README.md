# Data contracts

One versioned contract per data boundary (external → ingestion → domain), per [context §6.2](../context.md#62-boundary-rules) and [§13.10](../context.md#1310-engineering-artifacts). Use [`TEMPLATE.md`](TEMPLATE.md). A breaking change is a new version and a Lane A change (AGENTS.md, Lanes). Every external integration has contract tests.

| Contract | Version | Boundary | Status |
|---|---|---|---|
| [Catalog: TCGdex sets and singles](catalog-tcgdex-v1.md) | V1 | TCGdex REST API → catalog ingestion → matching input | Active |
| [Catalog: curated sealed products](catalog-sealed-curated-v1.md) | V1 | Owner-curated files `data/catalog/sealed/` → catalog ingestion → matching input | Active |
| [Market: TCGdex card pricing (Cardmarket EUR)](market-tcgdex-market-v1.md) | V1 | TCGdex `pricing.cardmarket` → market ingestion → `MarketPrice` records | Active |
