# STATUS — updated 2026-12-15 by Executor (Orchestrator closing tasks delegated by the Owner, 2026-12-15)
Current phase: P02 — Ingestion framework + first market source, contract APPROVED 2026-12-12, amended by PSC-07; PSC-08 approved on merge of PR #44 (contract: docs/phases/P02-ingestion/contract.md). All increments merged; phase report in review (PR #57, docs/phases/P02-ingestion/report.md). P01 PHASE CLOSED 2026-12-12, tag `phase-01` on `eaa7ad1`.
Next action: second Orchestrator phase review (`cmt-phase-review` on docs/phases/P02-ingestion/report.md, PR #57, after RW-01) → decision.md; Owner approves.

| Increment | Lane | Status (planned/in progress/in review/merged) | PR | Notes |
|---|---|---|---|---|
| INC-02-01 — `lane-policy` check, `gates-report`, PSC-04 text | A | merged | #42 | Orchestrator review ACCEPTED; `lane-policy` green on head `b711a84`; O-1 done 2026-12-15 (`lane-policy` required on `main`) |
| INC-02-09 — `lane-policy` hardening (PSC-07) | A | merged | #51 | From the PR #42 review. `lane-policy` runs since the Owner allowed `pull_request_target` by an Actions policy (2026-12-13); AC-14 live evidence red → green on PR #54 (runs 49401985215 → 49402657816) |
| INC-02-08 — Per-package coverage gate (PSC-01) | A | merged | #45 | Closes TD-002, opens TD-012; baseline 93.96; reviewed by a fresh-context subagent under Owner delegation 2026-12-12 |
| SPIKE-02-01 — Market-price source assessment + cadence | C | merged | #43 | No ALLOWED source; OD-07 decided 2026-12-14 (option 3). Orchestrator review ACCEPTED post-merge (2026-12-15, AC-03 evidence); ruling: no automated requests to the Cardmarket files until the Owner clears their terms |
| INC-02-02 — ADR-0005 adapter architecture + ADR-0006 scheduling | A | merged | #46 | ADR-0005, ADR-0006 Accepted (OD-08, OD-09, Owner 2026-12-12); INC-02-03 split into 03a/03b (PR #47) |
| INC-02-03a — Adapter framework and source health | A | merged | #48 | Split from INC-02-03 (PR #47); incl. `cmt sources enable\|disable`; migration 0004 `source_health` |
| INC-02-03b — Client hardening, budgets and write locks | A | merged | #49 | Split from INC-02-03 (PR #47); `next_allowed_at` gate and lock-timeout category from TD-013 |
| INC-02-04 — TCGdex on the framework + authority updates | A | merged | #50 | Closes TD-009, TD-010, TD-013; opens TD-015…017; migration 0005 (`updated_at` on `card_set`, `product`) |
| INC-02-05 — Market data contract v1 | A | merged | #54 | OD-07 (Owner 2026-12-14): option 3 with a risk acceptance for storing the price history; `tcgdex-market` ALLOWED under it; RW-01 (storable bound) closed |
| INC-02-06 — Market adapter and `cmt market fetch` | A | merged | #55 | Owner 2026-12-14: language option A, identity through the TCGdex catalog's mappings (ADR-0007, Accepted 2026-12-15, PR #56); contract V1 revised (`cardmarket: null`); live `sv06.5` run SUCCEEDED; opens TD-019 |
| INC-02-07 — Scheduler `cmt run` + container entry point | A | merged | #52 | OD-10 decided by the Owner 2026-12-13 (delta daily 04:00 UTC ± 15 min; full import manual only), recorded in `docs/sources/tcgdex.md`; closes TD-004, TD-005, TD-015; migration 0006 `source_unit_state` (approved scope change) |

P01 increments and evidence: docs/phases/P01-catalog/report.md (incl. RW-01 addendum) and decision.md. P00: docs/phases/P00-foundation/.

Scope change APPROVED with OD-08 (Owner, 2026-12-12, PR #46): `cmt sources enable|disable <id>` is added to INC-02-03; ADR-0005 needs it to leave `DISABLED` (context §10).

Proposed scope change APPROVED (Owner, 2026-12-12): INC-02-04 adds migration 0005 (`updated_at` on `card_set` and `product`) for AC-08, the first language names a TCGdex set, a missing value never clears a stored one, and the P01 CLI subprocess test sets `CMT_SOURCES_FILE` (ADR-0006 resolves the file against the working directory). Consequence recorded with it: `test_migration_0003_leaves_catalog_tables_and_data_untouched` now upgrades to `0003`, not head, because 0005 alters those tables.

Proposed scope change APPROVED (Owner, 2026-12-13): INC-02-07 adds the TCGdex skip rule (TD-015) with migration 0006 (`source_unit_state`: the `cardCount` fingerprint per stored set, written in the set's transaction); the market schedule ships as `[sources.tcgdex-market]` with `enabled = false` and no adapter.

Open rework: none (P02 RW-01, regression test for `cardmarket: null`: merged in PR #58, waiting for the second phase review)
Blockers / waiting on Owner: approval of the P02 report (PR #57) and the phase decision; before enabling the market schedule: watchlist, market cadence, TD-019; Cardmarket T&Cs (OD-07 part 2); catalog-attribute ADR from the PR #50 review (next free number, 0008); PSC-02, PSC-03, PSC-05; PSC-S1, PSC-S2, PSC-S4; GitHub 2FA; region for English sealed products; ADR-0002 foreign-keys exception before the first table rebuild.
Recent decisions: 2026-12-15 — P02 phase review REWORK_REQUIRED (RW-01, delegated) — https://github.com/KastaTM/card-market-tracker/pull/57#issuecomment-7730750242 · 2026-12-15 — ADR-0007 Accepted (Owner) — https://github.com/KastaTM/card-market-tracker/pull/56#issuecomment-7717363366 · 2026-12-15 — SPIKE-02-01 (PR #43) Orchestrator review ACCEPTED post-merge (delegated) — https://github.com/KastaTM/card-market-tracker/pull/43#issuecomment-7717052264 · 2026-12-14 — INC-02-06 (PR #55) Orchestrator review ACCEPTED (delegated); Owner: language option A, identity through the TCGdex catalog's mappings (ADR-0007) — https://github.com/KastaTM/card-market-tracker/pull/55#issuecomment-7716737902 · 2026-12-14 — INC-02-05 (PR #54) REWORK_REQUIRED (RW-01) → ACCEPTED (delegated); OD-07 option 3 + risk acceptance (Owner) — https://github.com/KastaTM/card-market-tracker/pull/54#issuecomment-7715192040
