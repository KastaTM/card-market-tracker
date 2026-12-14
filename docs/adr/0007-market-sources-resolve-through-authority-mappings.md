# 0007 — Market sources resolve products through a catalog authority's mappings

| | |
|---|---|
| Status | Proposed |
| Date | 2026-12-15 |

## Context
[ADR-0004](0004-matching-strategy.md) (Accepted) fixes how a source record reaches a canonical product. Its step 2 resolves the set "through the source's set mapping", and only a catalog authority creates sets or products. ADR-0004 was written for P01, where every source was an authority.

P02 adds the first market source, `tcgdex-market` (OD-07, Owner 2026-12-14; [source](../sources/tcgdex-market.md), [contract](../data-contracts/market-tcgdex-market-v1.md)). Its records come inside the TCGdex card payload: the same provider and the same card ID that the `tcgdex` catalog authority already mapped (`card:<id>:<language>:<flag>`). As a non-authority it has no set mappings of its own, so a literal reading of step 2 sends every record to the queue as `SET_NOT_FOUND`.

Two Owner decisions of 2026-12-14, taken in INC-02-06 ([PR #55](https://github.com/KastaTM/card-market-tracker/pull/55)), fix the answer:
- **Identity:** reuse the `tcgdex` catalog's mappings, read only.
- **Language, option A:** Cardmarket prices a single across languages (the same `idProduct` and prices for `en` and `es`, verified 2026-12-14). So one price is observed for every language's canonical product.

The PR #55 Orchestrator review accepted the code and asked for this rule to be recorded before P02 is accepted and before P3 stores observations. The code is already in force on `main`.

## Decision
A **market facet** is a market source whose records are part of a catalog authority's own payload, with the same provider and the same record key (today: `tcgdex-market` inside TCGdex cards). It follows ADR-0004 with these rules:
- **Resolution.** It resolves products only through that authority's existing mappings, by the full external ID, one per language, read only. This lookup stands in for ADR-0004 steps 2, 3 and 5.
- **No catalog writes.** It creates no mapping, set or product.
- **Candidates.** Whatever it cannot resolve that way goes to the review queue under the market source, with the ADR-0004 step 1, 2 or 6 reason (`INCOMPLETE_KEY`, `AMBIGUOUS`, `SET_NOT_FOUND`, `NO_MATCH`) and the external ID its data contract defines. Examples: a missing printing flag, several base flags, another printing flagged, an unknown set, no mapping. The printing's prices are still observed once, against the candidate and with no product, and marked `language_agnostic` like every observation of a facet that prices across languages.
- **Rejections.** A `REJECTED` candidate stands (step 4): the record is not linked, and no observation is made for it.
- **Language.** When the source prices a product across languages, the price is observed for every language's canonical product the authority holds, marked `language_agnostic` on the observation. A candidate that later links is marked `LINKED` to one product only (ADR-0003).

A market source from any other provider is a plain non-authority and follows ADR-0004 steps 1–6 unchanged.

## Alternatives
- **Own mappings copied from the authority** (`tcgdex-market` rows mirroring the `tcgdex` ones, then ADR-0004 literally). Rejected: it duplicates every mapping without adding information, and it needs an exception that lets a market source write set mappings.
- **Literal ADR-0004 step 2.** Every market record becomes a `SET_NOT_FOUND` candidate. Rejected: nothing would ever link, so AC-10 could not be met.
- **Natural-key matching from the price record.** Rejected: the pricing block has no set or number of its own. Keying through the card payload ends at the same TCGdex IDs, with more ways to fail.
- **Language, option B** (only the requested language's product). Rejected by the Owner: it presents a cross-language price as language-specific.
- **Language, option C** (a language-agnostic market reference entity). Rejected for now by the Owner: it changes ADR-0003 and delays P02.

## Consequences
- **Easier:** a market facet links exactly as far as the catalog does. It cannot create or corrupt catalog entries, and a rerun is idempotent (no mappings to duplicate).
- **Harder:**
  - Market coverage depends on the catalog import. A set the catalog has not imported gives `SET_NOT_FOUND` candidates until it is imported; the next run then links them.
  - The printing resolution relies on the authority's variant flags read in one language.
  - A fanned-out price must never be read as a language-specific value or counted twice. P3 must persist `language_agnostic`, and its signals must respect it.
- **Follow-up:**
  - The P3 storage ADR: snapshot key including `window_days`, observations kept against a candidate that later links, and `Money` storage.
  - TD-019: blocking and back-off are kept per source, not per host. Must be settled before the market schedule is enabled.

## Revisit conditions
- A second market facet of a different authority, or any facet whose record key differs from the authority's.
- Any priced printing linked to the wrong product (one confirmed case in the review queue or an Owner report).
- More than 5 % of a set's priced printings end as `AMBIGUOUS` or `INCOMPLETE_KEY` in one run. The live `sv06.5` run had 2 of 149, about 1.3 %.
- P3 starts storing observations: decide there whether option C, a language-agnostic entity, replaces the fan-out.
