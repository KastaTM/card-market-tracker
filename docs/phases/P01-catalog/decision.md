# P01 — Catalog & canonical identity · Decision

Reviewed 2026-12-12 by the Orchestrator (skill `cmt-phase-review`). This session did not write or direct any P01 work. Format: context Appendix C.

```
DECISION: REWORK_REQUIRED
Evidence checked: report.md (PR #36); GitHub REST: PRs #15 #16 #18 #20 #22 #25 #27 #30 #32 #33 #35 #36
                  (state, head SHA, labels, check-runs on head, body, comments); branch protection;
                  main push runs 48907476894 (0817541) and 48912368399 (033a6d4); git history
                  phase-00..033a6d4; AC test names; ADR status; spot-check of risky code.
Rework items: RW-01
Blocker: none
Retro: deferred to the ACCEPTED decision (proposal below)
→ not closed
```

## Evidence checked

**CI on every PR head SHA** (`GET /repos/…/commits/<head>/check-runs`): `gates`, `docker (linux/amd64)`, `docker (linux/arm64)` all `completed/success` for #15 `2fb43b2`, #16 `3ef3870`, #18 `435da95`, #20 `5823e0d`, #22 `737c31d`, #25 `2cf3f8d`, #27 `ac86dfc`, #30 `96f49af`, #32 `0125acf`, #33 `6ac0ca3`, #35 `f1f24a2`, #36 `4c62ca6`. All merged. Labels match the plan (`lane:A` for every increment, `lane:C` for #16, #32, #36).

**`main`:** push runs on `0817541` (48907476894) and `033a6d4` (48912368399): conclusion success; check-runs `gates` and both `docker` jobs success.

**Branch protection** (unchanged from P00): required checks `gates`, `docker (linux/amd64)`, `docker (linux/arm64)`, strict; admins enforced; force push and deletion off; PR required.

**`gates.json`: NOT VERIFIED line by line.** The artifact (id 16587689949) is served from a storage host this session's network policy refuses. The `gates` job is green on every head and on `main`; `scripts/gates.py` exits ≠ 0 on any FAIL (P00 AC-04), so no gate FAILED. The report's figures (853 tests, 93.9 % coverage, 57 packages audited) are not independently confirmed. Re-checked at the RW-01 review (see below).

**Independent review in PR bodies:** `reviewer` on every Lane A PR; `arq` on #15 #18 #20 #22 #25 #27 #30; `sec` on #15 (`.github/`) and #30 (network client), as the contract requires, plus #33; `qa` on #22 and #25 (AC-10 tests). #32 (Lane C) records no review.

**Scope (git):** dependencies added are exactly `sqlalchemy`, `alembic`, `httpx` (OD-06). `docs/context.md` and `AGENTS.md` unchanged in P01. ADR-0003/0004 untouched after `Accepted` (`435da95`). The only `.github/` change is the arm64 `cmt db upgrade` smoke step (AC-15).

## Acceptance criteria

| AC | Result | Evidence |
|---|---|---|
| AC-01 | MET | Source files + findings checked; Orchestrator review posted on [#16](https://github.com/KastaTM/card-market-tracker/pull/16#issuecomment-7641338430) (late, see F-1) |
| AC-02 | MET | ADR-0003 `Accepted`; `test_adr_fields`; Owner approval comment on #18 |
| AC-03 | MET | ADR-0004 `Accepted`; `test_adr_fields`; same comment |
| AC-04 | MET | deps in `pyproject.toml`; `test_sqlite_pragmas_applied`; `gates` green |
| AC-05 | MET | `test_migrations_roundtrip`, `test_models_match_migrations`, `test_cli_db_upgrade`; arm64 smoke green |
| AC-06 | MET | `test_upgrade_backs_up_existing_db`, `test_upgrade_aborts_when_backup_fails` |
| AC-07 | MET | `test_single_natural_key_unique`, `test_sealed_natural_key_includes_language`, `test_msrp_roundtrips_as_decimal`, `test_lifecycle_enum_matches_context` |
| AC-08 | MET | `test_external_id_mapping_unique_per_source`, `test_external_ids_not_domain_identity` |
| AC-09 | MET | `test_candidate_queue_schema`, `test_candidate_not_duplicated` |
| AC-10 | MET | five named matching tests; `qa` authorship in #25; per-package coverage 97 % (report, manual — PSC-01 not approved) |
| AC-11 | MET | contract file, fixtures, `tests/contract/test_catalog_tcgdex_contract.py` |
| AC-12 | MET | four named client tests; `docs/sources/tcgdex.md` ALLOWED; spot-check of `infrastructure/http.py` found no defect |
| AC-13 | MET | five named import tests; live `det1` run in #30 body |
| AC-14 | MET | contract file, `test_sealed_import_is_idempotent`, `test_sealed_invalid_entry_reported` |
| AC-15 | MET | ARCHITECTURE sections, threat-model rows, TD-008…011, arm64 smoke green on `0817541` |

Every test named above exists in `tests/` (31/31) and runs in the green `gates` job.

## Rework items

**RW-01 — Regression suite (contract "Required tests" → Regression).** Lane C.
- Problem: the contract requires every bug caused by source input during P01 to leave a fixture + failing test in `tests/regression/`. That folder does not exist.
- Evidence: the live-run bugs are pinned elsewhere — `tests/contract/test_catalog_tcgdex_contract.py::test_unown_ids_are_accepted_and_encoded` (`exu-%3F`), `tests/integration/test_tcgdex_import.py::test_tcg_pocket_sets_are_excluded`, `::test_set_missing_in_one_language_is_skipped`, `::test_empty_in_every_language_is_empty_result`.
- Required change: add `tests/regression/` with one test per live-run bug (ID encoding, TCG Pocket exclusion, set missing in one language), each with its minimal sanitized fixture under `tests/fixtures/` and a docstring naming the bug and the PR that fixed it (#33). Moving the existing tests is allowed; duplicating them is not. No change to `src/`.
- Verified by: CI green on the RW-01 PR head SHA; `pytest tests/regression -q` collects ≥ 3 tests; the `gates` artifact of that head supplied to the Orchestrator (see U-1).

## Findings (not rework)

1. **F-1 · High · process.** No Orchestrator review was recorded before merge on any Lane A PR, although the contract applied that P00 retro rule. On #18 the Executor wrote that the review comment was "still pending", and the PR was merged anyway. Second phase in a row. Not curable after merge; this review is the retrospective check. **Condition to approve the P02 contract:** PSC-04 decided and the rule enforced by tooling, not prose.
2. **F-2 · Medium · scope.** #32 (full-import script) and #33 (full-run fixes, TCG Pocket exclusion) are outside the increment plan. Owner-requested; accepted and recorded here. #32 has no recorded review.
3. **F-3 · Low.** Model profile deviation (INC-01-05…08 on Opus, Owner request), disclosed.
4. **F-4 · Low.** The contract's Baseline sha256 for `docs/context.md` (`5b7f9d85…`) is the CRLF working-copy hash; the git blob is `e4ae68ed…`. Content unchanged.
5. **F-5 · Low.** STATUS phase fields were stale; updated with this decision.

## To reach ACCEPTED
- RW-01 merged with CI green on its head SHA.
- **U-1:** `gates.json` of the RW-01 head (or of `main` after it) is supplied to the Orchestrator — the Owner downloads the `gates` artifact from the run page, or allows the artifact storage host for this session — and matches 8/8 PASS.

## Retro (proposal, for the ACCEPTED decision)
- Enforce the Lane A Orchestrator review with a required check (F-1), via PSC-04.
- Owner-requested work outside the plan gets a one-line PSC entry in STATUS before its PR (F-2).
- Baseline hashes are git-blob hashes: `git show HEAD:<path> | sha256sum` (F-4).
- The Orchestrator session needs GitHub API and artifact access before a phase review starts.
- The Orchestrator updates STATUS phase fields at every Owner decision (F-5).
