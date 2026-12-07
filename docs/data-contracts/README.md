# Data contracts

One versioned contract per data boundary (external → ingestion → domain), per [context §6.2](../context.md#62-boundary-rules) and [§13.10](../context.md#1310-engineering-artifacts). Use [`TEMPLATE.md`](TEMPLATE.md); name files `<BOUNDARY>_V<N>.md`. A breaking change is a new version and a Lane A change. Every external integration has contract tests.

| Contract | Version | Boundary | Status |
|---|---|---|---|
