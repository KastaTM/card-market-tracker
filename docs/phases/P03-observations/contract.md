# P03 — Observations & history · Phase Contract

| | |
|---|---|
| Status | PROPOSED. Approved when the Owner approves and merges the PR that adds this file. No increment starts before that. |
| Drafted | 2026-12-15 by Orchestrator |
| Source | `docs/context.md` §12 (P3 row), §5.1, §5.5, §6.2–§6.4, §6.7, §8, §13, §15 (Q5, R2); P02 decision, retro and report; `docs/data-contracts/market-tcgdex-market-v1.md` "Open points for P3"; ADR-0007 follow-up |
| Baseline | `main` `49d2250` plus PR #60 (who reviews and who merges) |

```
PHASE CONTRACT
Phase ID / Name:  P03 — Observations & history
```

## Objective
CMT stores its own market-price history safely: one documented snapshot strategy, anomaly flags, a read layer to query it, verified backups with a tested restore, and a daily collection that runs unattended on the Owner's PC until a Raspberry Pi exists.

## In scope
1. Context §12 P3 row: observation store, snapshot strategy ADR, data-quality checks (`ANOMALOUS_INPUT`), historical queries, backups. The "running on the Pi" part changes with PSC-09.
2. The four "Open points for P3" of the market data contract: snapshot key, `language_agnostic`, candidate history, `Money` in minor units.
3. What must be true before the market schedule is enabled: watchlist, cadence, TD-019, and one unknown set no longer failing a whole multi-set run (PR #55 review, finding 1).
4. Two ADRs owed from P02: catalog attribute updates (PR #50 review) and the runtime rules that amend ADR-0005 and ADR-0006.
5. Debt whose horizon is P3: TD-006, TD-008, TD-011, TD-017, TD-019; also TD-012 and TD-016 (horizon "P02 retro").
6. P02 retro items 2, 3 and 5 (PSC-11). Item 1 is PR #60; item 4 is the model profile below.

## Out of scope
- Retail stores, listing states, change events, effective cost (P4). Discovery (P5). Alerts and Telegram (P6): failed backups, anomalies and source health are log events and metrics only. Averages, highs, lows, volatility (P9).
- FastAPI or any HTTP surface. The read layer is a Python interface plus the CLI (§6.2).
- The Cardmarket price guide (OD-07 part 2). No automated request of any kind to the Cardmarket files until the Owner clears their terms.
- Buying, installing or hardening a Raspberry Pi, and every check on real Pi hardware (PSC-09).
- **Storing raw payloads.** ADR-0008 decides the retention rule; building it waits for P4, where HTML sources need it. Registered as debt.
- A second backup copy on another device (OD-16).
- Sealed market prices: no source offers them today.
- Any edit to `docs/context.md` or `AGENTS.md`.

## Dependencies
- P02 PHASE CLOSED 2026-12-15, tag `phase-02` on `4ec6bc7` (met).
- ADR-0002, 0003, 0004, 0005, 0006, 0007: Accepted.
- PR #60 merged before INC-03-01 starts: it sets who reviews and who merges.

## Owner decisions
| ID | Decision | State | Needed before |
|---|---|---|---|
| OD-11 | Accept ADR-0008 (snapshots, language-agnostic prices, candidate history, retention, anomaly rule and its thresholds) | open, on the INC-03-02 PR | INC-03-04 |
| OD-12 | Accept ADR-0009 (catalog attribute updates and row timestamps) | open, on the INC-03-03 PR | INC-03-08, INC-03-09 (same PR as OD-13) |
| OD-13 | Accept ADR-0010 (host-level blocking, once-a-day and resume rules, maintenance jobs, clarifications) | open, on the INC-03-03 PR | INC-03-08, INC-03-09 |
| OD-14 | Watchlist and cadence | **Decided 2026-12-15:** `me06`, `me05`, `me04`, `30th`, `sv08.5`, `sv03.5` (931 cards, about 16 min at 1 request/s), daily at 13:15 UTC ± 15 min, enabled only after TD-019 is closed | — |
| OD-15 | Where CMT runs until a Pi exists | **Decided 2026-12-15:** the Owner's Windows PC, `cmt run` started at logon, installation and data folder separate from the development checkout. A day with the PC off all day is lost; a short interruption must not lose one (AC-09). | — |
| OD-16 | Second backup copy | **Decided 2026-12-15:** local copies only. The Owner accepts that a failure of that disk loses the whole history. Registered as debt, revisited when the Pi is set up. | — |

## Scope changes in this contract (approved with it)
The Owner chose each of these on 2026-12-15; approving the contract confirms the text.

- **PSC-09 — The Pi part of P3 is deferred.** The Owner has no Pi yet. P03 delivers the deployment package, backup and restore proven in CI on arm64 and on the PC. **Condition PI-1:** before the P04 contract is approved, either the Pi runs CMT with a scheduled backup and a restore drill recorded in the backup runbook, or the Owner explicitly extends the deferral. The P03 report lists PI-1 as open; it does not block acceptance of P03.
- **PSC-10 — Interim service on the Owner's PC** (OD-15). New work, not in context §12: INC-03-11 and O-1.
- **PSC-11 — Minimum process work.** In: P02 retro items 2, 3 and 5, TD-012, and the leftover lines on reviewing and merging in three skills. Moved to the opening of P04: PSC-02 (`cmt-data-contract`) and PSC-03 (`cmt-source-assessment`). Dropped: PSC-S1, PSC-S2, PSC-S4. PSC-05 stays open as TD-007.
- **`cmt-pi-ops` skill** (§14.1, "needed from P3"): deferred with PI-1.

## Architectural constraints
- Domain code (`observations/`) never imports `infrastructure` or `cli` (§6.2). Storage sits behind a repository interface; readers use the query interface, never tables.
- Money is stored as an `INTEGER` in minor units plus an ISO 4217 code, through `Money` (ADR-0003 storage forms). Never `REAL`, never `float`. Times are UTC in the ADR-0003 text form.
- Single writer (ADR-0002, ADR-0006): every write goes through the unit of work and the write lock. Readers open short transactions.
- Migrations only add tables, columns and indexes. Besides the store migration (INC-03-04), INC-03-08 and INC-03-09 may each add one if ADR-0010 says so. **A migration that needs a table rebuild stops the increment:** the ADR-0002 foreign-keys exception is still undecided. Example: `source_health.disabled_reason` has a closed `CHECK`, so a new reason there is a rebuild.
- Every stored price leads to its canonical products or to one candidate, as ADR-0008 fixes. Nothing is dropped silently or force-matched. If ADR-0008 recommends a new language-agnostic entity (ADR-0007 option C), that changes ADR-0003: stop and amend this contract first.
- A language-agnostic price is never readable as a language-specific one, and never counted twice (ADR-0007).
- An anomalous observation is stored and flagged, never discarded or corrected (§6.3).
- TCGdex pricing stays inside the OD-07 risk acceptance: watchlist only, each set **at most once a day**, at most 1 request/s, and a block is never worked around. CMT can enforce the daily limit only within one data folder, so people and agents keep it across folders: a live check uses watchlist sets only, never on a UTC day when the PC service or another check fetches them.
- A backup file gets its final name only after it is verified. No deletion happens before a newer verified backup exists. A restore never leaves the database without working backups.
- No new dependency. If one seems needed, stop and ask the Owner.

## Acceptance criteria
| AC | Criterion | Evidence |
|---|---|---|
| AC-01 | **Process (PSC-11, TD-012).** `cmt-increment-brief` and the `reviewer` checklist (`REVIEW.md`) require a `tests/regression/` case in the same PR for any bug found in a live run, and a check of the repo's Actions policy for any workflow-trigger change. `cmt-increment-brief`, `cmt-phase-contract` and `cmt-phase-review` agree with the `AGENTS.md` rules on who reviews and who merges. `cmt-phase-report` checks Owner actions and review comments before drafting, and derives its counts from its own tables. `lane-policy` fails a PR that lowers `coverage-baseline.json` below the base branch, and a PR that changes `[tool.coverage]` without `lane:A`. | Files; evals of the four skills in the PR body; `test_lane_policy_rejects_lower_coverage_baseline`, `test_lane_policy_coverage_config_needs_lane_a`, `test_lane_policy_workflow_never_checks_out_pr_code` still green |
| AC-02 | **ADR-0008** (every §13.10 field) fixes: the snapshot key, including printing/product, source, price type, `window_days` and the day, and which timestamp defines the day; what happens when a value changes within a day, and when it does not change between days; one stored series per language-agnostic price versus fan-out per product, settling the ADR-0007 revisit condition; history of a candidate that becomes `LINKED` or `REJECTED`; storage through `Money`; raw-payload retention; the anomaly rule (reference window, minimum history, thresholds, zero-history case, and how a real lasting price move stops being flagged); a size projection for one year of the OD-14 watchlist, with the 20 copies AC-08 keeps. Where it changes the ADR-0007 fan-out rule, it says that it amends ADR-0007, without editing it. `Accepted` after OD-11. | File; `test_adr_fields`; `test_p3_adrs_cover_contract_points`; Owner approval on the PR |
| AC-03 | **ADR-0009** records the rules already in force since INC-02-04: which attributes an authority may update (exhaustive list), a missing value never clears a stored one, the first language names a set, and what `updated_at` means. It amends ADR-0003 and ADR-0004 without editing them. **ADR-0010** fixes: a block or deferral on one source applies to every source on that host, and how it is released; how scheduled, catch-up and manual runs together respect "each set at most once a day"; how the sets still missing that day are resumed after a failed, aborted or interrupted run, with a limit on attempts (it amends the ADR-0006 "no retry" and "done" rules); where each of these states is stored without a table rebuild; maintenance jobs in the scheduler (backup) that are not sources; an explicit ADR-0005 exception for request-free sources (TD-016); the pending ADR-0005 and ADR-0006 clarifications from the PR #49 and #50 reviews. Both `Accepted` after OD-12 and OD-13. | Files; `test_adr_fields`; `test_p3_adrs_cover_contract_points`; Owner approval on the PR |
| AC-04 | **Observation store** per ADR-0008: one reversible migration with constraints that reject a duplicate snapshot key, an amount that is not a positive integer, an owner reference ADR-0008 does not allow, and an unknown price type; `language_agnostic` and the anomaly flag are persisted. The indexes of TD-008 are added. `EXPLAIN QUERY PLAN` shows an index, not a table scan, for the main history query. | `test_migrations_roundtrip`, `test_models_match_migrations`, `test_migrated_schema_sql_matches_models`; `test_snapshot_key_is_unique`, `test_snapshot_rejects_invalid_rows`, `test_history_query_uses_index` |
| AC-05 | **Persisting.** `cmt market fetch` stores what it normalizes, one transaction per card: a failure in one card stores nothing of it and keeps the others. A rerun on unchanged data adds no rows. Amounts survive a round trip exactly. A language-agnostic price is stored and read back as such. A candidate's history follows ADR-0008 when it is linked; a `REJECTED` candidate gets no new observation. `observations_created_total` counts stored rows. | `test_market_fetch_stores_snapshots`, `test_market_fetch_rerun_adds_no_rows`, `test_failed_card_stores_nothing`, `test_money_roundtrip_is_exact`, `test_language_agnostic_price_is_not_double_counted`, `test_candidate_history_after_link`, `test_rejected_candidate_gets_no_observation`; one live run of one watchlist set on a migrated copy of the development database, with its run log and row counts; the rerun is proven by replaying the payloads captured in that run, not by a second live run |
| AC-06 | **Anomaly check** per ADR-0008, a pure domain function: an 0.80 EUR observation against a market around 80 EUR is stored and flagged `ANOMALOUS_INPUT` with its reason; normal daily moves are not flagged; a product without enough history is not flagged; a lasting move stops being flagged; a flagged value never enters the reference used for later checks, except through that lasting-move rule. `anomalies_flagged_total` counts them. | `test_absurd_price_is_flagged_and_stored`, `test_normal_move_is_not_flagged`, `test_no_history_is_not_flagged`, `test_lasting_move_is_accepted`, `test_flagged_value_does_not_poison_reference`; tests written by `qa` |
| AC-07 | **Historical queries.** A query interface returns the series of a product by source, price type, window and date range, in time order, and the latest value with its age. Flagged observations are excluded by default and returned only on request. `uv run cmt history show --product <id>` prints JSON with amounts as decimal strings plus currency, UTC times and the `language_agnostic` mark; an unknown product exits ≠ 0. It only reads, so it works while the service runs. | `test_history_filters_and_order`, `test_history_excludes_anomalies_by_default`, `test_history_marks_language_agnostic`, `test_cli_history_show_json`, `test_cli_history_unknown_product`, `test_history_reads_while_writer_lock_is_held` |
| AC-08 | **Backups.** `uv run cmt backup create` uses the online backup API, verifies with `integrity_check` and with row counts of the history tables that do not shrink against the previous backup, then renames atomically. After a restore, the next backup succeeds: the restore resets that comparison explicitly, and the reset is logged. The scheduler runs it daily and catches up after downtime. Rotation keeps 7 daily, 4 weekly and 6 monthly copies and the last 3 pre-migration copies, and runs only after a verified backup. A failure deletes nothing and logs `backup.failed` at ERROR. `uv run cmt backup verify <file>` checks a copy. A restore following the runbook brings back every row. | `test_backup_is_verified_before_rename`, `test_backup_detects_shrunk_history`, `test_first_backup_after_restore_succeeds`, `test_rotation_keeps_7_4_6`, `test_failed_backup_deletes_nothing`, `test_interrupted_backup_is_ignored`, `test_backup_while_writing_is_consistent`, `test_backup_job_catches_up`, `test_restore_brings_back_every_row` |
| AC-09 | **Market schedule.** A 403 or a long `Retry-After` on either TCGdex source stops every source on that host (closes TD-019). One unknown or empty set in the watchlist is a counted failure and the other sets are still fetched. Within one data folder, no combination of scheduled, catch-up and manual runs fetches a completed set twice in one UTC day. A run that fails, is aborted or is interrupted is resumed the same day for the missing sets only, within the ADR-0010 limit. A manual fetch of one set does not mark the day as done for the others. `cmt market fetch` and `cmt catalog import` accept `--max-requests` and `--max-duration` (closes TD-017). The scheduler has the market job, and `config/sources.toml` enables it with the OD-14 watchlist and cadence. | `test_blocked_host_stops_every_source_on_it`, `test_deferred_host_defers_every_source_on_it`, `test_unknown_set_does_not_fail_other_sets`, `test_market_set_fetched_at_most_once_per_utc_day`, `test_interrupted_market_run_resumes_missing_sets`, `test_network_down_at_start_is_retried_within_limit`, `test_manual_set_does_not_mark_the_day_done`, `test_cli_budget_flags`, `test_market_schedule_matches_owner_decision`, `test_run_due_during_sleep_starts_on_wake` |
| AC-10 | **Pi package, proven without a Pi.** `docker-compose.yml` sets log rotation (closes TD-006) and bind mounts for data and backups with configurable host paths. The curated sealed files reach the import inside the image (closes TD-011). The CI arm64 smoke, with the read-only, non-root container, migrates a database, seeds sets and observations, imports the curated files and gets linked products (not only candidates), creates and verifies a backup, changes the data, restores, and compares row counts with those before the change. | `test_compose_rotates_logs`, `test_compose_bind_mounts`; CI `docker (linux/arm64)` log on the head SHA |
| AC-11 | **PC service (PSC-10).** `docs/runbooks/pc-service.md` and its scripts install, update, stop and remove an instance that is separate from the development checkout: own folder, own virtual environment from the lockfile at a tag or commit, own data folder, started at logon. Logs go to a file with size rotation. The service can be stopped cleanly on Windows, where a scheduled task gets no SIGTERM: a running fetch ends as aborted, not as interrupted. What happens at logoff and shutdown is documented. Nothing needs administrator rights and nothing listens on the network. **O-1 evidence:** snapshots stored on 3 different UTC days, at least 2 scheduled backups, and one restore drill on a copy, with the time it took. | `test_log_file_rotates`, `test_log_file_is_json`, `test_stop_request_stops_cleanly` (runs on Windows and Linux); runbook; O-1 output (commands and their real output) in the phase report |
| AC-12 | **Docs.** The market data contract closes its four open points; `docs/sources/tcgdex-market.md` carries the OD-14 cadence; ARCHITECTURE describes store, query layer, anomaly check, backups and host blocking; `backup-restore.md` has real commands for Docker and for the PC and keeps a banner that names PI-1; the threat-model rows planned for P3 are `implemented (P3)` or moved to PI-1, with links. Closed debt is removed: TD-006, 008, 011, 012, 016, 017, 019. New debt is registered: local-only backups (OD-16) and raw-payload retention. TD-018 gets a new horizon (P5). | Files; threat-model tests; `docs-layout` gate |

## Increment plan
Order = dependency order. Briefs in [`increments.md`](increments.md).

| ID | Title | Lane | Covers | Depends on |
|---|---|---|---|---|
| INC-03-01 | Process fixes and coverage-baseline check | A (CI, agent tooling) | AC-01 | PR #60 |
| INC-03-02 | ADR-0008 snapshots, retention and anomaly rule | A (ADR) | AC-02 | — |
| INC-03-03 | ADR-0009 catalog attributes + ADR-0010 runtime amendments | A (ADRs) | AC-03 | — |
| INC-03-04 | Observation store | A (schema) | AC-04 | INC-03-02, OD-11 |
| INC-03-05 | Persist market observations | A (identity, stored data) | AC-05, AC-12 (part) | INC-03-04 |
| INC-03-06 | `ANOMALOUS_INPUT` check | B | AC-06, AC-12 (part) | INC-03-05 |
| INC-03-07 | Historical queries and `cmt history` | B | AC-07, AC-12 (part) | INC-03-06 |
| INC-03-08 | Backups: create, verify, rotate, schedule, restore | A (deletes files, guards the main asset) | AC-08, AC-12 (part) | INC-03-03, INC-03-04, OD-13 |
| INC-03-09 | Host blocking and market schedule | A (network behaviour) | AC-09, AC-12 (part) | INC-03-03, INC-03-06, OD-13 |
| INC-03-10 | Pi deployment package | A (Docker, CI) | AC-10, AC-12 (part) | INC-03-08 |
| INC-03-11 | PC service: scripts, log file, runbook | A (unattended service) | AC-11, AC-12 (part) | INC-03-07, INC-03-08, INC-03-09 |
| O-1 | Owner: install on the PC, let it run, restore drill | Owner action | AC-11 (evidence) | INC-03-11 |

- Eleven increments, above the 3–8 guide. Three come from the Owner's choices (INC-03-01, -10 and -11). If the Owner prefers a smaller phase, INC-03-10 can move to PI-1.
- INC-03-01, -02 and -03 do not depend on each other. One Executor session still does them one at a time.
- History starts accumulating with O-1. INC-03-10 does not block it, so the Executor does INC-03-11 first if both are ready.

## Spikes
None. The open design questions are settled in ADR-0008 and ADR-0010 from facts already measured.

**Input for ADR-0008:** the live run of `sv06.5` on 2026-12-14 gave 894 prices and 1,776 observations for 99 cards, about 9 prices and 18 fanned-out observations per card. For the 931 cards of OD-14 that is an estimate of 8,400 prices or 16,700 observations a day, so about 3 or 6 million rows a year.

## Required tests
- **Unit:** anomaly rule, snapshot key and day, money round trip, rotation (fixed clock), coverage-baseline rule, log rotation.
- **Integration:** store and queries on a migrated database; `cmt market fetch`, `cmt history`, `cmt backup` as subprocesses; backup during writes; restore; scheduler jobs with a fake clock; host blocking with a fake server.
- **Contract:** the market contract tests stay green. If persistence needs a contract change, it is a revision of V1 or a V2 per its "Compatibility" section.
- **Regression:** every bug found in a live run leaves a fixture and a test in `tests/regression/` **in the same PR** (missed in P01 and in P02).
- AC-critical logic (anomaly rule, snapshot key, candidate history, rotation): tests written or reviewed by `qa`, not by the author.
- No test touches the network.

## Observability expectations
`observations_created_total` and `anomalies_flagged_total` become real. Run logs carry stored, unchanged and flagged counts. Backup events: `backup.created` (file, size, duration, row counts), `backup.failed`, `backup.rotated` (files removed). Host blocking logs which sources it stopped. All of them are system events, never market events.

## Security considerations
Threat-model rows (`docs/threat-model/THREAT_MODEL.md`):
- **Database / history:** scheduled backups, rotation, tested restore and `ANOMALOUS_INPUT` move to implemented. The residual risk drops from high to **medium**: all copies are on one disk (OD-16). "Database on a USB SSD" moves to PI-1, and so does the rest of the clock row (refusing to write until NTP has synced): the PC has a battery-backed clock and `cmt run` already waits when the clock is behind.
- **External responses:** a block on a host is honoured by every source on it. A poisoned price is flagged and never corrected.
- **Endpoints:** the PC service opens no port, needs no administrator rights and stores no secret. VPN and host hardening move to PI-1.
- **Agent tooling / CI:** `lane-policy` gains one more read-only API call under `pull_request_target`; it still never checks out or runs PR code.
- `sec` reviews INC-03-01, -08, -09, -10 and -11.

## Mandatory quality gates (§13.9)
| Gate | P3 rule |
|---|---|
| Functional acceptance | Every AC met with evidence |
| Formatting / lint · Types | Required · `mypy --strict src/` |
| Tests | Unit, integration, contract, regression |
| Coverage | ≥ 80 % overall; ≥ 90 % for `catalog/`, `normalization/`, `observations/`; never below `coverage-baseline.json` |
| Security | Audit and secret scan; threat model updated (AC-12) |
| Architecture / DB | `reviewer` on every increment; `arq` on the ADRs, INC-03-04 and INC-03-05; migration reversible |
| Docs | Every increment |
| Docker | Both architectures; arm64 smoke extended by INC-03-10 |
| CI | Green on the PR head SHA, `lane-policy` included |

No gate is N/A for the phase. `docker` is N/A in local runs because the PC has no Docker; CI runs it.

## Deliverables
- **Code:** the store migration (plus the additive ones ADR-0010 asks for), observation repository and query interface, anomaly rule, `cmt history`, `cmt backup`, market job, host-level blocking, budget flags, log file, PC service scripts, Docker and CI changes, `lane-policy` rule.
- **Docs:** ADR-0008, ADR-0009, ADR-0010, `docs/runbooks/pc-service.md`, updated backup and scheduler runbooks, market data contract, ARCHITECTURE, threat model, TECHNICAL_DEBT, skills, `docs/phases/P03-observations/{report,decision,retro}.md`.

## Model profile
Deviation from §13.8, Owner 2026-12-15 (P02 retro item 4): **Claude Opus 5.5 · high for every increment and every subagent.** Claude Haiku 5.5 may do purely mechanical work (fixture sanitizing, docs sync). The agent files keep their context §13.1 models (`qa` and `sre` are Sonnet there, and a test checks it); the Executor overrides the model when it starts them.

Stop and ask the Owner, instead of escalating to another model, when:
- a gate fails twice for the same reason;
- a migration would need a table rebuild;
- ADR-0008 does not answer a question about the snapshot key or candidate history;
- TCGdex answers 403 or 429 in a live run;
- a live payload differs from the data contract.

## Deferred, with reason
| Item | Where it goes |
|---|---|
| Pi deployment, USB SSD, host hardening, VPN, power-cut test, NTP check before writing, `cmt-pi-ops` | PI-1, before the P04 contract (PSC-09) |
| PSC-02, PSC-03 | Opening of P04, when there are stores to assess |
| PSC-05 / TD-007 | Reviewed, unchanged; next phase retro |
| TD-003 (secret scan command line) | Repo at 257 files; its horizon is 500 |
| TD-014 (URLs in error messages) | No keyed source in P03; before the first one |
| TD-018 (delta sees only `cardCount`) | P5; until then a manual full import when a stale card is found |
| ADR-0002 foreign-keys exception | Not needed: no table rebuild in P03 |
| OD-07 part 2, GitHub 2FA, English sealed region | Waiting on the Owner; no P03 increment needs them |

## Ready check
Every Appendix A field is filled. The phase has 11 increments and one Owner action; each increment has a lane and a brief, and every AC maps to an increment and to a type of evidence. INC-03-01, -02 and -03 are ready once this contract is approved and PR #60 is merged.
