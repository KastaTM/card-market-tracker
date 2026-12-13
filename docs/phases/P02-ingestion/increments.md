# P02 — Ingestion framework + first market source · Increment briefs

Contract: `docs/phases/P02-ingestion/contract.md`. Template: context Appendix E.
Every increment: test-first; `reviewer` before the PR (plus `sec` and `arq` where the brief says so); exactly one `lane:` label; Increment Report (Appendix F) as PR body; STATUS row updated in the same PR; then Executor workflow step 7 (next ready increment, or stop and say what blocks it); never merge. From O-1 on, a `lane:A` PR merges only after the Orchestrator review comment and the `orchestrator:reviewed` label.

---

## INC-02-01

```
INC-02-01 — lane-policy check, gates-report, PSC-04 text     Lane: A (CI, agent tooling)
Covers: AC-01, AC-02      Depends on: —
```
**Change:**
- `scripts/lane_policy.py`: reads the PR's labels, comments and head commit through the GitHub REST API (`GITHUB_TOKEN`); fails on zero or more than one `lane:` label; for `lane:A`, requires the label `orchestrator:reviewed` and a comment whose body starts with `Orchestrator review:`, created after the head commit's committer date. Exit code and a one-line reason.
- New workflow job `lane-policy` on `pull_request` (`opened`, `synchronize`, `reopened`, `labeled`, `unlabeled`): `permissions: {contents: read, pull-requests: read}`; SHA-pinned actions only; no third-party action beyond `actions/checkout`.
- `gates-report`: after `scripts/gates.py`, the `gates` job creates a check-run named `gates-report` on the head SHA whose output summary is `gates.md` and whose text is `gates.json`. `checks: write` for that job only.
- `AGENTS.md`: apply the PSC-04 diff from the contract verbatim.
- Repo skills: `cmt-phase-review` (post the `Orchestrator review:` comment, then add the label), `cmt-phase-report` (`Addendum — RW-xx` mode), `cmt-gates` (read `gates-report` from the check-runs API when no local `gates.json`). Rerun their evals.
- Ask the Owner before creating the label `orchestrator:reviewed` with `gh label create`.
- After merge: ask the Owner to run O-1.

**Tests:** `tests/tooling/test_lane_policy.py` with recorded API responses: `test_lane_policy_requires_one_lane_label`, `test_lane_policy_lane_a_requires_review_after_head`, `test_lane_policy_ignores_review_before_head`, `test_lane_policy_lane_bc_need_no_review`, plus a missing-label case. The PR's own `lane-policy` run is the live evidence: red before the Orchestrator review, green after.
**Review:** `reviewer` + `sec` (`.github/`, agent tooling).
**Out of scope:** any other `AGENTS.md` or `context.md` change; GitHub App or third-party actions; auto-merge.
**Done when:** gates PASS and `lane-policy` green on head SHA · `reviewer` + `sec` OK · STATUS updated · Orchestrator review comment · Owner approval.

---

## O-1 (Owner action, not an Executor increment)

After INC-02-01 merges, the Owner adds `lane-policy` to the required status checks of `main` (strict stays on). The next Lane A report pastes `gh api repos/KastaTM/card-market-tracker/branches/main/protection` as AC-01 evidence.

---

## INC-02-08

```
INC-02-08 — Per-package coverage gate (PSC-01)     Lane: A (CI / gates)
Covers: AC-13      Depends on: INC-02-01      Merge before: INC-02-03a
```
**Change:** `scripts/gates.py` coverage gate: ≥ 90 % per package for `catalog/`, `normalization/`, `observations/` (an empty package is skipped and named in the reason), plus ≥ 80 % overall; overall coverage must not drop below `coverage-baseline.json` (committed, two decimals). The gate never lowers the baseline; a PR raises it only by editing the file, which `reviewer` checks. `gates.json` coverage reason lists each package. Close TD-002 in `TECHNICAL_DEBT.md`.
**Tests:** `test_coverage_gate_per_package` (a package at 89.9 % fails), `test_coverage_gate_no_regression` (below baseline fails, equal passes).
**Review:** `reviewer` + `sec` (gates script runs in CI).
**Out of scope:** changing the 80 % overall threshold; coverage for `infrastructure/` or `cli/` beyond the overall rule.
**Done when:** gates PASS and `lane-policy` green on head SHA · reviews OK · STATUS updated · Orchestrator review comment · Owner approval.

---

## INC-02-09

```
INC-02-09 — lane-policy hardening (PSC-07)     Lane: A (CI, agent tooling)
Covers: AC-14      Depends on: INC-02-01      Merge before: INC-02-05, INC-02-06, INC-02-07
```
**Origin:** Orchestrator review of PR #42 (INC-02-01), open questions 2–4 plus finding "the verdict is not read".
**Change:**
- `.github/workflows/lane-policy.yml`: trigger `pull_request_target` (same types); check out the **base** branch only (no `ref` to the PR head, `persist-credentials: false`); run the base-branch `scripts/lane_policy.py`. Never execute, install or read code from the PR.
- `scripts/lane_policy.py`: for `lane:A`, take the comments starting `Orchestrator review:` whose `author_association` is `OWNER`, `MEMBER` or `COLLABORATOR`; the **latest** one must have, on its first line, the form `Orchestrator review: <40-hex SHA> <ACCEPTED|REWORK_REQUIRED|BLOCKED>` (SHA and verdict are parsed from that line only), name the current `head.sha` and say `ACCEPTED`; plus the label `orchestrator:reviewed`. Drop the committer-date comparison.
- `.github/workflows/ci.yml`: move the `gates-report` publish step to its own job (`needs: gates`, `if: always()`), the only job with `checks: write`; it downloads the `gates` artifact of the same run and runs no PR code (no checkout, no `uv`). The `gates` job goes back to `contents: read`.
- `AGENTS.md`: apply the PSC-07 diff from the contract verbatim.
- `cmt-phase-review` skill: new comment format; rerun its evals. If the hooks block the Executor from writing under `.claude/`, the Executor puts the exact skill diff in the Increment Report and the Orchestrator commits it on the same branch before its review.
- Threat model: update the `lane-policy` row; record the remaining risk (a PR can still change its own `ci.yml` and create a check-run with any name while `checks: write` exists in a PR-triggered workflow) as accepted for a single-maintainer repo.

**Tests:** `test_lane_policy_requires_head_sha_match`, `test_lane_policy_latest_verdict_wins` (ACCEPTED then REWORK_REQUIRED fails), `test_lane_policy_ignores_untrusted_author`, `test_lane_policy_workflow_never_checks_out_pr_code` (workflow text: `pull_request_target`, no PR `ref`, no `uv`/`pip`), `test_gates_report_job_isolated` (only that job has `checks: write`; it has no checkout). Existing lane-policy tests adapted.
**Transition (one-time, Owner):** `pull_request_target` runs the workflow file from `main`, and the PR's own file no longer listens to `pull_request`, so **no `lane-policy` run appears on this PR**. After the Orchestrator review (`Orchestrator review: <sha> ACCEPTED` + label): if O-1 is done, the Owner (O-2) removes `lane-policy` from the required checks, merges, (O-3) adds it back; if O-1 is still pending at merge, the Owner merges and then runs O-1, and O-2/O-3 are not needed. The Executor states this in the PR body. Live evidence for AC-14 is then the first Lane A PR after the merge: `lane-policy` red before its review, green after.
**Review:** `reviewer` + `sec`.
**Out of scope:** GitHub Apps, rulesets or required-check source pinning (Owner settings); any other `AGENTS.md` change.
**Done when:** gates PASS and `lane-policy` green on head SHA · `reviewer` + `sec` OK · STATUS updated · Orchestrator review comment · Owner approval.

---

## SPIKE-02-01

```
SPIKE-02-01 — Market-price source assessment + cadence (Q1, Q5)     Lane: C (docs only)
Covers: AC-03      Depends on: —      Timebox: 3 h
```
**Question:** which legitimate sources give EUR market reference prices for singles and sealed, with terms that allow storing the history, and what cadence fits each P2 source on the Pi?
**Change:** one `docs/sources/<id>.md` per candidate from TEMPLATE, plus: price types offered (§5.5), currency, VAT, update frequency, storage/history terms, verdict with date checked. Reassess for **prices** the sources already assessed for the catalog (TCGdex, pokemontcg.io, Cardmarket); add any other EU candidate found. `docs/phases/P02-ingestion/spike-02-01-findings.md`: coverage matrix (singles / sealed × price type × EUR), options for OD-07, cadence proposal per P2 source (TCGdex catalog resync, the market candidates) with requests per day and run time on the Pi, for OD-10.
**Tests:** none (docs). Gates still run.
**Out of scope:** code; any login, API-key request or sign-up; bypassing anti-bot pages or access controls (record them as found); deciding OD-07 or OD-10.
**Done when:** gates PASS · Orchestrator review comment · STATUS updated.

---

## INC-02-02

```
INC-02-02 — ADR-0005 adapter architecture + ADR-0006 scheduling     Lane: A (ADRs)
Covers: AC-04, AC-05      Depends on: SPIKE-02-01
```
**Change:** `docs/adr/0005-adapter-architecture.md` and `docs/adr/0006-scheduling.md` from the template with every field and the points listed in AC-04 and AC-05. ADR-0006 names any dependency it needs (licence, ARM64 wheels, maintenance) and the dependency-free alternative. Both `Proposed`; the Executor sets `Accepted` in the same PR only after the Owner says so on the PR (OD-08, OD-09).
**Tests:** `test_adr_fields` covers both files.
**Review:** `reviewer` + `arq`.
**Out of scope:** code; snapshot strategy (P3); alert delivery (P6).
**Done when:** gates PASS · `reviewer` + `arq` OK · STATUS updated · Orchestrator review comment · Owner approval (OD-08, OD-09).

---

## INC-02-03a

Split from INC-02-03 (amendment of 2026-12-12, from the PR #46 Orchestrator review): (a) framework and health, (b) client hardening and locks.

```
INC-02-03a — Adapter framework and source health     Lane: A (schema, Docker, network behaviour)
Covers: AC-06 (part), AC-07, AC-12 (part)      Depends on: INC-02-02, INC-02-08, OD-08, OD-09
```
**Change:** per ADR-0005: the adapter interface, `RunContext`, `RunOutcome`, `StopReason` and the runner in `infrastructure/sources/`; zero-items rule; isolation; the `DISABLED` gate (no request). `config/sources.toml` committed (budgets only; schedules come in INC-02-07) and loaded, with the ADR-0006 missing-or-invalid-file behaviour (`CONFIG_ERROR`, exit 2), and `COPY config/` in the `Dockerfile`. A reversible migration for `source_health` (columns per ADR-0005 "Persisted") and its model; transitions per ADR-0005, incl. 2 consecutive `ACCESS_BLOCKED` → `DISABLED`; system events `SOURCE_DEGRADED`, `ADAPTER_FAILING`, `SOURCE_RECOVERED`, `SOURCE_DISABLED`, `SOURCE_ENABLED` in the system family; `ErrorCategory.ACCESS_BLOCKED` and `BUDGET_EXCEEDED`; the five collector metrics; `cmt sources status` (JSON, health state and schedule flag as separate fields); `cmt sources enable|disable <id>` (approved scope change; `enable` clears `next_allowed_at`). Health is written through one function that INC-02-03b puts under the write lock. ARCHITECTURE: framework and health section, plus the `ACCESS_BLOCKED` and `BUDGET_EXCEEDED` rows in the `ErrorCategory` table.
**Tests:** `test_adapter_failure_is_isolated`, `test_zero_items_is_failure`, `test_disabled_source_makes_no_request`; the AC-07 test names; CLI tests for `sources enable|disable` and a missing `config/sources.toml`; migration round-trip. Fake adapters, fixed clock. Health-transition tests written by `qa`.
**Review:** `reviewer` + `arq` (migration) + `sec` (Dockerfile, health gate).
**Out of scope:** `BudgetedClient`, retries, budgets and `SourceClient` changes (INC-02-03b); porting TCGdex (INC-02-04); the scheduler (INC-02-07); alert delivery.
**Done when:** gates PASS · reviews OK · STATUS updated · Orchestrator review comment · Owner approval.

---

## INC-02-03b

```
INC-02-03b — Client hardening, budgets and write locks     Lane: A (network behaviour, concurrency)
Covers: AC-06 (part), AC-12 (part)      Depends on: INC-02-03a, OD-09
```
**Change:** per ADR-0005: `BudgetedClient` wrapping each adapter's `SourceClient` (retry with backoff, bounded jitter and `Retry-After`, at most 3 attempts, request and time budgets checked before each attempt, `check_stop()`, stop with `BUDGET_EXCEEDED`); `SourceClient` hardening (30 s total deadline per request, interruptible minimum interval, shared per-host limiter, `retry_after` on `SourceRequestError`); `adapter_duration_seconds` buckets extended to 1 h. Per ADR-0006: the in-process write lock (health writes go under it) and the writer lock file taken by the CLI write commands that exist then, incl. `cmt sources enable|disable`. ARCHITECTURE framework section extended to retries, budgets and locks. Threat-model "External responses" row → `implemented (P2)`.
**Tests:** `test_retry_backoff_with_jitter` (fixed clock and seed), `test_retry_after_is_honoured`, `test_budget_stops_run`; per-host limiter shared by two clients; total deadline; writer lock refusal; every P01 HTTP-client test still green.
**Review:** `reviewer` + `sec` (network behaviour, locks).
**Also (PR #48 Orchestrator review, TD-013):** `next_allowed_at` written from a too-long `Retry-After` and checked as a runner gate (`RATE_LIMITED`, no request, health unchanged); the write-lock timeout is `STORAGE_ERROR`, never a bare `TimeoutError`; the lock wraps `HealthStore.update`.
**Out of scope:** porting TCGdex (INC-02-04); `cmt run` and its start-up checks (INC-02-07); alert delivery.
**Done when:** gates PASS · reviews OK · STATUS updated · Orchestrator review comment · Owner approval.

---

## INC-02-04

```
INC-02-04 — TCGdex on the framework + authority updates     Lane: A (identity/matching rules)
Covers: AC-08, AC-12 (part)      Depends on: INC-02-03b
```
**Change:** the TCGdex catalog import becomes an adapter on the framework (backoff, budgets, health); CLI behaviour and P01 tests unchanged. `CatalogService` applies authority updates per ADR-0004 (TD-009): name, rarity, release date, MSRP from the entity's authority source only; `updated_at` only on a real change. Close TD-009 and TD-010 in `TECHNICAL_DEBT.md`.
**Tests:** every P01 catalog test unchanged and green; `test_authority_updates_non_key_attributes`, `test_non_authority_never_updates`, `test_updated_at_only_on_real_change` (written by `qa`).
**Review:** `reviewer` + `arq`.
**Out of scope:** changing natural keys or match methods (would need an ADR-0004 change); the curated sealed import beyond what the authority rule needs; scheduling.
**Done when:** gates PASS · reviews OK · STATUS updated · Orchestrator review comment · Owner approval.

---

## INC-02-05

```
INC-02-05 — Market data contract v1     Lane: A (new data contract)
Covers: AC-09      Depends on: INC-02-03a, OD-07
```
**Change:** `docs/data-contracts/market-<id>-v1.md` from TEMPLATE, registered in the README; Pydantic ingestion models for the OD-07 source (`Decimal` prices, ISO-4217 currency, §5.5 price type, VAT flag from the source doc); fixtures in `tests/fixtures/market/<id>/` (normal, missing field, malformed, empty, pagination if any, non-EUR currency, absurd price), small and sanitized.
**Tests:** `tests/contract/test_market_<id>_contract.py`; `test_price_is_decimal_with_currency`.
**Review:** `reviewer` + `arq`.
**Out of scope:** the HTTP client and CLI (INC-02-06); anomaly flagging (P3).
**Done when:** gates PASS · reviews OK · STATUS updated · Orchestrator review comment · Owner approval.

---

## INC-02-06

```
INC-02-06 — Market adapter and cmt market fetch     Lane: A (mapping, network client)
Covers: AC-10, AC-12 (part)      Depends on: INC-02-05, INC-02-03b
```
**Change:** the market adapter on the framework, using the existing HTTP client limits; mapping of market products to canonical products through `external_id_mapping` and ADR-0004 (unmatched → candidate queue); normalization into observation domain objects in `observations/` (not persisted); `cmt market fetch --source <id> [--set <code>]` with counts in the log. Source document updated. One live fetch of one set, summary in the report.
**Tests:** the AC-10 test names; mapping and normalization tests written by `qa`; no network in tests.
**Review:** `reviewer` + `arq` (mapping) + `sec` (client).
**Out of scope:** storing observations or history (P3); the market schedule (ships disabled in INC-02-07); retail sources.
**Done when:** gates PASS · reviews OK · STATUS updated · Orchestrator review comment · Owner approval.

---

## INC-02-07

```
INC-02-07 — Scheduler cmt run + container entry point     Lane: A (Docker, CI, dependency if any)
Covers: AC-11, AC-12 (part)      Depends on: INC-02-04, OD-09, OD-10
```
**Change:** `cmt run` per ADR-0006: schedules from config with per-source interval and bounded jitter, global concurrency limit, serialized writes, clean SIGTERM, `DISABLED` schedules skipped; the TCGdex resync at the OD-10 cadence; the market schedule present with `enabled = false` (the AC-11 "schedule flagged `DISABLED`"; the source health state stays separate, ADR-0005). `Dockerfile` `CMD` becomes `cmt run` (closes TD-005); the CI arm64 smoke starts it, asserts the scheduler left the not-ready wait through a positive log event (`scheduler.ready`, logged once the start-up checks pass; `cmt healthcheck` alone cannot show it, since it is healthy during the wait too, ADR-0006) and checks `cmt healthcheck`. A `metrics_snapshot` log event every 15 minutes with every §6.6 counter (PSC-06, closes TD-004). Final ARCHITECTURE, threat-model and TECHNICAL_DEBT updates (AC-12).
**Tests:** the AC-11 test names incl. `test_metrics_snapshot_logged` (fake clock; `cmt run` SIGTERM as a subprocess); compose policy test still green.
**Review:** `reviewer` + `sec` (container, CI).
**Out of scope:** Pi deployment and log rotation (P3, TD-006); enabling the market schedule; alert delivery.
**Done when:** gates PASS incl. arm64 smoke on head SHA · reviews OK · STATUS updated · Orchestrator review comment · Owner approval → Executor prepares `report.md` (Appendix B).
