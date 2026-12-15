# STATUS — updated 2026-12-15 by Orchestrator
Current phase: P03 — Observations & history (contract: docs/phases/P03-observations/contract.md, PROPOSED). Previous: P02 PHASE CLOSED 2026-12-15, tag `phase-02` on `4ec6bc7`.
Next action: Owner approves the P03 contract by approving its PR. Then the Executor starts INC-03-01, INC-03-02 and INC-03-03, one at a time.

| Increment | Lane | Status (planned/in progress/in review/merged) | PR | Notes |
|---|---|---|---|---|
| INC-03-01 — Process fixes and coverage-baseline check | A | planned | | Needs PR #60 merged |
| INC-03-02 — ADR-0008 snapshots, retention and anomaly rule | A | planned | | OD-11 |
| INC-03-03 — ADR-0009 catalog attributes + ADR-0010 runtime amendments | A | planned | | OD-12, OD-13 |
| INC-03-04 — Observation store | A | planned | | After INC-03-02, OD-11 |
| INC-03-05 — Persist market observations | A | planned | | After INC-03-04 |
| INC-03-06 — `ANOMALOUS_INPUT` check | B | planned | | After INC-03-05 |
| INC-03-07 — Historical queries and `cmt history` | B | planned | | After INC-03-06 |
| INC-03-08 — Backups: create, verify, rotate, schedule, restore | A | planned | | After INC-03-03, INC-03-04, OD-13 |
| INC-03-09 — Host blocking and market schedule | A | planned | | After INC-03-03, INC-03-06, OD-13 |
| INC-03-10 — Pi deployment package | A | planned | | After INC-03-08 |
| INC-03-11 — PC service: scripts, log file, runbook | A | planned | | After INC-03-07, INC-03-08, INC-03-09 |
| O-1 — Owner: install on the PC, 3 days of snapshots, restore drill | Owner | planned | | After INC-03-11 |

P02 increments and evidence: docs/phases/P02-ingestion/report.md (incl. both addenda) and decision.md. P01: docs/phases/P01-catalog/. P00: docs/phases/P00-foundation/.

Open rework: none
Blockers / waiting on Owner: approval of the P03 contract; OD-11, OD-12 and OD-13 on their ADR PRs; PI-1 (Pi running CMT with a backup and a restore drill, or an explicit extension) before the P04 contract. Not blocking P03: Cardmarket T&Cs (OD-07 part 2); GitHub 2FA; region for English sealed products; ADR-0002 foreign-keys exception before the first table rebuild; PSC-05 (TD-007). Moved to the opening of P04: PSC-02, PSC-03. Dropped 2026-12-15: PSC-S1, PSC-S2, PSC-S4.
Recent decisions: 2026-12-15 — P03 inputs (Owner): no Pi yet, so CMT runs on the Owner's PC (OD-15) and the Pi part is deferred (PSC-09); watchlist of 6 sets daily at 13:15 UTC (OD-14); local backups only, risk accepted (OD-16); Opus 5.5 for every increment; minimum process work (PSC-11) — docs/phases/P03-observations/contract.md · 2026-12-15 — P02 ACCEPTED, PHASE CLOSED (tag phase-02 on 4ec6bc7; review delegated by the Owner) — docs/phases/P02-ingestion/decision.md · 2026-12-15 — P02 phase review REWORK_REQUIRED (RW-01, delegated), closed by PR #58 — https://github.com/KastaTM/card-market-tracker/pull/57#issuecomment-7730750242 · 2026-12-15 — ADR-0007 Accepted (Owner) — https://github.com/KastaTM/card-market-tracker/pull/56#issuecomment-7717363366 · 2026-12-15 — SPIKE-02-01 (PR #43) Orchestrator review ACCEPTED post-merge (delegated) — https://github.com/KastaTM/card-market-tracker/pull/43#issuecomment-7717052264 · 2026-12-14 — INC-02-06 (PR #55) Orchestrator review ACCEPTED (delegated); Owner: language option A, identity through the TCGdex catalog's mappings (ADR-0007) — https://github.com/KastaTM/card-market-tracker/pull/55#issuecomment-7716737902
