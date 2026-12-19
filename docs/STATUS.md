# STATUS — updated 2026-12-15 by Executor
Current phase: P03 — Observations & history (contract: docs/phases/P03-observations/contract.md, approved 2026-12-15). Previous: P02 PHASE CLOSED 2026-12-15, tag `phase-02` on `4ec6bc7`.
Next action: Executor starts INC-03-01, INC-03-02 and INC-03-03, one at a time. The Owner decides OD-11, OD-12 and OD-13 on the ADR PRs.

| Increment | Lane | Status (planned/in progress/in review/merged) | PR | Notes |
|---|---|---|---|---|
| INC-03-01 — Process fixes and coverage-baseline check | A | merged | [#62](https://github.com/KastaTM/card-market-tracker/pull/62) | Closed TD-012, opened TD-020 |
| INC-03-02 — ADR-0008 snapshots, retention and anomaly rule | A | merged | [#63](https://github.com/KastaTM/card-market-tracker/pull/63) | OD-11 decided 2026-12-18; opened TD-021 |
| INC-03-03 — ADR-0009 catalog attributes + ADR-0010 runtime amendments | A | merged | [#64](https://github.com/KastaTM/card-market-tracker/pull/64) | OD-12, OD-13 decided 2026-12-18; closed TD-016 |
| INC-03-04 — Observation store | A | merged | [#65](https://github.com/KastaTM/card-market-tracker/pull/65) | Closed TD-008 |
| INC-03-05 — Persist market observations | A | merged | [#66](https://github.com/KastaTM/card-market-tracker/pull/66) | Live run of `me04` in the PR |
| INC-03-06 — `ANOMALOUS_INPUT` check | B | merged | [#67](https://github.com/KastaTM/card-market-tracker/pull/67) | With the scope change below |
| INC-03-07 — Historical queries and `cmt history` | B | merged | [#68](https://github.com/KastaTM/card-market-tracker/pull/68) | |
| INC-03-08 — Backups: create, verify, rotate, schedule, restore | A | merged | [#69](https://github.com/KastaTM/card-market-tracker/pull/69) | Opened TD-022 |
| INC-03-09 — Host blocking and market schedule | A | in review | [#70](https://github.com/KastaTM/card-market-tracker/pull/70) | Closed TD-017, TD-019 |
| INC-03-10 — Pi deployment package | A | planned | | After INC-03-08 |
| INC-03-11 — PC service: scripts, log file, runbook | A | planned | | After INC-03-07, INC-03-08, INC-03-09 |
| O-1 — Owner: install on the PC, 3 days of snapshots, restore drill | Owner | planned | | After INC-03-11 |

Scope changes approved by the Owner (2026-12-18, in chat): INC-03-06 also logs a WARNING when a printing that had prices on a product stops resolving; the live run of INC-03-09 also reports how many cards carry prices of a day earlier than the fetch day, before the schedule is enabled.

P02 increments and evidence: docs/phases/P02-ingestion/report.md (incl. both addenda) and decision.md. P01: docs/phases/P01-catalog/. P00: docs/phases/P00-foundation/.

Open rework: none
Blockers / waiting on Owner: OD-11, OD-12 and OD-13 on their ADR PRs; PI-1 (Pi running CMT with a backup and a restore drill, or an explicit extension) before the P04 contract. Not blocking P03: Cardmarket T&Cs (OD-07 part 2); GitHub 2FA; region for English sealed products; ADR-0002 foreign-keys exception before the first table rebuild; PSC-05 (TD-007). Moved to the opening of P04: PSC-02, PSC-03. Dropped 2026-12-15: PSC-S1, PSC-S2, PSC-S4.
Recent decisions: 2026-12-15 — P03 contract approved (Owner), with PSC-09, PSC-10 and PSC-11 — https://github.com/KastaTM/card-market-tracker/pull/61#issuecomment-7735588880 · 2026-12-15 — P03 inputs (Owner): no Pi yet, so CMT runs on the Owner's PC (OD-15) and the Pi part is deferred (PSC-09); watchlist of 6 sets daily at 13:15 UTC (OD-14); local backups only, risk accepted (OD-16); Opus 5.5 for every increment; minimum process work (PSC-11) — docs/phases/P03-observations/contract.md · 2026-12-15 — P02 retro item 1 (Owner): a fresh-context subagent does the Lane A and phase reviews, the Executor posts the verdict and merges after the Owner's OK for each PR, given in chat, in every lane; the Owner commits `decision.md` and `docs/context.md`, hook unchanged — AGENTS.md, context §13 · 2026-12-15 — P02 ACCEPTED, PHASE CLOSED (tag phase-02 on 4ec6bc7; review delegated by the Owner) — docs/phases/P02-ingestion/decision.md · 2026-12-15 — P02 phase review REWORK_REQUIRED (RW-01, delegated), closed by PR #58 — https://github.com/KastaTM/card-market-tracker/pull/57#issuecomment-7730750242
