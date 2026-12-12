# STATUS — updated 2026-12-12 by Orchestrator
Current phase: P02 — Ingestion framework + first market source, contract APPROVED 2026-12-12, amended by PSC-07 and PSC-08 (contract: docs/phases/P02-ingestion/contract.md). P01 PHASE CLOSED 2026-12-12, tag `phase-01` on `eaa7ad1`.
Next action: Owner runs O-1; then one Executor session chains the ready increments (PSC-08): INC-02-09 first, then INC-02-08 and INC-02-02. Orchestrator reviews SPIKE-02-01 (merged without review) and brings OD-07 options.

| Increment | Lane | Status (planned/in progress/in review/merged) | PR | Notes |
|---|---|---|---|---|
| INC-02-01 — `lane-policy` check, `gates-report`, PSC-04 text | A | merged | #42 | Orchestrator review ACCEPTED; `lane-policy` green on head `b711a84`; O-1 pending |
| INC-02-09 — `lane-policy` hardening (PSC-07) | A | planned | — | From the PR #42 review; merge before any other Lane A PR; one-time O-2/O-3 |
| INC-02-08 — Per-package coverage gate (PSC-01) | A | planned | — | Closes TD-002; merge before INC-02-03 |
| SPIKE-02-01 — Market-price source assessment + cadence | C | merged | #43 | No ALLOWED source; OD-07 options in spike-02-01-findings.md. Merged without the Orchestrator review comment (AC-03 evidence pending) |
| INC-02-02 — ADR-0005 adapter architecture + ADR-0006 scheduling | A | planned | — | OD-08, OD-09 |
| INC-02-03 — Adapter framework and source health | A | planned | — | |
| INC-02-04 — TCGdex on the framework + authority updates | A | planned | — | Closes TD-009, TD-010 |
| INC-02-05 — Market data contract v1 | A | blocked | — | No ALLOWED EUR market source (contract: Owner Decisions). Unblock: OD-07 picks an ALLOWED source, or an Owner-approved contract amendment |
| INC-02-06 — Market adapter and `cmt market fetch` | A | blocked | — | Same blocker as INC-02-05 |
| INC-02-07 — Scheduler `cmt run` + container entry point | A | planned | — | Closes TD-005, TD-004 (PSC-06) |

P01 increments and evidence: docs/phases/P01-catalog/report.md (incl. RW-01 addendum) and decision.md. P00: docs/phases/P00-foundation/.

Open rework: none
Blockers / waiting on Owner: O-1 (add `lane-policy` to required checks); OD-07 (no ALLOWED market source: choose a route or amend the contract); OD-08…OD-10 during the phase; PSC-02, PSC-03, PSC-05; PSC-S1, PSC-S2, PSC-S4; GitHub 2FA; region for English sealed products; ADR-0002 foreign-keys exception before the first table rebuild.
Recent decisions: 2026-12-12 — PSC-08: one Executor session chains ready increments (AGENTS.md, context 2.5) — PR #44 · 2026-12-12 — INC-02-01 (PR #42) Orchestrator review ACCEPTED; PSC-07 approved (INC-02-09) — PR #42 comment · 2026-12-12 — P02 contract approved, incl. PSC-04 (`lane-policy`), PSC-06, PSC-01 — docs/phases/P02-ingestion/contract.md · 2026-12-12 — P01 ACCEPTED, PHASE CLOSED (tag phase-01 on eaa7ad1) — docs/phases/P01-catalog/decision.md · 2026-12-12 — P01 REWORK_REQUIRED (RW-01), closed by PR #37 — commit 0826632
