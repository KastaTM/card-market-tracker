# STATUS — updated 2026-12-13 by Orchestrator
Current phase: P02 — Ingestion framework + first market source, contract APPROVED 2026-12-12, amended by PSC-07; PSC-08 approved on merge of PR #44 (contract: docs/phases/P02-ingestion/contract.md). P01 PHASE CLOSED 2026-12-12, tag `phase-01` on `eaa7ad1`.
Next action: Executor runs INC-02-09 (PSC-07); Owner runs O-1 and decides OD-10 (unblocks INC-02-07) and OD-07 (unblocks INC-02-05/06). Orchestrator reviews SPIKE-02-01 (merged without review). PR #50 review follow-ups: ADR-0007 is an Orchestrator recommendation (not decided); TD-015 (defer the skip rule to INC-02-07) waits on Owner confirmation.

| Increment | Lane | Status (planned/in progress/in review/merged) | PR | Notes |
|---|---|---|---|---|
| INC-02-01 — `lane-policy` check, `gates-report`, PSC-04 text | A | merged | #42 | Orchestrator review ACCEPTED; `lane-policy` green on head `b711a84`; O-1 pending |
| INC-02-09 — `lane-policy` hardening (PSC-07) | A | in review | #51 | From the PR #42 review; no `lane-policy` run on its own PR (`pull_request_target` runs from `main`); O-1 still pending, so the Owner merges and then runs O-1 (O-2/O-3 not needed) |
| INC-02-08 — Per-package coverage gate (PSC-01) | A | merged | #45 | Closes TD-002, opens TD-012; baseline 93.96; reviewed by a fresh-context subagent under Owner delegation 2026-12-12 |
| SPIKE-02-01 — Market-price source assessment + cadence | C | merged | #43 | No ALLOWED source; OD-07 options in spike-02-01-findings.md. Merged without the Orchestrator review comment (AC-03 evidence pending) |
| INC-02-02 — ADR-0005 adapter architecture + ADR-0006 scheduling | A | merged | #46 | ADR-0005, ADR-0006 Accepted (OD-08, OD-09, Owner 2026-12-12); INC-02-03 split into 03a/03b (PR #47) |
| INC-02-03a — Adapter framework and source health | A | merged | #48 | Split from INC-02-03 (PR #47); incl. `cmt sources enable\|disable`; migration 0004 `source_health` |
| INC-02-03b — Client hardening, budgets and write locks | A | merged | #49 | Split from INC-02-03 (PR #47); `next_allowed_at` gate and lock-timeout category from TD-013 |
| INC-02-04 — TCGdex on the framework + authority updates | A | merged | #50 | Closes TD-009, TD-010, TD-013; opens TD-015…017; migration 0005 (`updated_at` on `card_set`, `product`) |
| INC-02-05 — Market data contract v1 | A | in review | #54 | OD-07 decided by the Owner 2026-12-14 (option 3: TCGdex pricing now, Cardmarket price guide later if its terms allow it) with an explicit risk acceptance for storing the price history, recorded in `docs/sources/tcgdex-market.md` (verdict ALLOWED under that acceptance); contract `market-tcgdex-market-v1.md` |
| INC-02-06 — Market adapter and `cmt market fetch` | A | in review | #55 | Owner decisions 2026-12-14: language option A (price observed for every language's product, `language_agnostic`); identity reuses the TCGdex catalog's `card:` mapping read only, unmatched printings → candidates under `tcgdex-market` `card:<id>:<printing>` (ADR-0004 clarification for the Orchestrator); recorded in `docs/sources/tcgdex-market.md` and the data contract; contract V1 revised (`cardmarket: null`); opens TD-019 |
| INC-02-07 — Scheduler `cmt run` + container entry point | A | merged | #52 | OD-10 decided by the Owner 2026-12-13 (delta daily 04:00 UTC ± 15 min; full import manual only), recorded in `docs/sources/tcgdex.md`; closes TD-004, TD-005, TD-015; migration 0006 `source_unit_state` (approved scope change) |

P01 increments and evidence: docs/phases/P01-catalog/report.md (incl. RW-01 addendum) and decision.md. P00: docs/phases/P00-foundation/.

Scope change APPROVED with OD-08 (Owner, 2026-12-12, PR #46): `cmt sources enable|disable <id>` is added to INC-02-03; ADR-0005 needs it to leave `DISABLED` (context §10).

Proposed scope change APPROVED (Owner, 2026-12-12): INC-02-04 adds migration 0005 (`updated_at` on `card_set` and `product`) for AC-08, the first language names a TCGdex set, a missing value never clears a stored one, and the P01 CLI subprocess test sets `CMT_SOURCES_FILE` (ADR-0006 resolves the file against the working directory). Consequence recorded with it: `test_migration_0003_leaves_catalog_tables_and_data_untouched` now upgrades to `0003`, not head, because 0005 alters those tables.

Proposed scope change APPROVED (Owner, 2026-12-13): INC-02-07 adds the TCGdex skip rule (TD-015) with migration 0006 (`source_unit_state`: the `cardCount` fingerprint per stored set, written in the set's transaction); the market schedule ships as `[sources.tcgdex-market]` with `enabled = false` and no adapter.

Open rework: none
Blockers / waiting on Owner: merge of PR #44 = approval of PSC-08 (one Executor session chains ready increments; AGENTS.md, context 2.5); TD-015 confirmation; O-1 (add `lane-policy` to required checks); OD-07 (no ALLOWED market source: choose a route or amend the contract); OD-10 (cadence, unblocks INC-02-07); PSC-02, PSC-03, PSC-05; PSC-S1, PSC-S2, PSC-S4; GitHub 2FA; region for English sealed products; ADR-0002 foreign-keys exception before the first table rebuild.
Recent decisions: 2026-12-12 — INC-02-04 (PR #50) Orchestrator review ACCEPTED (delegated), merged — PR #50 comment · 2026-12-12 — INC-02-01 (PR #42) Orchestrator review ACCEPTED; PSC-07 approved (INC-02-09) — PR #42 comment · 2026-12-12 — P02 contract approved, incl. PSC-04 (`lane-policy`), PSC-06, PSC-01 — docs/phases/P02-ingestion/contract.md · 2026-12-12 — P01 ACCEPTED, PHASE CLOSED (tag phase-01 on eaa7ad1) — docs/phases/P01-catalog/decision.md · 2026-12-12 — P01 REWORK_REQUIRED (RW-01), closed by PR #37 — commit 0826632
