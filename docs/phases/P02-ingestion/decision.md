# P02 — Ingestion framework + first market source · Decision

Phase re-review 2026-12-15 (skill `cmt-phase-review`), delegated by the Owner to a fresh-context, read-only subagent that neither wrote nor directed the work. Format: context Appendix C.

```
DECISION: ACCEPTED
Evidence checked: PR #57 head e76e73a and main 997b8d7: all check-runs success; gates-report 152439972165 and
                  152438086776, 8/8 PASS; PR #58 diff; required checks on main; AC evidence; STATUS vs GitHub
Rework items: none open (RW-01 closed by PR #58)
Blocker: none
Retro: docs/phases/P02-ingestion/retro.md
→ PHASE CLOSED   (tag phase-02 on 4ec6bc7, the merge of PR #57)
```

## Reviews
| Date | Head | Verdict |
|---|---|---|
| 2026-12-15 | `6e16046` | REWORK_REQUIRED, RW-01 ([comment](https://github.com/KastaTM/card-market-tracker/pull/57#issuecomment-7730750242)) |
| 2026-12-15 | `e76e73a` | ACCEPTED ([comment](https://github.com/KastaTM/card-market-tracker/pull/57#issuecomment-7731254944)) |

The Owner approves the decision by merging the closing PR (#59); PHASE CLOSED takes effect then.

## RW-01 — closed (PR #58, Lane C, merge `997b8d7`)
- The live `"cardmarket": null` case is in `tests/regression/test_tcgdex_market_live_run_bugs.py`. Its fixture was moved, not copied; no `src/` change.
- The docstring names the bug and PR #55. CI is green on head `b7370e4`.
- Checked independently: with the old rule restored in a scratch copy, the regression suite gives 1 failed, 4 passed (`pricing: value_error`).
- No other live source-input bug was found in the PR bodies or commit log.

## Gates
Tests: 1213 passed. Coverage: 95.01 % (baseline 93.96 %); catalog 98.70 %, normalization 94.72 %, observations 100 %. Audit: 57 packages, 0 vulnerabilities. Test counts by level match the RW-01 addendum.

## Acceptance criteria: AC-01…AC-14 MET
- **AC-01:** `lane-policy` is a required check on `main`. Red → green on `b711a84`. Its two time-based tests were superseded by PSC-07.
- **AC-03:** review comment on PR #43, posted after the merge.
- **AC-08:** two P01 test files changed, under the Owner-approved scope change of 2026-12-12.
- **AC-10:** live `sv06.5` run `d1951200…` SUCCEEDED, 99 units, 0 failed (PR #55 body).
- **AC-11:** the arm64 job log on `997b8d7` shows `scheduler.ready`, healthcheck `ok`, `scheduler.stopped`.
- **AC-14:** red → green on #54 (`29e19ff`), not on #52, the first Lane A PR after INC-02-09, whose runs ended in `startup_failure`.
- **Others:** every test named in the contract exists on `main`, in a suite that passes in CI. Skill eval results (AC-02) were read, not rerun.

## Findings carried forward (not rework)
- **F-1 · Medium · process:** from PR #45 on (report.md says #46), delegated subagents did the Orchestrator reviews and the Executor merged with the Owner's OK. AGENTS.md still says the Executor never merges. All verdicts come from the Owner's account, so `lane-policy` cannot prove independence.
- **F-2 · Low · report.md:** it says seven increments deviated to Opus (its table shows eight) and 10 market source documents (8 were added).
- **F-3 · Low · docs:** the threat model's `main` protection row omits `lane-policy`. The market data contract does not link the regression fixture. Both fixed in the closing PR.
- **F-4 · Low:** PR #57's description said INCOMPLETE until 2026-12-15; corrected after the review.
