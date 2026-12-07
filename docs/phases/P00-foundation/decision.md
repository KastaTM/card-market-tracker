# P00 — Foundation · Decision

Reviewed 2026-12-08 by the Orchestrator (fresh session; did not write or direct the P00 work). Skill: `cmt-phase-review`. Format: context Appendix C.

```
DECISION: ACCEPTED
Evidence checked: PR diffs #1–#12, CI runs on every PR head SHA and on origin/main 13c9f53, gates.json (main + PR #12 head), AC evidence below
Rework items: none
Blocker: none
Retro: see below
→ PHASE CLOSED   (tag phase-00 on 13c9f531cefb23d0ae8a644740e82d42f7324b0d)
```

## Evidence checked

**`origin/main` = `13c9f531cefb23d0ae8a644740e82d42f7324b0d`** (merge of PR #12). CI push run [47940844599](https://github.com/KastaTM/card-market-tracker/actions/runs/47940844599): `gates`, `docker (linux/amd64)`, `docker (linux/arm64)` all success. Its `gates.json` (`git_sha` = `13c9f53`, 2026-12-07T23:06:01Z):

| Gate | Status | Detail |
|---|---|---|
| format | PASS | ruff 0.17.6 |
| lint | PASS | ruff 0.17.6 |
| types | PASS | mypy 2.4.1 |
| tests | PASS | 396 passed |
| coverage | PASS | 94.5 % (min 80 %; 90 % domain rule N/A, no domain code) |
| docs-layout | PASS | |
| security | PASS | 49 packages, 0 vulnerabilities; 90 files clean |
| docker | PASS | CI docker jobs success; arm64 job log shows `uid=10001` and `cmt healthcheck` → `{"status": "ok"}` |

**CI on each PR head SHA** (`gh run list --commit <head>`; all `pull_request` runs, conclusion success):

| PR | Lane label | Head | Run |
|---|---|---|---|
| [#1](https://github.com/KastaTM/card-market-tracker/pull/1) INC-00-01 | lane:A | `a8cbb0a` | none — bootstrap exception (gates N/A, approved in contract) |
| [#2](https://github.com/KastaTM/card-market-tracker/pull/2) INC-00-02 | lane:A | `f845f34` | [47876300124](https://github.com/KastaTM/card-market-tracker/actions/runs/47876300124) |
| [#3](https://github.com/KastaTM/card-market-tracker/pull/3) INC-00-03 | lane:A | `cd56746` | [47877964012](https://github.com/KastaTM/card-market-tracker/actions/runs/47877964012) |
| [#4](https://github.com/KastaTM/card-market-tracker/pull/4) INC-00-04 | lane:A | `e62aafd` | [47879763327](https://github.com/KastaTM/card-market-tracker/actions/runs/47879763327) |
| [#5](https://github.com/KastaTM/card-market-tracker/pull/5) INC-00-05 | lane:A | `b43566b` | [47881388483](https://github.com/KastaTM/card-market-tracker/actions/runs/47881388483) |
| [#6](https://github.com/KastaTM/card-market-tracker/pull/6) INC-00-06 | lane:A | `7db23fd` | [47889832681](https://github.com/KastaTM/card-market-tracker/actions/runs/47889832681) |
| [#7](https://github.com/KastaTM/card-market-tracker/pull/7) SPIKE-00-01 | lane:C | `f891501` | [47894270430](https://github.com/KastaTM/card-market-tracker/actions/runs/47894270430) |
| [#8](https://github.com/KastaTM/card-market-tracker/pull/8) INC-00-07 | lane:A | `681f54d` | [47897254804](https://github.com/KastaTM/card-market-tracker/actions/runs/47897254804) |
| [#9](https://github.com/KastaTM/card-market-tracker/pull/9) INC-00-08 | lane:A | `21c5d5f` | [47937057195](https://github.com/KastaTM/card-market-tracker/actions/runs/47937057195) |
| [#10](https://github.com/KastaTM/card-market-tracker/pull/10) Phase report | lane:C | `e6e1aa2` | [47937850895](https://github.com/KastaTM/card-market-tracker/actions/runs/47937850895) |
| [#11](https://github.com/KastaTM/card-market-tracker/pull/11) Hook rework: redirects | lane:A | `1613a5e` | [47939328764](https://github.com/KastaTM/card-market-tracker/actions/runs/47939328764) (gates + both docker jobs) |
| [#12](https://github.com/KastaTM/card-market-tracker/pull/12) Hook rework: backslash secrets | lane:A | `308ae7a` | [47940535287](https://github.com/KastaTM/card-market-tracker/actions/runs/47940535287) (gates + both docker jobs; `gates.json` 8/8 PASS) |

All 12 PRs are MERGED into `main`.

**Branch protection** (`gh api …/branches/main/protection`): required checks `gates`, `docker (linux/amd64)`, `docker (linux/arm64)`, strict; `enforce_admins` true; force pushes and deletions off; PR required (0 approvals, single-owner repo).

**PRs #11 and #12 (post-report rework of AC-16).** #11 widens `_REDIRECT_TARGET` in `scripts/hooks/cmt_hooks.py` to `>|`, `&>`, `>&`, `<>`, descriptor and `$(pwd)/` prefixes; `test_redirect_into_protected_file_is_blocked` (17 operators × 4 protected targets) plus allow cases; `reviewer` and `sec` reviews in the PR body. #12 adds `_DOT_START` so `.\.env`, `..\.env`, `C:\…\.env` and the cmd `^\` escape are blocked while regex-escaped `grep '\.env'` stays allowed; `test_backslash_secret_paths_are_blocked`, `test_regex_escaped_env_pattern_is_allowed`; `reviewer` + `sec` on the first commit; the caret-escape commit was not re-reviewed by a subagent — I read that diff and its test here and found no defect. Remaining bypass classes (quoted `\name` fragments with `Join-Path`/`+`, `cd` + relative path, encodings) are recorded in TD-007. Report "open issue 1" is closed. <!-- pragma: allowlist secret -->

## Acceptance criteria

| AC | Result | Evidence (verified on `origin/main` unless noted) |
|---|---|---|
| AC-01 | MET | Root `a2d5197` holds only `AGENTS.md` + `docs/context.md`; sha256 `f6bd7368…` / `f6d6e405…` = Baseline; `CLAUDE.md` = `@AGENTS.md`; `contract.md` / `increments.md` sha256 `c2a93e17…` / `e067180a…` as in the #1 report |
| AC-02 | MET | `docs-layout` PASS; `tests/unit/test_repo_layout.py` |
| AC-03 | MET | CI `uv sync --locked`; `test_domain_does_not_import_infrastructure` in `tests/unit/test_import_boundaries.py` |
| AC-04 | MET | `gates.json` has per-gate `name/status/reason/duration_s/tool_version` + `git_sha`, `timestamp_utc`; `test_failing_gate_sets_nonzero_exit` |
| AC-05 | MET | `.github/workflows/ci.yml`: `permissions: contents: read`, all `uses:` pinned to full SHA, artifact `gates` (downloaded) |
| AC-06 | MET | `test_secret_gate_detects_planted_token`; security PASS in CI |
| AC-07 | MET | Protection output above |
| AC-08 | MET | `test_secrets_never_logged`, `test_invalid_config_exit_code` |
| AC-09 | MET | `test_log_format`, `test_run_id_propagates`; JSON log line in arm64 smoke log |
| AC-10 | MET | `test_metric_catalog_matches_context` |
| AC-11 | MET | `test_cli_version`, `test_healthcheck_ok`, `test_healthcheck_unwritable_data_dir` (unit + subprocess); CI tests 396 passed |
| AC-12 | MET | Docker jobs green on both platforms; arm64 log `uid=10001`, healthcheck ok; `tests/unit/test_compose_policy.py` |
| AC-13 | MET | `THREAT_MODEL.md` + its tests; fresh-context security review recorded in #6 |
| AC-14 | MET | `docs/runbooks/backup-restore.md` headed "DRAFT — drill in P3" |
| AC-15 | MET | ADR-0001 / ADR-0002 `Status: Accepted`; Owner approval recorded in #6 |
| AC-16 | MET | `tests/tooling/test_hooks.py` incl. #11/#12 tests; five agent files; `REVIEW.md`. Residual heuristic gaps are deliberate debt (TD-007) |
| AC-17 | MET | Seven skills, each with `evals/evals.json`; results in #9 |
| AC-18 | MET | `docs/THIRD_PARTY_SKILLS.md` with licence, commit, read depth, remote-loading, verdict per tool; nothing installed |

## Findings (not rework; recorded as follow-ups)

1. **Lane A process gap.** No Orchestrator review is recorded on GitHub for any Lane A PR; merges relied on in-chat Owner/Orchestrator approval (#12 comment). This phase review is the retrospective Orchestrator check. → FU-01.
2. **`sec` coverage.** #8 (security-relevant hooks) had no `sec` review; #11 and #12 did, over the same hook module. Accepted.
3. **`report.md` is stale** after #11/#12 (305 → 396 tests; open issue 1 now closed). The generated sections were correct for their evidence base `47d7a48`. This decision supersedes them for the final state.
4. **STATUS** "Next action", "Blockers" and the INC-00-07 note ("#12 in review") are stale → fixed by the status proposal.
5. **Model profile deviations** (INC-00-01…05 on Opus instead of Sonnet; #7 reviewer on Sonnet) — disclosed in the report; no quality impact found.

Open debt carried into P1: TD-002 … TD-007 (`docs/TECHNICAL_DEBT.md`). Open Owner items: PSC-S1, PSC-S2, PSC-S4; GitHub 2FA; agent token without Administration rights.

## Retro

- Lane A merges need a recorded Orchestrator review before merge (a PR comment or `decision`-style note), not only in-chat approval; add this check to `cmt-gates` / the Executor workflow.
- Spawn `sec` automatically for any diff under `scripts/hooks/`, `.claude/`, `.github/` or secrets handling, not only "when relevant".
- Shell-guard hooks are regex heuristics; prefer Claude Code permission deny rules or sandboxing over more regex, and revisit TD-007 at each retro.
- When rework lands after `report.md`, regenerate the report (or add an addendum) in the same PR so the phase review starts from current evidence.
- Keep STATUS phase-level fields current: the SessionStart hook injects stale "Next action" text into every session otherwise.
