# STATUS — updated 2026-12-12 by Orchestrator
Current phase: P01 — Catalog & canonical identity (contract: docs/phases/P01-catalog/contract.md). Phase review 2026-12-12: REWORK_REQUIRED (RW-01) — docs/phases/P01-catalog/decision.md. P00 PHASE CLOSED 2026-12-08, tag `phase-00`.
Next action: Executor runs RW-01 (regression suite, Lane C); then Owner supplies the `gates` artifact of its head (U-1) and the Orchestrator re-reviews.

| Increment | Lane | Status (planned/in progress/in review/merged) | PR | Notes |
|---|---|---|---|---|
| SPIKE-01-01 — Catalog source assessment | C | merged | #16 | OD-01…OD-03 decided 2026-12-08 |
| INC-01-01 — ADR-0003 identity + ADR-0004 matching | A | merged | #18 | ADR-0003, ADR-0004 Accepted (OD-04, OD-05 2026-12-08); CI green on head `435da95` |
| INC-01-02 — Persistence foundation (SQLAlchemy, Alembic) | A | merged | #15 | CI green on head `2fb43b2` |
| INC-01-03 — Catalog domain model and schema | A | merged | #20 | CI green on head `5823e0d` |
| INC-01-04 — External-ID mapping and review queue schema | A | merged | #22 | CI green on head `737c31d`; open questions on ADR-0004 in PR #22 |
| INC-01-05 — Matching engine | A | merged | #25 | Tests by `qa`; CI green on head `2cf3f8d` |
| INC-01-06 — Catalog data contract v1 | A | merged | #27 | Code in `infrastructure/sources/tcgdex/` (Owner); CI green on head `ac86dfc` |
| INC-01-07 — First catalog source and `cmt catalog import` | A | merged | #30 | Live import of `det1` OK (36 singles); CI green on head `96f49af`. Full import 2026-12-11: 186/221 sets; fixes + TCG Pocket exclusion (Owner 2026-12-11) in the follow-up PR |
| INC-01-08 — Sealed catalog | A | merged | #35 | Route: curated file (OD-02); seed list of 12 entries (me01, me02 × ETB, bundle, display × en, es); CI green on head `f1f24a2`. Phase report: docs/phases/P01-catalog/report.md |
| RW-01 — Regression suite (P01 decision) | C | merged | #37 | 3 regression tests (4 cases) in `tests/regression/`; CI green on head `a1c6ead`. Brief in docs/phases/P01-catalog/decision.md |

P00 increments and evidence: docs/phases/P00-foundation/report.md and decision.md.

Open rework: RW-01 — regression suite in `tests/regression/` (decision.md)
Blockers / waiting on Owner: U-1 (`gates` artifact for the Orchestrator); PSC-04 before the P02 contract (F-1); PSC-01, PSC-02, PSC-03, PSC-05; PSC-S1, PSC-S2, PSC-S4; GitHub 2FA; region for English sealed products; ADR-0002 foreign-keys exception before the first table rebuild.
Recent decisions: 2026-12-12 — P01 REWORK_REQUIRED (RW-01) — docs/phases/P01-catalog/decision.md · 2026-12-11 — TD-009 deferred to P2; TCG Pocket excluded — PR #34, PR #33 · 2026-12-08 — OD-04, OD-05: ADR-0003, ADR-0004 Accepted — PR #18 · 2026-12-08 — P01 contract approved, incl. OD-01…OD-03, OD-06 — docs/phases/P01-catalog/contract.md · 2026-12-08 — P00 ACCEPTED, PHASE CLOSED (tag phase-00 on 13c9f53) — docs/phases/P00-foundation/decision.md
