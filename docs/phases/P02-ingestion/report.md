# P02 — Phase Completion Report

Generated 2026-12-15 by the Executor (`cmt-phase-report` skill) against `origin/main` `d35ecdee8f173c5b7610695b10e680b10a59d14d` (merge of PR #55). Every ⚙ field comes from `git`, `gh` and the `gates-report` check-run read on that date. `NOT VERIFIED` means the evidence could not be read; an AC that depends on it is `NOT MET`.

```
PHASE COMPLETION REPORT
Phase:            P02 — Ingestion framework + first market source
Proposed status:  INCOMPLETE (AC-01, AC-03)
```

## PRs / increments ⚙

Source: `gh pr list --state merged` and `git log --first-parent phase-01..origin/main`.

| ID | Lane | PR | Head SHA | Merge commit | Merged (UTC) |
|---|---|---|---|---|---|
| INC-02-01 — `lane-policy`, `gates-report`, PSC-04 | A | [#42](https://github.com/KastaTM/card-market-tracker/pull/42) | `b711a84` | `fa35019` | 2026-12-12 13:58 |
| SPIKE-02-01 — market-price sources + cadence | C | [#43](https://github.com/KastaTM/card-market-tracker/pull/43) | `3aaf45b` | `569dde1` | 2026-12-12 14:00 |
| INC-02-08 — per-package coverage gate (PSC-01) | A | [#45](https://github.com/KastaTM/card-market-tracker/pull/45) | `9ab0ce8` | `ac52299` | 2026-12-12 16:10 |
| INC-02-02 — ADR-0005 + ADR-0006 | A | [#46](https://github.com/KastaTM/card-market-tracker/pull/46) | `7e98fea` | `109a4b4` | 2026-12-12 16:34 |
| INC-02-03a — adapter framework and source health | A | [#48](https://github.com/KastaTM/card-market-tracker/pull/48) | `aa54c91` | `16e49b7` | 2026-12-12 18:23 |
| INC-02-03b — client hardening, budgets, write locks | A | [#49](https://github.com/KastaTM/card-market-tracker/pull/49) | `43dd442` | `eb8beea` | 2026-12-12 18:52 |
| INC-02-04 — TCGdex on the framework + authority updates | A | [#50](https://github.com/KastaTM/card-market-tracker/pull/50) | `534c080` | `3f56cc7` | 2026-12-12 23:52 |
| INC-02-09 — `lane-policy` hardening (PSC-07) | A | [#51](https://github.com/KastaTM/card-market-tracker/pull/51) | `746e42c` | `89cb02a` | 2026-12-13 12:58 |
| INC-02-07 — scheduler `cmt run` + container entry point | A | [#52](https://github.com/KastaTM/card-market-tracker/pull/52) | `1911f32` | `a6ff09e` | 2026-12-13 17:35 |
| INC-02-05 — market data contract v1 | A | [#54](https://github.com/KastaTM/card-market-tracker/pull/54) | `29e19ff` | `71d15bb` | 2026-12-14 22:04 |
| INC-02-06 — market adapter and `cmt market fetch` | A | [#55](https://github.com/KastaTM/card-market-tracker/pull/55) | `492b14c` | `d35ecde` | 2026-12-14 23:00 |

Process PRs (not increments): [#44](https://github.com/KastaTM/card-market-tracker/pull/44) PSC-07 + PSC-08, Lane A, merge `521ac37`; [#47](https://github.com/KastaTM/card-market-tracker/pull/47) INC-02-03 split, Lane A, merge `2bfe1ec`; [#53](https://github.com/KastaTM/card-market-tracker/pull/53) STATUS row, Lane C, merge `eccab9f`.
Open, not merged: [#56](https://github.com/KastaTM/card-market-tracker/pull/56) ADR-0007 (Proposed) + STATUS reconciliation, Lane A, head `41a3a15`, `lane-policy` failing (no review yet).
Owner action O-1 (add `lane-policy` to required checks): **not done** (see AC-01).

Every Lane A PR carries the label `orchestrator:reviewed` and an `Orchestrator review:` comment from an `OWNER` account whose last verdict is `ACCEPTED` (read with `GET /issues/<n>/comments`). #42, #45 and #50 use the pre-PSC-07 comment format (no SHA or SHA in the text), which was the rule before INC-02-09 merged. SPIKE-02-01 (#43) has **no** comment at all.

## Model profile used · specialists used

From each PR body ("Model used").

| Increment | Profile | Used | Specialists |
|---|---|---|---|
| INC-02-01 | Sonnet 5.5 · medium | Opus 5.5 (session model) | reviewer, sec |
| SPIKE-02-01 | Opus 5.5 · high | Opus 5.5 · high | reviewer |
| INC-02-08 | Sonnet 5.5 · medium | Opus 5.5 (Owner's choice) | reviewer, sec |
| INC-02-02 | Opus 5.5 · high | Opus 5.5 | reviewer, arq |
| INC-02-03a | Sonnet 5.5 · medium | Opus 5.5 · high (Owner: "Sigue con Opus") | reviewer, sec, arq, qa |
| INC-02-03b | Sonnet 5.5 · medium | Opus 5.5 · high (Owner's choice) | reviewer, sec |
| INC-02-04 | Opus 5.5 · high | Opus 5.5 · high | reviewer, arq, qa |
| INC-02-09 | Sonnet 5.5 · medium | Opus 5.5 · high (Owner's choice) | reviewer, sec |
| INC-02-07 | Sonnet 5.5 · medium | Opus 5.5 · high (Owner's choice) | reviewer, sec |
| INC-02-05 | Sonnet 5.5 · medium | Opus 5.5 · high (Owner's choice) | reviewer, arq |
| INC-02-06 | Sonnet 5.5 · medium | Opus 5.5 · high (Owner's choice) | reviewer, sec, arq, qa |

Deviations: seven increments ran on Opus 5.5 instead of the profile's Sonnet 5.5 by the Owner's choice, each stated in its PR body. Every `sec` review the contract lists (INC-02-01, -03a, -03b, -06, -07, -09) is named in its PR body. From PR #46 on, Orchestrator reviews were delegated to fresh-context subagents and merges were done by the Executor under the Owner's in-chat authorisation (stated in the PR bodies, e.g. #46 "Process"); the review comments are posted from the Owner's account.

## Objectives

Every source runs through one isolated, health-tracked, polite adapter framework, scheduled in-process on the Pi; a first legitimate EUR market-price source is validated and normalized into observations; the Lane A Orchestrator review is enforced by CI (`lane-policy`).

## Implemented

- `lane-policy` check (`scripts/lane_policy.py`, `.github/workflows/lane-policy.yml`) under `pull_request_target`, head-SHA-bound verdicts, trusted-author filter; isolated `gates-report` job publishing `gates.json` as a check-run (INC-02-01, INC-02-09).
- Per-package coverage gate and `coverage-baseline.json` (INC-02-08).
- ADR-0005 adapter architecture and source health; ADR-0006 scheduling (plain in-process loop) — both `Accepted` (OD-08, OD-09).
- Adapter framework, `source_health` persistence, system-health events, collector metrics, `cmt sources status|enable|disable` (INC-02-03a).
- `BudgetedClient` (retry, backoff with jitter, `Retry-After`, request and time budgets), `SourceClient` hardening, write lock (INC-02-03b).
- TCGdex catalog import on the framework; authority attribute updates (INC-02-04).
- `cmt run` scheduler as the container `CMD`, TCGdex delta resync at the OD-10 cadence, skip rule, `metrics_snapshot` (INC-02-07).
- TCGdex market pricing (Cardmarket EUR) data contract v1 and Pydantic models (INC-02-05); market adapter and `cmt market fetch`, normalization into observation objects, never persisted (INC-02-06).
- SPIKE-02-01: 10 market source documents plus `spike-02-01-findings.md`.

## Architecture changes · ADRs · data contracts · database changes

- ADRs: [0005](../../adr/0005-adapter-architecture.md) Accepted, [0006](../../adr/0006-scheduling.md) Accepted. ADR-0007 (market facets resolve through the authority's mappings) is **Proposed in open PR #56**, not on `main`.
- Data contracts: new [`market-tcgdex-market-v1.md`](../../data-contracts/market-tcgdex-market-v1.md) (registered in the README); `catalog-tcgdex-v1.md` and `catalog-sealed-curated-v1.md` updated.
- Database (all reversible; `test_migrations_roundtrip`, `test_models_match_migrations` green in CI): `0004_source_health`, `0005_catalog_updated_at` (approved scope change), `0006_source_unit_state` (approved scope change).
- Sources: `docs/sources/` gains `cardmarket-price-guide`, `cardtrader`, `justtcg`, `pokemonpricetracker`, `pokemontcg-io-market`, `pricecharting`, `scrydex`, `tcgdex-market`; `tcgdex.md` carries OD-10.
- 69 commits, 124 files, +10 873 / −269 lines (`git diff --stat phase-01..origin/main`).

## Threat model changes · technical debt · observability

- Threat model: "External responses" (polite polling, budgets, backoff → `implemented (P2)`), "Agent tooling" (`lane-policy` → `implemented (P2, INC-02-01)`, hardened by INC-02-09, residual forged-check-run risk recorded), single writer, clock control, restart policy, data contracts and source registry rows.
- Debt closed: TD-002, TD-004, TD-005, TD-009, TD-010 (plus TD-013 and TD-015, opened and closed inside P02). Debt opened and still open: TD-012, TD-014, TD-016, TD-017, TD-018, TD-019 (`docs/TECHNICAL_DEBT.md` on `origin/main`).
- Observability: `run_id` per run; `collector_runs_total`, `collector_failures_total`, `provider_requests_total`, `provider_errors_total`, `adapter_duration_seconds`, `products_processed_total`; health per source via `cmt sources status`; system-health events (`ADAPTER_FAILING`, `SOURCE_DEGRADED`); `metrics_snapshot` every 15 min.

## Tests ⚙

Counts from `uv run pytest <dir> --collect-only -q` on the local checkout at `d35ecde` (= `origin/main`). Result from the `gates-report` check-run on the same SHA: **1213 passed** (sum of the levels below matches).

| Level | Count | Result |
|---|---|---|
| unit (`tests/unit/`) | 644 | PASS |
| integration (`tests/integration/`) | 174 | PASS |
| contract (`tests/contract/`) | 112 | PASS |
| regression (`tests/regression/`) | 4 | PASS — 0 added in P02: the one source-input defect found live (`"cardmarket": null`, INC-02-06) was covered by a contract fixture and test instead of `tests/regression/` |
| tooling (`tests/tooling/`) | 279 | PASS |

## Quality gates ⚙

From the [`gates-report` check-run](https://github.com/KastaTM/card-market-tracker/runs/152100555459) on `d35ecde`, CI run [49414735486](https://github.com/KastaTM/card-market-tracker/actions/runs/49414735486) (push, success).

- format: PASS (ruff 0.17.6)
- lint: PASS (ruff 0.17.6)
- types: PASS (mypy 2.4.1)
- tests: PASS — 1213 passed
- coverage: PASS — overall 95.00 % (min 80 %, baseline 93.96 %); catalog 98.70 %, normalization 94.72 %, observations 100.00 % (min 90 %)
- docs-layout: PASS
- security: PASS — pip-audit 57 packages, 0 vulnerabilities; detect-secrets 252 files clean
- docker: PASS — `docker (linux/amd64)` and `docker (linux/arm64)` jobs success; the arm64 smoke starts `cmt run`, waits for `scheduler.ready`, runs `cmt healthcheck` (`status: ok`) and checks `scheduler.stopped`
- CI on PR head SHAs: `gates`, `docker` ×2 and `gates-report` green on every increment head listed above. `lane-policy` on heads: green on #42 (`b711a84`), #54 (`29e19ff`), #55 (`492b14c`); no run on #51 (by design, `pull_request_target` runs from `main`); **`startup_failure` on #52 (`1911f32`)**, before the Owner's Actions policy allowed `pull_request_target`.

## Acceptance criteria

- **AC-01: NOT MET** — Logic and tests met: `test_lane_policy_requires_one_lane_label`, `test_lane_policy_lane_bc_need_no_review` (`tests/tooling/test_lane_policy.py`); the time-based tests `test_lane_policy_lane_a_requires_review_after_head` and `test_lane_policy_ignores_review_before_head` were removed by INC-02-09 (`b55987c`) and superseded by the head-SHA rule (`test_lane_policy_requires_head_sha_match`, AC-14). INC-02-01's own `lane-policy` went red → green on `b711a84` (runs [48980380556](https://github.com/KastaTM/card-market-tracker/actions/runs/48980380556) → [48981233495](https://github.com/KastaTM/card-market-tracker/actions/runs/48981233495)). Workflow permissions `contents: read`, `pull-requests: read`; triggers include `opened, synchronize, reopened, labeled, unlabeled`. `gates-report` read via `GET /commits/d35ecde…/check-runs`. **Missing: branch protection does not require `lane-policy`.** `gh api …/branches/main/protection` returns 403 with this token, but `gh api repos/KastaTM/card-market-tracker/branches/main` shows `required_status_checks.contexts = ["gates", "docker (linux/amd64)", "docker (linux/arm64)"]`, and `GET /rules/branches/main` returns `[]`. O-1 is not done.
- **AC-02: MET** — `AGENTS.md` contains every PSC-04 line (as amended by PSC-07; each checked with `grep -F`), 107 lines (`wc -l`). Skills `cmt-phase-review`, `cmt-phase-report`, `cmt-gates` updated; evals rerun 3/3 PASS each (PR #42 body, AC-02 line).
- **AC-03: NOT MET** — Files exist: 10 candidate documents under `docs/sources/` and [`spike-02-01-findings.md`](spike-02-01-findings.md) with a coverage matrix, OD-07 options and an OD-10 cadence proposal. **Missing: the contract's evidence "Orchestrator review comment on the PR"** — PR #43 has 0 comments (`GET /issues/43/comments`); it was merged without the review (STATUS row). Per-field completeness of each source document was not re-audited here.
- **AC-04: MET** — `docs/adr/0005-adapter-architecture.md`, Status `Accepted` (2026-12-12); `test_adr_fields` (`tests/unit/test_repo_layout.py`) green; Orchestrator review ACCEPTED on #46 head `7e98fea`; OD-08.
- **AC-05: MET** — `docs/adr/0006-scheduling.md`, Status `Accepted` (2026-12-12); `test_adr_fields` green; same PR #46 review; OD-09.
- **AC-06: MET** — `test_adapter_failure_is_isolated`, `test_zero_items_is_failure`, `test_disabled_source_makes_no_request` (`tests/integration/test_adapter_framework.py`); `test_retry_backoff_with_jitter`, `test_retry_after_is_honoured`, `test_budget_stops_run` (`tests/unit/test_budgeted_client.py`); all in the 1213 passed on `d35ecde`.
- **AC-07: MET** — `test_health_transitions` (`tests/unit/test_source_health.py`), `test_health_persists_across_runs`, `test_system_health_event_logged`, `test_collector_metrics_updated` (`tests/integration/test_adapter_framework.py`), `test_cli_sources_status` (`tests/integration/test_cli_sources.py`); `test_migrations_roundtrip`, `test_models_match_migrations` (`tests/unit/test_db.py`); migration `0004_source_health`.
- **AC-08: MET** — `test_authority_updates_non_key_attributes`, `test_non_authority_never_updates`, `test_updated_at_only_on_real_change` (`tests/integration/test_authority_updates.py`); P01 catalog tests in the green suite; TD-009 and TD-010 no longer in `TECHNICAL_DEBT.md`.
- **AC-09: MET** — [`market-tcgdex-market-v1.md`](../../data-contracts/market-tcgdex-market-v1.md), registered in `docs/data-contracts/README.md`; `tests/contract/test_market_tcgdex_market_contract.py` incl. `test_price_is_decimal_with_currency`; fixtures under `tests/fixtures/market/tcgdex-market/`.
- **AC-10: MET** — `test_market_record_normalizes_to_observation`, `test_unmapped_market_product_becomes_candidate`, `test_market_fetch_empty_fails`, `test_market_fetch_is_idempotent` (`tests/integration/test_market_fetch.py`); live fetch of set `sv06.5` on 2026-12-14 with log excerpt (run `d1951200…`, `SUCCEEDED`, 99 units, 0 failed; rerun created no new candidates) in the PR #55 body.
- **AC-11: MET** — `test_scheduler_jitter_within_bounds`, `test_global_concurrency_limit`, `test_writes_are_serialized`, `test_metrics_snapshot_logged` (`tests/unit/test_scheduler.py`); `test_sigterm_stops_cleanly`, `test_disabled_schedule_never_runs` (`tests/integration/test_cli_run.py`); `test_market_schedule_disabled_by_default` (`tests/unit/test_sources_config.py`); `Dockerfile` `CMD ["cmt", "run"]`; `config/sources.toml` `[sources.tcgdex.schedule]` daily 04:00 ± 900 s (OD-10), `[sources.tcgdex-market.schedule] enabled = false`; arm64 smoke in job [152099204512](https://github.com/KastaTM/card-market-tracker/actions/runs/49414735486/job/152099204512) on `d35ecde`.
- **AC-12: MET** — `docs/ARCHITECTURE.md` "Source adapters and health (P02)"; cadence in `docs/sources/tcgdex.md` (OD-10) and `docs/sources/tcgdex-market.md` (manual only in P2); threat-model rows "Polite polling" (External responses) and `lane-policy` (Agent tooling) `implemented (P2)` with links; TD-002, TD-004, TD-005, TD-009, TD-010 closed; new debt TD-012…TD-019 registered; `docs-layout` gate PASS.
- **AC-13: MET** — `test_coverage_gate_per_package`, `test_coverage_gate_no_regression` (`tests/unit/test_coverage_gate.py`); `gates.json` coverage reason lists catalog, normalization and observations (above).
- **AC-14: MET** — `test_lane_policy_requires_head_sha_match`, `test_lane_policy_latest_verdict_wins`, `test_lane_policy_ignores_untrusted_author`, `test_lane_policy_workflow_never_checks_out_pr_code`, `test_gates_report_job_isolated` (`tests/tooling/test_lane_policy.py`); workflow on `pull_request_target`, no PR checkout; `AGENTS.md` carries the PSC-07 line verbatim (`grep -F`); `cmt-phase-review` uses `Orchestrator review: <head SHA> <verdict>`; threat model records the forged-check-run residual risk. Live: `lane-policy` from `main` under `pull_request_target` on PR #54 head `29e19ff`, red → green across the review: [49401985215](https://github.com/KastaTM/card-market-tracker/actions/runs/49401985215) (failure) → [49402657816](https://github.com/KastaTM/card-market-tracker/actions/runs/49402657816) (success), after the Owner's Actions policy allowing `pull_request_target` (2026-12-13). Deviation: the first Lane A PR after INC-02-09 was #52, whose `lane-policy` runs ended in `startup_failure` before that policy existed; the red → green evidence is therefore from the second one, #54. O-2/O-3 were not needed (O-1 not done at merge; STATUS row of INC-02-09).

## Known limitations

- Market observations are built and counted, never stored (P3). The market schedule ships `DISABLED`; `watchlist = []`.
- OD-07 rests on an Owner risk acceptance: TCGdex does not state that storing price history is allowed (`docs/sources/tcgdex-market.md`). OD-07 part 2 (Cardmarket price guide) waits on Cardmarket's terms.
- Health and back-off are per source, not per host (TD-019); the delta resync sees only `cardCount` changes (TD-018).

## Open issues

1. **O-1 (Owner):** add `lane-policy` to the required checks on `main`. Blocks AC-01. Until then `lane-policy` is advisory and a Lane A PR can merge with it red.
2. **SPIKE-02-01 review (Orchestrator):** post the `Orchestrator review:` comment on PR #43. Blocks AC-03.
3. **ADR-0007 (Owner approval, PR #56):** records the 2026-12-14 identity-reuse decision (the ADR-0004 clarification INC-02-06 asked for). Not an AC, but `cmt market fetch` on `main` already relies on it.
4. Watchlist and market cadence: Owner decisions before the market schedule is enabled (with TD-019).
5. Carried: PSC-02, PSC-03, PSC-05; PSC-S1, PSC-S2, PSC-S4; GitHub 2FA; English sealed region; ADR-0002 foreign-keys exception.

Drift found while collecting:
- `docs/STATUS.md` on `main` still shows INC-02-09, INC-02-05 and INC-02-06 as `in review` and lists OD-07/OD-10/PSC-08 as waiting; all are merged or decided. PR #56 reconciles it.
- `config/sources.toml` comment above `[sources.tcgdex-market]` still says "OD-07 is open", the candidate is "RESTRICTED" and "it has no adapter"; all three are out of date after INC-02-05/06 (Lane C fix).
- `docs/threat-model/THREAT_MODEL.md` says `lane-policy` is "Required on `main` after O-1", which is accurate, but nothing records that O-1 is still pending.

## Recommendation

Do not accept yet. The engineering scope is complete and green on `d35ecde`; two evidence items are missing. Close AC-01 with O-1 (then confirm with `GET /branches/main`), close AC-03 with the Orchestrator review comment on PR #43, decide PR #56, and then re-check this report (an addendum, not a rewrite) before the Orchestrator decision.

READY_FOR_ORCHESTRATOR_REVIEW

## Addendum — closing evidence (2026-12-15)

Collected on 2026-12-15 against `origin/main` `7a2b08d59f610bafad516b779a41d6d503558975` (merge of PR #56). The sections above stay as written against `d35ecde`.

- **PR [#56](https://github.com/KastaTM/card-market-tracker/pull/56)** (Lane A) merged as `7a2b08d`, head `2d69bad`:
  - [ADR-0007](../../adr/0007-market-sources-resolve-through-authority-mappings.md) is `Accepted`. The Owner approved it on the PR ("ADR-0007 approved") before the one-line Status flip.
  - Orchestrator reviews: REWORK_REQUIRED on `11ec580` (RW-01..03, documentation), then ACCEPTED on `3e71c45` and on `2d69bad`, both delegated.
  - `lane-policy` was green on the head.
  - The PR also reconciled STATUS, recorded the Cardmarket-file ruling and fixed the stale `cli/run.py` comment.
- **Gates** on `7a2b08d`, from `gates-report` check-run [152120584701](https://github.com/KastaTM/card-market-tracker/runs/152120584701): format, lint, types, docs-layout, security and docker PASS; tests PASS with 1213 passed; coverage PASS at 95.00 % (baseline 93.96 %). `docker (linux/amd64)` and `docker (linux/arm64)` succeeded.
- **AC-01: MET.** Read-only `gh api repos/KastaTM/card-market-tracker/branches/main` returns `required_status_checks.contexts = ["gates", "docker (linux/amd64)", "docker (linux/arm64)", "lane-policy"]`, so O-1 is done (Owner, 2026-12-15). The rest of the AC-01 evidence is unchanged from above.
- **AC-03: MET.** The Orchestrator review comment on PR #43 now exists: [`Orchestrator review: 3aaf45b… ACCEPTED`](https://github.com/KastaTM/card-market-tracker/pull/43#issuecomment-7717052264), a delegated post-merge review. It checked each of the 8 market source files field by field at the head of #43, plus `spike-02-01-findings.md`.
  - Its medium finding, the spike's 4 `HEAD` requests and 3 range reads on the Cardmarket files, is ruled on in [`cardmarket-price-guide.md`](../../sources/cardmarket-price-guide.md): no automated requests until the Owner clears the Cardmarket terms.
- **Open issue 3 (ADR-0007): closed.**
- **Every AC is now MET** (AC-01…AC-14).

```
Proposed status:  READY_FOR_ACCEPTANCE
```

Still open, not blocking acceptance:
- watchlist, market cadence and TD-019 before the market schedule is enabled;
- TD-018;
- the Cardmarket terms (OD-07 part 2);
- the catalog-attribute ADR (0008);
- the items carried over from P01.

READY_FOR_ORCHESTRATOR_REVIEW

## Addendum — RW-01 (2026-12-15)

Rework from the [phase review of `6e16046`](https://github.com/KastaTM/card-market-tracker/pull/57#issuecomment-7730750242) (REWORK_REQUIRED): the contract's Required tests → Regression rule was not met for the live `"cardmarket": null` bug. Evidence collected against `origin/main` `997b8d7e1fe353ccf6ff7da572de595ff15c7111`.

- **PR [#58](https://github.com/KastaTM/card-market-tracker/pull/58)** (Lane C): head `b7370e4`, merged as `997b8d7` on 2026-12-15 10:03 UTC. CI on the head is green: `gates`, `docker` ×2, `gates-report` and `lane-policy`.
- **Change:** `test_null_cardmarket_block_means_not_listed` in `tests/regression/test_tcgdex_market_live_run_bugs.py`, with the live payload of `sv06.5-095` in `tests/fixtures/regression/tcgdex-market/`.
  - The case and its fixture were moved from the contract tests, not copied. No `src/` change.
  - The test covers the parse and the whole run: one priced and one unlisted card end `SUCCEEDED` with 0 failed units.
  - With the old rule put back, it fails with `INVALID_PAYLOAD`, `pricing: value_error`, the error of the live run. The Executor and the `reviewer` each checked this.
- **Review:** `reviewer`, OK with two minor findings. One was this addendum. The other, a contract-test docstring that does not mention the `null` case, was left as is.
- **Gates** on `997b8d7`, from `gates-report` check-run [152438086776](https://github.com/KastaTM/card-market-tracker/runs/152438086776): 8/8 PASS. 1213 tests passed; coverage 95.01 % (baseline 93.96 %; catalog 98.70 %, normalization 94.72 %, observations 100.00 %).
- **ACs touched:** AC-09 and AC-10 stay MET. Every other AC is as in the closing-evidence addendum.
- **Supersedes in the sections above:** the Tests table. Regression is now 5 (1 added in P02) and contract is 111; the total is unchanged at 1213.

```
Proposed status:  READY_FOR_ACCEPTANCE
```

READY_FOR_ORCHESTRATOR_REVIEW
