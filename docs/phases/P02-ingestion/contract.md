# P02 — Ingestion framework + first market source · Phase Contract

| | |
|---|---|
| Status | APPROVED by Owner 2026-12-12 (incl. the PSC-04 `AGENTS.md` diff, PSC-06 and PSC-01; PSC-07 amendment approved the same day; PSC-08 approved on merge of PR #44) |
| Drafted | 2026-12-12 by Orchestrator |
| Source | `docs/context.md` §12 (P2 row), §6.2, §6.6, §6.7, §8, §10, §13, §15 (Q1, Q5); P01 decision and retro |
| Baseline (git blobs on `main` `5be11af`) | `AGENTS.md` sha256 `f6bd736825e2563a8e3a8f96bd89d69a53832eae77fe0a946c86ed932b2af3a1` · `docs/context.md` sha256 `e4ae68ed9792e847c5b0f247355e84dd3a03a74a7e8ea993416f941425acf184` (`git show HEAD:<path> \| sha256sum`) |

```
PHASE CONTRACT
Phase ID / Name:  P02 — Ingestion framework + first market source
```

## Objective
Every source runs through one isolated, health-tracked, polite adapter framework, scheduled in-process on the Pi, and a first legitimate EUR market-price source is validated and normalized into observations, with the process rule that failed twice (Lane A Orchestrator review) enforced by CI.

## In scope
1. Context §12 P2 row: adapter interface, validation, normalization, contract tests, fixtures, source health, scheduling ADR.
2. The first market-price source (§12 phase name; Q1): assessment spike, Owner choice, data contract, adapter and normalization into observation objects.
3. Polling cadence per source (Q5) for the sources used in P2.
4. Debt whose exit is P2: TD-005 (container `sleep infinity`), TD-009 (authority attribute updates), TD-010 (no health, backoff or budget).
5. **PSC-04, approved by the Owner 2026-12-12, with the `lane-policy` check:** P00 retro items 1, 2, 4, 5 and P01 retro items 1, 2, 4, 5 (see INC-02-01).
6. **PSC-01, approved 2026-12-12:** per-package coverage gate, closes TD-002 (INC-02-08).
7. **PSC-06, approved 2026-12-12:** periodic `metrics_snapshot` log event, closes TD-004 (INC-02-07).
8. **PSC-07, approved 2026-12-12 (amendment from the INC-02-01 review):** `lane-policy` hardening (INC-02-09).

## Out of scope
- **Storing observations or price history** (P3: observation store, snapshot strategy ADR, `ANOMALOUS_INPUT`). In P2 market observations are built, validated and counted, never persisted. The market schedule ships `DISABLED` until P3 stores them, so P2 never polls prices it would throw away.
- Raw-payload retention and pruning (P3, §6.4).
- Retail stores, listing states, change events (P4); discovery (P5); alerts and Telegram (P6). System-health conditions are emitted as structured log events and metrics only; their delivery channel is P6.
- A metrics exporter, Prometheus or dashboards (PSC-06 closes TD-004 with a log event only).
- FastAPI, `/health` and `/readiness` endpoints (the service has no HTTP surface in P2).
- Deployment to the Pi, backups running on the Pi, TD-006, TD-011 (P3).
- Any change to `docs/context.md` or `AGENTS.md` other than the PSC-04, PSC-07 and PSC-08 diffs below.

## Dependencies
- P01 PHASE CLOSED 2026-12-12, tag `phase-01` (met).
- ADR-0002 (SQLite WAL, single writer), ADR-0003 (identity), ADR-0004 (matching): Accepted.
- Owner prerequisites: add `lane-policy` to the required checks after INC-02-01 merges (O-1).

## Owner decisions (required; the Orchestrator does not decide these)
| ID | Decision | Input | Needed before |
|---|---|---|---|
| OD-07 | First market-price source | SPIKE-02-01 findings (options only) | INC-02-05 |
| OD-08 | Accept ADR-0005 (adapter architecture and source health) | INC-02-02 PR | INC-02-03a |
| OD-09 | Accept ADR-0006 (scheduling), including any scheduler dependency it proposes | INC-02-02 PR | INC-02-03a, INC-02-03b, INC-02-07 |
| OD-10 | Polling cadence per P2 source (Q5) | SPIKE-02-01 proposal, recorded in `docs/sources/<id>.md` | INC-02-07 |

**If SPIKE-02-01 finds no `ALLOWED` EUR market source**, INC-02-05 and INC-02-06 are `BLOCKED` (reason: Q1 unresolved; unblock: an `ALLOWED` source or an Owner-approved contract change). The phase cannot close without them except by an Owner-approved contract amendment.

## Approved process change — PSC-04 (Lane A diff to `AGENTS.md`)
Approved in principle by the Owner 2026-12-12; this exact diff is approved with the contract. Applied verbatim in INC-02-01.

```diff
@@ ## Orchestrator rules
-- **Verify, don't trust:** check CI **on the PR's head SHA**, `gates.json`, and AC evidence. Anything not verified counts as not met.
+- **Verify, don't trust:** check CI **on the PR's head SHA**, `gates.json` (the `gates-report` check-run), and AC evidence. Anything not verified counts as not met.
+- **Lane A review is recorded on the PR:** after its last commit, post a comment starting `Orchestrator review:` with the verdict, then add the label `orchestrator:reviewed`. The required `lane-policy` check blocks the merge otherwise; a new push invalidates the review.
+- Update the phase fields of `docs/STATUS.md` at every Owner decision.
@@ ## Executor rules
 - **Scope is fixed.** If the brief seems to need more, propose it in your report. Don't do it.
+- **Out-of-plan work asked by the Owner** gets a one-line "Proposed scope change" in `docs/STATUS.md`, approved by the Owner, before its PR opens.
@@ ## Executor workflow
 4. Independent review by a fresh-context reviewer. Until the `reviewer` subagent exists (INC-00-07), spawn a fresh subagent with: *"Review this diff against the increment brief and docs/context.md. Report defects with file:line, scope creep, missing tests and security issues. Don't fix anything."* Resolve its findings.
+   Also run `sec` on any diff under `scripts/hooks/`, `.claude/`, `.github/` or touching secrets.
-5. Open the PR: Conventional Commits title, label `lane:A|B|C`, and the **Increment Report** (context Appendix F) as the body.
+5. Open the PR: Conventional Commits title, exactly one label `lane:A|B|C` (`lane-policy` checks it), and the **Increment Report** (context Appendix F) as the body.
 6. Update your increment's row in `docs/STATUS.md` in the same PR.
+   Rework that lands after `report.md` also appends an `Addendum — RW-xx` section to it.
```

## Architectural constraints
- Adapters live under `infrastructure/sources/<id>/`, one package per source, behind one interface; domain packages never import them (§6.2, existing import-boundary test).
- One adapter's failure never affects another adapter or the scheduler (§6.2). External failures never corrupt internal state; every run is idempotent (§6.7).
- Zero items where the source normally returns items is a failure (`EMPTY_RESULT`), never an empty success (§6.6).
- Health states are exactly `HEALTHY`, `DEGRADED`, `FAILED`, `DISABLED` (§6.6). A `DISABLED` source is never called.
- Retries use exponential backoff with jitter and honour `Retry-After`; every run has a request budget and a wall-clock budget; a global concurrency limit is sized for the Pi (§8).
- SQLite single writer (ADR-0002): the scheduler serializes writes; no two runs write at the same time.
- Money is `Decimal` + ISO-4217; prices carry a §5.5 price type; `observed_at` is UTC and timezone-aware; VAT status is recorded per source (§5.7).
- Market and system events never share a type family (§5.6).
- Market products map to canonical products only through `external_id_mapping` and the ADR-0004 rules; unmatched products go to the candidate queue, never force-matched.
- Market data is stored only where the source's terms allow it; the source document states it (historical-first, §3.2).
- Every migration reversible, with a verified backup first (P01 AC-05, AC-06).
- No new dependency unless an accepted ADR in this phase names it and the Owner approves it (OD-09).

## Acceptance criteria
| AC | Criterion | Evidence |
|---|---|---|
| AC-01 | A required `lane-policy` check (logic in `scripts/lane_policy.py`) fails a PR with zero or more than one `lane:` label, and fails a `lane:A` PR unless it has the label `orchestrator:reviewed` **and** a comment starting `Orchestrator review:` created after the head commit. It reruns on `opened`, `synchronize`, `reopened`, `labeled`, `unlabeled`. Its token has read-only `pull-requests` and `contents`. CI also publishes `gates.json` as the output of a `gates-report` check-run on the head SHA. Branch protection requires `lane-policy`. | `test_lane_policy_requires_one_lane_label`, `test_lane_policy_lane_a_requires_review_after_head`, `test_lane_policy_ignores_review_before_head`, `test_lane_policy_lane_bc_need_no_review`; the INC-02-01 PR's own `lane-policy` run failing before and passing after the Orchestrator review; `gates-report` output read via `GET /commits/<sha>/check-runs`; `gh api …/branches/main/protection` |
| AC-02 | `AGENTS.md` carries the PSC-04 diff verbatim and stays ≤ 150 lines; the repo skills `cmt-phase-review` (post the review comment and label), `cmt-phase-report` (RW addendum) and `cmt-gates` (read `gates-report`) are updated and their evals rerun. | `git diff` against the approved diff; `wc -l AGENTS.md`; eval results in the INC-02-01 report |
| AC-03 | SPIKE-02-01: one `docs/sources/<id>.md` per assessed market-price candidate, every TEMPLATE field filled, plus: price types offered (§5.5), currency, VAT, update frequency, whether storing the history is allowed, verdict `ALLOWED` / `RESTRICTED` / `REJECTED` with date checked; `docs/phases/P02-ingestion/spike-02-01-findings.md` with a coverage matrix (singles / sealed × price type), options for OD-07, and a cadence proposal per P2 source (OD-10) with requests per day, sized for the Pi. | Files; Orchestrator review comment on the PR |
| AC-04 | `docs/adr/0005-adapter-architecture.md` (every §13.10 field) fixes: the adapter interface and run lifecycle; the mapping of failures to `ErrorCategory`; the health state machine with thresholds and recovery; retry, backoff, jitter and `Retry-After`; request and time budgets; the zero-items rule; isolation; what is persisted (health) and what is not (raw payloads, observations). `Accepted` after OD-08. | File; `test_adr_fields`; Owner approval on the PR |
| AC-05 | `docs/adr/0006-scheduling.md` (every §13.10 field) compares at least APScheduler in-process, cron, and a plain in-process loop, and fixes: single-writer serialization, per-source interval + jitter, global concurrency limit, missed-run policy after downtime or power loss, graceful shutdown. `Accepted` after OD-09. | File; `test_adr_fields`; Owner approval on the PR |
| AC-06 | Adapter framework per ADR-0005: one adapter's exception or timeout leaves other adapters' runs and the scheduler unaffected; zero items → `EMPTY_RESULT`; retries back off with bounded jitter and honour `Retry-After`; a run stops at its request or time budget with `error_category=BUDGET_EXCEEDED` (or the ADR's name); a `DISABLED` source makes no request. | `test_adapter_failure_is_isolated`, `test_zero_items_is_failure`, `test_retry_backoff_with_jitter` (fixed clock and seed), `test_retry_after_is_honoured`, `test_budget_stops_run`, `test_disabled_source_makes_no_request` |
| AC-07 | Source health persisted per source (reversible migration): consecutive-failure counter, last success, last failure category, state transitions per ADR-0005, surviving restarts. Crossing a threshold logs a system event (`ADAPTER_FAILING` / `SOURCE_DEGRADED`) in the system family, never a market type. `uv run cmt sources status` prints JSON. `collector_runs_total`, `collector_failures_total`, `provider_requests_total`, `provider_errors_total`, `adapter_duration_seconds` are updated. | `test_health_transitions`, `test_health_persists_across_runs`, `test_system_health_event_logged`, `test_collector_metrics_updated`, `test_cli_sources_status`; `test_migrations_roundtrip` and `test_models_match_migrations` still green |
| AC-08 | The TCGdex catalog import runs on the framework (closes TD-010): backoff, budgets and health apply; every P01 catalog test stays green. Authority updates (closes TD-009): a record from an entity's authority source updates name, rarity, release date and MSRP; a non-authority source never does; `updated_at` changes only on a real change. | P01 tests unchanged and green; `test_authority_updates_non_key_attributes`, `test_non_authority_never_updates`, `test_updated_at_only_on_real_change`; TD-009 and TD-010 closed in `TECHNICAL_DEBT.md` |
| AC-09 | Market data contract v1 for the OD-07 source: `docs/data-contracts/market-<id>-v1.md` from TEMPLATE, registered in the README; Pydantic models reject missing fields, wrong types, unexpected nulls and non-ISO currencies; prices parse to `Decimal` (never `float`); each price is tagged with a §5.5 price type; fixtures (normal, missing field, malformed, empty, pagination if any, non-EUR currency, absurd price) are small and sanitized. | Files; `tests/contract/test_market_<id>_contract.py`; `test_price_is_decimal_with_currency` |
| AC-10 | `uv run cmt market fetch --source <id> [--set <code>]` validates, maps and normalizes records into observation objects (canonical product or candidate, source, `observed_at` UTC, price type, `Decimal` + currency) without persisting them; unmatched products go to the candidate queue (ADR-0004); zero items → `EMPTY_RESULT`, exit ≠ 0; a rerun creates no duplicate candidates or mappings; logs carry `run_id` and counts; `products_processed_total` is incremented. One live fetch of one set, with its log summary, is in the report. | `test_market_record_normalizes_to_observation`, `test_unmapped_market_product_becomes_candidate`, `test_market_fetch_empty_fails`, `test_market_fetch_is_idempotent`; live-run excerpt in the INC-02-06 report |
| AC-11 | `uv run cmt run` is the long-running scheduler per ADR-0006 and the container `CMD` (closes TD-005): schedules come from config, per-source interval with bounded jitter, global concurrency limit, writes serialized, SIGTERM finishes or aborts the current run cleanly; schedules flagged `DISABLED` never run; the market schedule ships `DISABLED`; the TCGdex resync runs at the OD-10 cadence. The CI arm64 smoke starts the container with `cmt run`, and `cmt healthcheck` reports healthy. | `test_scheduler_jitter_within_bounds`, `test_global_concurrency_limit`, `test_writes_are_serialized`, `test_sigterm_stops_cleanly`, `test_disabled_schedule_never_runs`, `test_market_schedule_disabled_by_default`, `test_metrics_snapshot_logged` (PSC-06); CI `docker (linux/arm64)` log on the head SHA |
| AC-12 | Docs: `docs/ARCHITECTURE.md` describes the framework, health and scheduler; each P2 source document carries its cadence (OD-10); the threat-model rows "External responses" (budgets, backoff) and "Agent tooling" (`lane-policy`) move to `implemented (P2)` with links; TD-004, TD-005, TD-009, TD-010 closed (TD-002 by AC-13) and any new debt registered. | Files; threat-model tests; `docs-layout` gate |
| AC-13 | `scripts/gates.py` coverage gate enforces ≥ 90 % for `catalog/`, `normalization/` and `observations/` and fails if overall coverage drops below the committed `coverage-baseline.json`, which only moves up (closes TD-002). | `test_coverage_gate_per_package`, `test_coverage_gate_no_regression`; `gates.json` coverage reason lists each package |
| AC-14 | `lane-policy` hardened (PSC-07): the workflow runs under `pull_request_target` from the base branch and never checks out or executes PR code; a `lane:A` PR passes only if the **latest** `Orchestrator review:` comment from an `OWNER`, `MEMBER` or `COLLABORATOR` names the current head SHA with verdict `ACCEPTED` (and the label is present), so a later `REWORK_REQUIRED` or `BLOCKED` comment fails it; `gates-report` is published by its own job, the only one with `checks: write`, which runs no PR code. `AGENTS.md` carries the PSC-07 diff verbatim; `cmt-phase-review` uses the new comment format. Threat model records the remaining forged-check-run risk. | `test_lane_policy_requires_head_sha_match`, `test_lane_policy_latest_verdict_wins`, `test_lane_policy_ignores_untrusted_author`, `test_lane_policy_workflow_never_checks_out_pr_code`, `test_gates_report_job_isolated`; the first Lane A PR after INC-02-09 merges: `lane-policy` (run from `main` under `pull_request_target`) red → green; O-2/O-3 transition recorded; `git diff` of `AGENTS.md` against the approved diff |

## Proposed scope changes (Owner decision)
- **PSC-06 — APPROVED 2026-12-12.** `cmt run` logs a `metrics_snapshot` event with every §6.6 counter every 15 minutes (no exporter, no new dependency); closes TD-004. In INC-02-07, covered by AC-11 (`test_metrics_snapshot_logged`).
- **PSC-01 — APPROVED 2026-12-12.** Per-package coverage gate; closes TD-002. INC-02-08, AC-13.
- **PSC-07 — APPROVED 2026-12-12 (INC-02-01 review, PR #42).** `lane-policy` hardening: base-branch script under `pull_request_target`, review comment bound to the head SHA and verdict, `author_association` filter, isolated `gates-report` job. INC-02-09, AC-14. Exact `AGENTS.md` diff (applies on top of PSC-04):
  ```diff
  -- **Lane A review is recorded on the PR:** after its last commit, post a comment starting `Orchestrator review:` with the verdict, then add the label `orchestrator:reviewed`. The required `lane-policy` check blocks the merge otherwise; a new push invalidates the review.
  +- **Lane A review is recorded on the PR:** post a comment `Orchestrator review: <head SHA> <ACCEPTED|REWORK_REQUIRED|BLOCKED>` for the PR's current head; only on `ACCEPTED`, then add the label `orchestrator:reviewed`. The required `lane-policy` check passes only when the latest such comment names the current head with `ACCEPTED`, so a new push or a later verdict invalidates the review.
  ```
- **PSC-08 — requested by the Owner 2026-12-12; approved by merging PR #44 (Lane A).** One Executor session works through the ready P02 increments one at a time, one PR each, instead of one increment per session. Gates are unchanged: the Executor never merges, never starts an increment whose dependencies are not merged or whose Owner decisions are missing, and every Lane A PR still needs the Orchestrator review and Owner approval. Applied directly in PR #44, because the hooks block the Executor from editing `docs/context.md`. After RW-01 of the PR #44 review it also covers the executor prompt template and the Executor "Never does" cell. The block below is `git diff main -- AGENTS.md docs/context.md` on this branch, indented two spaces:
  ```diff
  diff --git a/AGENTS.md b/AGENTS.md
  index b51bec5..87b9b79 100644
  --- a/AGENTS.md
  +++ b/AGENTS.md
  @@ -29,7 +29,7 @@ From then on, everything follows the normal flow below.
   |---|---|---|---|
   | **Owner** | The human | Approves scope, roadmap and every Lane A change; merges to `main` | — |
   | **Orchestrator** | Claude project "CMT — Orchestrator" | Contracts, executor prompts, reviews, decisions, STATUS (phase level) | Writes production code or tests; reviews work it directed in the same session |
  -| **Executor** | A Claude Code session in the local folder | Implements **one increment per session**, exactly as briefed | Expands scope; merges; pushes to `main` (except the bootstrap seed commit); declares `PHASE CLOSED` |
  +| **Executor** | A Claude Code session in the local folder | Implements the phase's increments **one at a time, one PR each**, exactly as briefed; may continue with the next ready increment in the same session | Expands scope; merges; pushes to `main` (except the bootstrap seed commit); declares `PHASE CLOSED`; starts an increment whose dependencies are not merged or whose Owner decisions are missing |
   
   ## Lanes (context §13.3)
   - **A — Decision:** ADRs, schema and migrations, identity and matching, breaking data contracts, security, CI, new dependencies, agent tooling. Needs Orchestrator review **and** Owner approval before merge.
  @@ -47,7 +47,7 @@ When in doubt, use the higher lane.
     Read: AGENTS.md, docs/STATUS.md, docs/phases/PNN-<name>/increments.md (#INC-NN-XX), contract.md
     Model: <from the contract's model profile>
     Notes: <only what the brief does not already say>
  -  Finish with the Increment Report (context Appendix F) and stop. Do not merge.
  +  Finish with the Increment Report (context Appendix F), then follow Executor workflow step 7. Do not merge.
     ```
   - **Verify, don't trust:** check CI **on the PR's head SHA**, `gates.json` (the `gates-report` check-run), and AC evidence. Anything not verified counts as not met.
   - **Lane A review is recorded on the PR:** after its last commit, post a comment starting `Orchestrator review:` with the verdict, then add the label `orchestrator:reviewed`. The required `lane-policy` check blocks the merge otherwise; a new push invalidates the review.
  @@ -73,7 +73,7 @@ When in doubt, use the higher lane.
   5. Open the PR: Conventional Commits title, exactly one label `lane:A|B|C` (`lane-policy` checks it), and the **Increment Report** (context Appendix F) as the body.
   6. Update your increment's row in `docs/STATUS.md` in the same PR.
      Rework that lands after `report.md` also appends an `Addendum — RW-xx` section to it.
  -7. Send the Increment Report to the Owner and **stop**. Don't merge.
  +7. Send the Increment Report to the Owner. Don't merge. Then continue with the next **ready** increment (every dependency merged on `main`, its Owner decisions recorded), starting from a fresh `main` and re-reading `docs/STATUS.md` and its brief. If none is ready, **stop** and say exactly what blocks it.
   
   ## Commands
   | Task | Command | Available from |
  diff --git a/docs/context.md b/docs/context.md
  index 6c7da2f..4c4849d 100644
  --- a/docs/context.md
  +++ b/docs/context.md
  @@ -2,8 +2,8 @@
   
   | | |
   |---|---|
  -| Version | 2.4 (operating model v2, skills, increment report; AGENTS.md as the shared agent map; minimal starting point) |
  -| Date | 2026-11-28 |
  +| Version | 2.5 (2.4 + the Executor chains ready increments in one session, PSC-08) |
  +| Date | 2026-12-12 |
   | Status | Baseline. The Orchestrator proposes changes; the Owner approves them. |
   | Language | English for repo, code and docs. Conversations may be in Spanish. |
   
  @@ -314,7 +314,7 @@ Design goals: **state lives in the repo, not in chats**; **small units of work**
   |---|---|---|---|
   | **Owner** | You | Vision; approval of scope and roadmap changes; Lane A approvals; merges to `main` (Lane B/C merges can be delegated) | — |
   | **Orchestrator** | Claude, in the project's main chat, with read access to GitHub | This file, `ROADMAP.md`, `STATUS.md`, phase contracts, acceptance decisions; **checks the evidence itself** (diff, CI run) | Writes production code in a phase it reviews |
  -| **Executor** | A Claude Code session, one per increment (or one per phase if the phase is small) | Implementation, tests, gates, PRs, increment status rows | Edits this file, accepted ADRs or decisions; expands scope; declares `PHASE CLOSED` |
  +| **Executor** | A Claude Code session that works through a phase's increments one at a time, one PR each, continuing while the next increment is ready | Implementation, tests, gates, PRs, increment status rows | Edits this file, accepted ADRs or decisions; expands scope; declares `PHASE CLOSED` |
   | **Specialists** | Claude Code subagents in `.claude/agents/` | Narrow tasks delegated by the Executor | Review their own work |
   
   **Specialist roster for the MVP (6 instead of 13).** Fewer roles means less overhead. Recurring know-how such as integrations and discovery becomes *skills*, not roles.
  @@ -358,7 +358,7 @@ Orchestrator: Phase Contract + increment plan ──► Owner OK ──► STATU
                 → scripts/gates → reviewer subagent → PR with lane label
       CI:       same gates script (+ optional Claude review on the PR)
       Lane A:   Orchestrator review + Owner approval    Lane B/C: merge when green + reviewed
  -    STATUS.md row updated · Executor posts an Increment Report (App. F) and STOPS
  +    STATUS.md row updated · Executor posts an Increment Report (App. F), then starts the next ready increment or STOPS
     Executor:     Phase Completion Report, generated from evidence (App. B)
     Orchestrator: checks it on GitHub → ACCEPTED | REWORK_REQUIRED (RW-xx) | BLOCKED
     ACCEPTED →    decision.md committed · tag phase-NN · retro · next contract
  ```
- **Carried from P01, still undecided:** PSC-02 (`cmt-data-contract` skill), PSC-03 (`cmt-source-assessment` skill; could be derived from SPIKE-02-01), PSC-05 (permission deny rules, TD-007). Also PSC-S1, PSC-S2, PSC-S4, GitHub 2FA.

## Increment plan
Order = dependency order. Briefs in `increments.md`.

| ID | Title | Lane | Covers | Depends on |
|---|---|---|---|---|
| INC-02-01 | `lane-policy` check, `gates-report`, PSC-04 text | A (CI, agent tooling) | AC-01, AC-02 | — |
| O-1 | Owner: add `lane-policy` to required checks | Owner action | AC-01 (protection) | INC-02-01 |
| INC-02-08 | Per-package coverage gate (PSC-01) | A (CI / gates) | AC-13 | INC-02-01 |
| INC-02-09 | `lane-policy` hardening (PSC-07) | A (CI, agent tooling) | AC-14 | INC-02-01 |
| SPIKE-02-01 | Market-price source assessment + cadence (Q1, Q5) | C (docs only) | AC-03 | — |
| INC-02-02 | ADR-0005 adapter architecture + ADR-0006 scheduling | A (ADRs) | AC-04, AC-05 | SPIKE-02-01 |
| INC-02-03a | Adapter framework and source health | A (schema, Docker, network behaviour) | AC-06 (part), AC-07, AC-12 (part) | INC-02-02, INC-02-08, OD-08, OD-09 |
| INC-02-03b | Client hardening, budgets and write locks | A (network behaviour, concurrency) | AC-06 (part), AC-12 (part) | INC-02-03a, OD-09 |
| INC-02-04 | TCGdex on the framework + authority updates | A (identity/matching rules) | AC-08, AC-12 (part) | INC-02-03b |
| INC-02-05 | Market data contract v1 | A (new data contract) | AC-09 | INC-02-03a, OD-07 |
| INC-02-06 | Market adapter and `cmt market fetch` | A (mapping, network client) | AC-10, AC-12 (part) | INC-02-05, INC-02-03b |
| INC-02-07 | Scheduler `cmt run` + container entry point | A (Docker, CI, dependency if any) | AC-11, AC-12 (part) | INC-02-04, OD-09, OD-10 |

SPIKE-02-01 and INC-02-01 can run in parallel. INC-02-08 merges before INC-02-03a, the first increment with new `normalization/` or `observations/` code. INC-02-03 is split into INC-02-03a and INC-02-03b (brief amendment of 2026-12-12, from the PR #46 Orchestrator review; adds one increment). INC-02-09 (PSC-07) is the next Lane A increment to merge; it was planned to merge before any other Lane A PR after INC-02-01, but INC-02-08, -02, -03a, -03b and -04 merged first, under the Orchestrator review rule below (10 increments: above the 3–8 guide, PSC-07 accepted by the Owner). Until it lands, the Orchestrator removes `orchestrator:reviewed` on any non-`ACCEPTED` verdict.

## Spikes
- **SPIKE-02-01** — *Which legitimate sources give EUR market reference prices (§5.5 types) for singles and sealed, with terms that allow storing the history, and what polling cadence fits each P2 source and the Pi?* · timebox 3 h · output: `docs/sources/<id>.md` per candidate + `spike-02-01-findings.md` (AC-03). Options only; the Owner decides OD-07 and OD-10.

## Required tests
- **Unit:** lane policy, backoff/jitter (fixed clock and seed), budgets, health state machine, scheduler jitter and concurrency, authority updates, normalization to observations.
- **Integration:** framework runs with fake adapters (failure isolation, zero items, disabled source); TCGdex and market runs against a fake HTTP server; migrations round-trip; `cmt sources status`, `cmt market fetch`, `cmt run` (SIGTERM) as subprocesses.
- **Contract:** market source contract tests (AC-09); TCGdex contract tests stay green.
- **Regression:** every bug caused by source input in P2 leaves a fixture + test in `tests/regression/`.
- AC-critical logic (health transitions, normalization to observations, market product mapping): tests written or reviewed by `qa`, not the author.
- No test touches the network (existing socket guard).

## Observability expectations
`run_id` per collector run; the five collector metrics of AC-07 plus `products_processed_total`; health state per source readable with `cmt sources status`; system-health events in their own family; a `metrics_snapshot` log event every 15 minutes (PSC-06).

## Security considerations
Threat-model rows (`docs/threat-model/THREAT_MODEL.md`):
- **External responses:** the existing client limits (timeout, size, TLS, redirect policy) apply to every adapter; budgets and backoff added (AC-06). The market source is untrusted input: validation (AC-09), absurd-price fixture.
- **Sources / ToS:** no market adapter before an `ALLOWED` verdict that covers storing history (AC-03); polite cadence (OD-10); a source that blocks access is marked `DISABLED`, never worked around (§10).
- **Agent tooling / CI:** `lane-policy` and `gates-report` change workflows: SHA-pinned actions only, least-privilege tokens; the `checks: write` permission for `gates-report` is limited to that job; `sec` review required. Residual risk: the review comment and label can be added by any account with write access (single-user repo, accepted).
- **Database:** one reversible migration (health), verified backup first.
- Every increment is Lane A except SPIKE-02-01: gates + `reviewer` + `arq` (ADRs, schema, mapping) + `sec` (INC-02-01, INC-02-03a, INC-02-03b, INC-02-06, INC-02-07, INC-02-09) + Orchestrator review comment + Owner approval. From O-1 on, `lane-policy` enforces the review.

## Mandatory quality gates (§13.9)
| Gate | P2 rule |
|---|---|
| Functional acceptance | Every AC met with evidence |
| Formatting / lint | Required |
| Types | `mypy --strict src/` |
| Tests | Unit, integration, contract, regression |
| Coverage | ≥ 80 % overall; ≥ 90 % for `catalog/`, `normalization/`, `observations/`, never below `coverage-baseline.json` — enforced by the gate from INC-02-08 (before it: `coverage report --include` output in the report) |
| Security | Audit + secret scan; threat model updated (AC-12) |
| Architecture / DB | `reviewer` every increment; `arq` for ADRs, the health migration and market mapping; migrations reversible |
| Docs | Every increment |
| Docker | Both architectures; arm64 smoke runs `cmt run` from INC-02-07 |
| CI | Green on the PR head SHA; `lane-policy` green from INC-02-01 on |

## Deliverables
Code: `scripts/lane_policy.py`, `.github/workflows/` changes, framework and health under `infrastructure/sources/` and `infrastructure/db/`, one migration, market adapter package, `cmt sources status`, `cmt market fetch`, `cmt run`, `Dockerfile` `CMD`.
Docs: ADR-0005, ADR-0006, `docs/sources/<market candidates>.md`, `docs/data-contracts/market-<id>-v1.md`, `spike-02-01-findings.md`, ARCHITECTURE, threat model, TECHNICAL_DEBT, `AGENTS.md` (PSC-04), repo skills, `docs/phases/P02-ingestion/{report,decision,retro}.md`.

## Model profile
`Default (§13.8)`. Per increment (Claude Code model · effort):

| Increment | Model · effort | Why |
|---|---|---|
| INC-02-01 | Claude Sonnet 5.5 · medium | CI and tooling (`sre`-type work); `sec` review on Opus |
| SPIKE-02-01 | Claude Opus 5.5 · high | ToS / licence reading; untrusted web content |
| INC-02-02 | Claude Opus 5.5 · high | Two architecture ADRs (`arq`) |
| INC-02-03a | Claude Sonnet 5.5 · medium | Framework per an accepted ADR; health tests by `qa` |
| INC-02-03b | Claude Sonnet 5.5 · medium | Client and locks per accepted ADRs; `sec` review |
| INC-02-04 | Claude Opus 5.5 · high | Touches ADR-0004 authority rules |
| INC-02-05 | Claude Sonnet 5.5 · medium | Contract, models, fixtures |
| INC-02-06 | Claude Sonnet 5.5 · medium | Adapter and normalization; mapping tests by `qa`; `sec` review |
| INC-02-07 | Claude Sonnet 5.5 · medium | Scheduler, Docker, CI (`sre`) |
| INC-02-08 | Claude Sonnet 5.5 · medium | Gates script (`sre`) |
| INC-02-09 | Claude Sonnet 5.5 · medium | CI and tooling; `sec` review on Opus |
| Fixture sanitising, docs sync | Claude Haiku 5.5 | Mechanical work |
| `reviewer`, `arq`, `sec` (all) | Claude Opus 5.5 · high | §13.8 |

The §13.8 cross-phase escalation row is not used: its model is not confirmed available. Escalation triggers (switch to Claude Opus 5.5 · high and report the switch): a gate fails twice for the same reason; a mapping or identity question not answered by ADR-0003/0004 (stop and ask the Orchestrator); a scheduling or concurrency bug that reproduces only on arm64; the market source behaves differently from its contract in the live run; any doubt about whether a source's terms allow storing prices (stop and ask).

## Ready check
Every Appendix A field is filled; 10 increments + 1 spike (INC-02-09 added by PSC-07; INC-02-03 split into INC-02-03a and INC-02-03b); every increment has a brief in `increments.md` and a lane; every AC maps to an increment and an evidence type. Orchestrator evidence access, checked 2026-12-12: GitHub REST read/comment works from the Orchestrator session; artifact download does not, which `gates-report` (AC-01) removes. **Ready. Approved by the Owner 2026-12-12.**
