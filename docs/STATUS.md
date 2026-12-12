# STATUS — updated 2026-12-12 by Orchestrator
Current phase: P02 — Ingestion framework + first market source, contract APPROVED 2026-12-12 (contract: docs/phases/P02-ingestion/contract.md). P01 PHASE CLOSED 2026-12-12, tag `phase-01` on `eaa7ad1`.
Next action: Executor runs INC-02-01 and SPIKE-02-01 (parallel); then INC-02-08 before INC-02-03.

| Increment | Lane | Status (planned/in progress/in review/merged) | PR | Notes |
|---|---|---|---|---|
| INC-02-01 — `lane-policy` check, `gates-report`, PSC-04 text | A | in review | #42 | `lane-policy` red until the Orchestrator review; label `orchestrator:reviewed` created 2026-12-12 (Owner OK); then O-1 |
| INC-02-08 — Per-package coverage gate (PSC-01) | A | merged | #45 | Closes TD-002, opens TD-012; baseline 93.96; reviewed by a fresh-context subagent under Owner delegation 2026-12-12 |
| SPIKE-02-01 — Market-price source assessment + cadence | C | in review | #43 | No ALLOWED source; OD-07 options in spike-02-01-findings.md |
| INC-02-02 — ADR-0005 adapter architecture + ADR-0006 scheduling | A | in review | #46 | ADR-0005, ADR-0006 Accepted (OD-08, OD-09, Owner 2026-12-12); INC-02-03 brief needs amending first (Orchestrator) |
| INC-02-03a — Adapter framework and source health | A | merged | #48 | Split from INC-02-03 (PR #47); incl. `cmt sources enable\|disable`; migration 0004 `source_health` |
| INC-02-03b — Client hardening, budgets and write locks | A | merged | #49 | Split from INC-02-03 (PR #47); `next_allowed_at` gate and lock-timeout category from TD-013 |
| INC-02-04 — TCGdex on the framework + authority updates | A | in review | #50 | Closes TD-009, TD-010, TD-013; opens TD-015…017; migration 0005 (`updated_at` on `card_set`, `product`) |
| INC-02-05 — Market data contract v1 | A | planned | — | After OD-07 |
| INC-02-06 — Market adapter and `cmt market fetch` | A | planned | — | |
| INC-02-07 — Scheduler `cmt run` + container entry point | A | planned | — | Closes TD-005, TD-004 (PSC-06) |

P01 increments and evidence: docs/phases/P01-catalog/report.md (incl. RW-01 addendum) and decision.md. P00: docs/phases/P00-foundation/.

Scope change APPROVED with OD-08 (Owner, 2026-12-12, PR #46): `cmt sources enable|disable <id>` is added to INC-02-03; ADR-0005 needs it to leave `DISABLED` (context §10).

Proposed scope change APPROVED (Owner, 2026-12-12): INC-02-04 adds migration 0005 (`updated_at` on `card_set` and `product`) for AC-08, the first language names a TCGdex set, a missing value never clears a stored one, and the P01 CLI subprocess test sets `CMT_SOURCES_FILE` (ADR-0006 resolves the file against the working directory). Consequence recorded with it: `test_migration_0003_leaves_catalog_tables_and_data_untouched` now upgrades to `0003`, not head, because 0005 alters those tables.

Open rework: none
Blockers / waiting on Owner: O-1 after INC-02-01; OD-07…OD-10 during the phase; PSC-02, PSC-03, PSC-05; PSC-S1, PSC-S2, PSC-S4; GitHub 2FA; region for English sealed products; ADR-0002 foreign-keys exception before the first table rebuild.
Recent decisions: 2026-12-12 — P02 contract approved, incl. PSC-04 (`lane-policy`), PSC-06, PSC-01 — docs/phases/P02-ingestion/contract.md · 2026-12-12 — P01 ACCEPTED, PHASE CLOSED (tag phase-01 on eaa7ad1; Owner waived the same-session review conflict) — docs/phases/P01-catalog/decision.md · 2026-12-12 — P01 REWORK_REQUIRED (RW-01), closed by PR #37 — commit 0826632 · 2026-12-11 — TD-009 deferred to P2; TCG Pocket excluded — PR #34, PR #33 · 2026-12-08 — OD-04, OD-05: ADR-0003, ADR-0004 Accepted — PR #18
