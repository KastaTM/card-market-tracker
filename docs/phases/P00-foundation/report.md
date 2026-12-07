# P00 — Foundation · Phase Completion Report

Prepared 2026-12-07 by the Executor, following context Appendix B.

```
PHASE COMPLETION REPORT
Phase:            P00 — Foundation
Proposed status:  READY_FOR_ACCEPTANCE, with the open issues below (one verified hook gap)
```

Evidence base: `origin/main` at `47d7a48552bc4bcfee5a445b3b8cffc84240c8d3`. CI on that commit: [run 47937315281](https://github.com/KastaTM/card-market-tracker/actions/runs/47937315281), success. Its tree equals the PR #9 head `21c5d5f`; gate details below come from that head's [run 47937057195](https://github.com/KastaTM/card-market-tracker/actions/runs/47937057195) `gates.json`.

## PRs / increments

| ID | Lane | PR | Head | Merge commit |
|---|---|---|---|---|
| INC-00-01 Bootstrap | A (bootstrap exception) | [#1](https://github.com/KastaTM/card-market-tracker/pull/1) | `a8cbb0a` | `2b38b91` |
| INC-00-02 Project, gates, CI | A | [#2](https://github.com/KastaTM/card-market-tracker/pull/2) | `f845f34` | `c56cad8` |
| INC-00-03 Security gates | A | [#3](https://github.com/KastaTM/card-market-tracker/pull/3) | `cd56746` | `ccd702c` |
| O-1 Branch protection | Owner action | — | — | — |
| INC-00-04 Config, logging, CLI | A | [#4](https://github.com/KastaTM/card-market-tracker/pull/4) | `e62aafd` | `3b89efa` |
| INC-00-05 Docker multi-arch | A | [#5](https://github.com/KastaTM/card-market-tracker/pull/5) | `b43566b` | `ffe01fd` |
| INC-00-06 Threat model, ADRs | A | [#6](https://github.com/KastaTM/card-market-tracker/pull/6) | `7db23fd` | `d2ecf9e` |
| SPIKE-00-01 Third-party tooling | C | [#7](https://github.com/KastaTM/card-market-tracker/pull/7) | `f891501` | `7cbdf52` |
| INC-00-07 Hooks, subagents | A | [#8](https://github.com/KastaTM/card-market-tracker/pull/8) | `681f54d` | `c2fdcb4` |
| INC-00-08 Project skills | A | [#9](https://github.com/KastaTM/card-market-tracker/pull/9) | `21c5d5f` | `47d7a48` |

## Model profile used · Specialists used

- INC-00-01 to 00-07 and SPIKE-00-01: Claude Opus 5.5 (the app's session model). INC-00-01 to 00-05 deviate from the contract profile (Sonnet 5.5 · medium).
- INC-00-08: Claude Sonnet 5.5. Eval subagents: Sonnet. Reviewer: the `reviewer` subagent, whose definition sets `opus` (the PR #9 body wrongly says Sonnet).
- Independent review: a fresh-context subagent on every PR (Sonnet for #7, which deviates from the contract's Opus 5.5 · high for reviewers). PR #6 had a security-focused one. Specialists: `investigador` (SPIKE-00-01), `reviewer` (INC-00-08). `sec`, `arq`, `qa` and `sre` were not used.

## Objectives

A reproducible, gated, CI-verified repository skeleton with config, logging, observability baseline, agent tooling and process docs (contract "Objective").

## Implemented

Python 3.12 project with `uv`; `scripts/gates.py` run identically locally and in CI; dependency audit and secret scan; multi-arch Docker image with a native ARM64 smoke test; settings, JSON logging, metric catalog and `cmt` CLI; docs skeleton and templates; threat model and backup runbook draft; Claude Code hooks, five subagents, `REVIEW.md`; seven project skills; third-party tooling evaluation (nothing adopted).

## Architecture · ADRs · Data contracts · Database

- Architecture: module skeleton per context §11; domain modules cannot import `infrastructure` or `cli` (tested).
- ADRs: [0001 packaging with uv](../../adr/0001-packaging-with-uv.md), [0002 SQLite WAL for the MVP](../../adr/0002-sqlite-wal-for-mvp.md), both Accepted.
- Data contracts: templates only. Database changes: none (nothing to reverse).

## Threat model · Technical debt · Observability

- Threat model: baseline added in INC-00-06 ([THREAT_MODEL.md](../../threat-model/THREAT_MODEL.md)).
- Debt: opened TD-001 to TD-007; TD-001 closed in INC-00-04; open TD-002 to TD-007.
- Observability: JSON logs with `run_id` and a closed `error_category`; in-process metric catalog; `cmt healthcheck` as container probe. No exporter (TD-004).

## Tests

305 passed, 0 skipped in CI. Coverage 94.5 %.

| Level | Collected (local checkout, same tree as `47d7a48`) |
|---|---|
| unit (`tests/unit`) | 152 |
| integration (`tests/integration`) | 6 |
| tooling (`tests/tooling`) | 147 |
| contract | 0 (N/A: no external integration in P0) |
| regression | 0 (N/A: no external integration in P0) |

## Quality gates

| Gate | Result |
|---|---|
| format | PASS |
| lint | PASS |
| types (`mypy --strict src/ scripts/`) | PASS |
| tests | PASS (305 passed) |
| coverage | PASS (94.5 %, minimum 80 %; the 90 % domain rule is N/A, no domain code) |
| docs-layout | PASS |
| security | PASS (49 packages, 0 vulnerabilities; 89 files clean) |
| docker | PASS (`linux/amd64` and `linux/arm64` jobs) |

INC-00-01 had gates N/A under the approved bootstrap exception.

## Acceptance criteria

| AC | Result | Evidence |
|---|---|---|
| AC-01 | MET | Root `a2d5197` holds only `AGENTS.md` and `docs/context.md`, sha256 equal to the Baseline; `CLAUDE.md` is `@AGENTS.md`; committed contract and briefs hash to `c2a93e17…` and `e067180a…` as in the [#1](https://github.com/KastaTM/card-market-tracker/pull/1) report |
| AC-02 | MET | `tests/unit/test_repo_layout.py`; `docs-layout` PASS |
| AC-03 | MET | CI step `uv sync --locked`; `test_domain_does_not_import_infrastructure` |
| AC-04 | MET | `tests/unit/test_gates.py`, incl. `test_failing_gate_sets_nonzero_exit` |
| AC-05 | MET | `.github/workflows/ci.yml` (SHA-pinned actions, `contents: read`, uploads `gates`); runs above |
| AC-06 | MET | `test_secret_gate_detects_planted_token`; security PASS. Stricter than written: any known vulnerability fails (Owner accepted) |
| AC-07 | MET | `gh api …/branches/main/protection`: PR required, checks `gates` + both docker jobs, admins enforced, force push and deletion off |
| AC-08 | MET | `test_secrets_never_logged`, `test_invalid_config_exit_code` |
| AC-09 | MET | `test_log_format`, `test_run_id_propagates` |
| AC-10 | MET | `test_metric_catalog_matches_context` |
| AC-11 | MET | `test_cli_version`, `test_healthcheck_ok`, `test_healthcheck_unwritable_data_dir` (skipped on Windows, ran in CI: 0 skipped) |
| AC-12 | MET | CI docker jobs: UID 10001, `cmt healthcheck` status ok on both platforms; `tests/unit/test_compose_policy.py` |
| AC-13 | MET | Threat model file and its tests; security review recorded in [#6](https://github.com/KastaTM/card-market-tracker/pull/6) |
| AC-14 | MET | [backup-restore.md](../../runbooks/backup-restore.md), marked DRAFT |
| AC-15 | MET | Both ADRs `Accepted`; Owner approval recorded in [#6](https://github.com/KastaTM/card-market-tracker/pull/6); `test_adr_fields` |
| AC-16 | MET, with a gap | `tests/tooling/test_hooks.py`, `tests/tooling/test_agents.py`, `REVIEW.md`. The named edit and read cases are blocked, but shell redirects can bypass the protection (open issue 1). `.env.example` stays editable (Owner decision) |
| AC-17 | MET | Seven skills under `.claude/skills/`; `tests/tooling/test_skills.py`; results in [#9](https://github.com/KastaTM/card-market-tracker/pull/9). Five of 14 eval results predate a wording refinement |
| AC-18 | MET | [THIRD_PARTY_SKILLS.md](../../THIRD_PARTY_SKILLS.md); reading was summary-level; nothing installed or vendored |

## Known limitations

- Eval runs are single, without baselines.
- Agent guardrails beyond file tools are heuristic or prompt-only (TD-007).
- The backup runbook is untested until P3.
- Several PRs exceed the ~400-line guideline (#2, #3, #4, #8), mostly tests.

## Open issues

1. **Hook gap (verified 2026-12-07):** `pre_tool_use_reason` blocks `>` into `docs/context.md` but allows `&>` and `>|`. A fix task is proposed to the Owner.
2. INC-00-07 (security-relevant hooks) had no `sec` review; context §13.3 asks for it "when relevant". Its first review was an emulated `reviewer` (Owner accepted).
3. No Orchestrator review is recorded on GitHub for PRs #1–#9 (no reviews or comments); merges relied on the Owner's OK.
4. Proposed changes still open: PSC-S1, PSC-S2, PSC-S4 (the `AGENTS.md` step-4 diff is in [#8](https://github.com/KastaTM/card-market-tracker/pull/8)).
5. STATUS "Next action" and "Blockers" still describe INC-00-01 (Orchestrator fields).
6. Eval feedback on the Owner's skills and the ADR "Superseded" wording: see [#9](https://github.com/KastaTM/card-market-tracker/pull/9).
7. Owner tasks from the threat model: GitHub 2FA; an agent token without Administration rights; Docker at boot on the Pi (P3).

## Recommendation

Accept P00 once the Orchestrator has decided whether open issue 1 is rework (RW) or debt. The Executor recommends fixing it before P1: it is small and it weakens a P0 safety control.

READY_FOR_ORCHESTRATOR_REVIEW
