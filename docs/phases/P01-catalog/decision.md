# P01 — Catalog & canonical identity · Decision

Re-review 2026-12-12 by the Orchestrator (skill `cmt-phase-review`). Supersedes the REWORK_REQUIRED decision of the same day (commit `0826632`), whose findings and AC table still hold. Format: context Appendix C.

**Independence waiver.** This session wrote the RW-01 brief. AGENTS.md says the Orchestrator does not review work it directed in the same session. The Owner explicitly accepted the conflict on 2026-12-12 ("Accept conflict, decide here"). RW-01 is test-only and every check below is mechanical.

```
DECISION: ACCEPTED
Evidence checked: PR #37 (RW-01) head a1c6ead: check-runs gates, docker (linux/amd64), docker (linux/arm64) = success;
                  run 48914729569; gates.json of a1c6ead (supplied by the Owner, U-1); PR #37 files and body;
                  main eaa7ad1: all three check-runs success; branch protection; decision.md and STATUS.md on
                  main byte-identical to the issued files. Earlier evidence: REWORK_REQUIRED decision (0826632).
Rework items: none open (RW-01 closed by PR #37)
Blocker: none
Retro: docs/phases/P01-catalog/retro.md
→ PHASE CLOSED   (tag phase-01 on eaa7ad1)
```

## RW-01 — closed
- PR #37 `lane:C`, merged; CI green on head `a1c6ead` (all three required checks).
- Only `tests/` changed: 4 tests moved, not duplicated, from `tests/contract/test_catalog_tcgdex_contract.py` and `tests/integration/test_tcgdex_import.py` into `tests/regression/test_tcgdex_live_run_bugs.py`: `test_unown_ids_are_accepted_and_encoded` (2 cases), `test_tcg_pocket_sets_are_excluded`, `test_language_with_no_cards_is_skipped`. 5 sanitized fixtures under `tests/fixtures/regression/tcgdex/`. Each docstring names the bug and PR #33. No change to `src/`.
- `reviewer` recorded in the PR body.

## U-1 — met
`gates.json` for `a1c6eadc10eb1200a67b0df718433953fc7f785a` (timestamp `2026-12-12T01:45:27Z`, matching the `gates` artifact of run 48914729569, created `01:45:28Z`):

| Gate | Status | Detail |
|---|---|---|
| format | PASS | ruff 0.17.6 |
| lint | PASS | ruff 0.17.6 |
| types | PASS | mypy 2.4.1 |
| tests | PASS | 853 passed |
| coverage | PASS | 93.9 % (minimum 80 %) |
| docs-layout | PASS | builtin |
| security | PASS | pip-audit: 57 packages, 0 vulnerabilities, 0 ignored; detect-secrets: 176 files clean |
| docker | PASS | CI docker job success |

Matches the report's figures (853 tests, 93.9 %, 57 packages). The count is unchanged because RW-01 moved tests.

## Acceptance criteria
AC-01…AC-15: **MET**, as tabled in the REWORK_REQUIRED decision (`0826632`). AC-01 evidence completed by the Orchestrator review on [#16](https://github.com/KastaTM/card-market-tracker/pull/16#issuecomment-7641338430). The contract's regression requirement is met by `tests/regression/`.

## Findings carried forward (not rework)
- **F-1 · High · process:** no Lane A PR had a recorded Orchestrator review before merge, for the second phase running. **Condition to approve the P02 contract:** PSC-04 decided and the rule enforced by a required check.
- **F-2 · Medium:** #32 and #33 were outside the plan (Owner-requested); #32 has no recorded review.
- **F-3, F-4, F-5 · Low:** model profile deviation (disclosed); CRLF baseline hash; stale STATUS (fixed).
- **F-7 · Low (new):** PR #38 (decision) merged without a `lane:` label. `report.md` had no RW-01 addendum (P00 retro item 4); added when this decision is committed.
