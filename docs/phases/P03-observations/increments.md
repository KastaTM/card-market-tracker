# P03 — Observations & history · Increment briefs

Contract: [`contract.md`](contract.md). Template: context Appendix E.

**Every increment:** test-first; `reviewer` before the PR, plus the reviewers the brief names; exactly one `lane:` label; Increment Report (Appendix F) as PR body; STATUS row updated in the same PR; then Executor workflow step 7 (Lane A review, Owner's merge OK, next ready increment or stop).

**Done when, for all:** gates PASS and every required check green on the head SHA · reviews resolved · STATUS updated · Owner's OK for that PR, given in chat. Lane A also needs the `Orchestrator review: <head SHA> ACCEPTED` comment and its label. A brief adds only what goes beyond this.

**Executor prompt** (the same for every increment; change the ID, title and lane):

```
Increment: INC-03-XX — <title> · Lane <A|B>
Read: AGENTS.md, docs/STATUS.md, docs/phases/P03-observations/increments.md (#INC-03-XX), contract.md
Model: Claude Opus 5.5 · high
Notes: —
Finish with the Increment Report (context Appendix F), then follow Executor workflow step 7. Merge only after the Owner's OK for that PR, given in chat.
```

---

## INC-03-01

```
INC-03-01 — Process fixes and coverage-baseline check     Lane: A (CI, agent tooling)
Covers: AC-01      Depends on: PR #60
```
**Change:**
- `.claude/skills/cmt-increment-brief/SKILL.md`: the executor prompt ends "Merge only after the Owner's OK for that PR, given in chat"; a live-run bug gets its `tests/regression/` case in the same PR; a workflow-trigger change is checked against the repo's Actions policy before it merges (P02: `pull_request_target` ended in `startup_failure` on PR #52).
- `.claude/skills/cmt-phase-contract/SKILL.md` ("open a PR for the Owner to merge") and `.claude/skills/cmt-phase-review/SKILL.md` ("ask first" before posting the verdict): align both with `AGENTS.md` "Who reviews" and Executor workflow step 7. Wording only (PR #60 review, L-5; Owner 2026-12-15).
- `REVIEW.md`: the regression-case and workflow-trigger points of the first item, as checklist items.
- `.claude/skills/cmt-phase-report/SKILL.md`: before drafting, check every Owner action and every Lane A review comment; compute counts from the report's own tables.
- `scripts/lane_policy.py`: through the GitHub API, read `coverage-baseline.json` and `pyproject.toml` at the PR head and at the base. Fail if `overall_percent` drops, or if `[tool.coverage]` changes without `lane:A`. The content is parsed as data and never executed; an unreadable or malformed file fails closed. This runs inside the existing required check, so no repository setting changes.
- `TECHNICAL_DEBT.md`: close TD-012. Threat model: `lane-policy` row.

**Tests:** `test_lane_policy_rejects_lower_coverage_baseline` (lower fails, equal and higher pass), `test_lane_policy_coverage_config_needs_lane_a`, `test_lane_policy_malformed_baseline_fails_closed`. Rerun the evals of the four skills.
**Review:** `reviewer` + `sec`.
**Out of scope:** new skills (PSC-02, PSC-03); workflow triggers or permissions; `AGENTS.md`.
**Note:** a session that shares its folder with another one may be blocked from writing `.claude/`. Run this increment in a session that owns its folder; do not work around the block.

---

## INC-03-02

```
INC-03-02 — ADR-0008 snapshots, retention and anomaly rule     Lane: A (ADR)
Covers: AC-02      Depends on: —
```
**Change:** `docs/adr/0008-observation-storage.md` from the template, drafted with `arq`, with every point of AC-02. It compares at least:
- one stored series per language-agnostic price, resolved to each language's product when read, against one row per product (today's fan-out), and against ADR-0007 option C (choosing it stops the increment: contract, architectural constraints);
- the day of the snapshot taken from `observed_at` against the day of `fetched_at`, including a fetch that runs the morning after a missed day;
- moving a candidate's history to the product when it links, against resolving it at read time through `linked_product_id`;
- writing one row a day against writing only on change with a "last seen" date, with how a gap (no fetch) is told apart from an unchanged price.

It states a size projection (bytes per row measured on a scratch SQLite file) for one year of the OD-14 watchlist, and for the 20 backup copies of AC-08. It registers the raw-payload retention debt in `TECHNICAL_DEBT.md`. The anomaly thresholds come with worked examples, including 80 → 0.80 EUR, a cheap card moving from 0.02 to 0.10 EUR, and a real lasting doubling.

`Proposed`; the flip to `Accepted` is the last edit, after the Owner's OD-11.
**Tests:** `test_adr_fields`; `test_p3_adrs_cover_contract_points` with the ADR-0008 points.
**Review:** `reviewer` + `arq` (a different instance from the one that helped draft).
**Out of scope:** code, migrations, retail listings beyond a note on how they will fit (P4).
**Done when, also:** OD-11 recorded on the PR.

---

## INC-03-03

```
INC-03-03 — ADR-0009 catalog attributes + ADR-0010 runtime amendments     Lane: A (ADRs)
Covers: AC-03      Depends on: —
```
**Change:**
- `docs/adr/0009-catalog-attribute-updates.md`: records the rules already on `main` (INC-02-04 and its Owner decisions of 2026-12-12). No new behaviour. Source: the review comment on PR #50, follow-up 1.
- `docs/adr/0010-runtime-amendments.md`: decides the AC-03 points. For "once a day": the OD-07 risk acceptance allows each set to be queried once a day, while a PC that was off at 13:15 UTC runs a catch-up in the morning and the normal run the same day. The ADR says which run wins, how a manual `--set` counts, and what a partly fetched set means. For interruptions: at logon the network may not be up yet, and a shutdown can cut a run short; the ADR says how the missing sets are resumed the same day, how many times, and how often. Today `_done()` in `scheduler.py` looks at one `last_started_at` per source, so a manual `--set` after the due time marks the whole day as done. For each state (host block, sets fetched today, last backup) it names where it is stored without a table rebuild. For backups: a job inside `cmt run` against an operating-system scheduler, on the Pi and on Windows; the time of day relative to the market run; catch-up.
- `TECHNICAL_DEBT.md`: close TD-016 through the ADR-0010 exception, once accepted.

Both `Proposed`; the flip to `Accepted` is the last edit, after OD-12 and OD-13.
**Tests:** `test_adr_fields`; `test_p3_adrs_cover_contract_points` extended.
**Review:** `reviewer` + `arq`.
**Out of scope:** code; editing Accepted ADRs; the ADR-0002 foreign-keys exception.
**Done when, also:** OD-12 and OD-13 recorded on the PR.

---

## INC-03-04

```
INC-03-04 — Observation store     Lane: A (schema)
Covers: AC-04      Depends on: INC-03-02, OD-11
```
**Change:** per ADR-0008: migration `0007` (new tables, plus the TD-008 indexes with `CREATE INDEX`), models in `infrastructure/db/models.py`, an observation repository interface in `observations/` and its SQL implementation in `infrastructure/db/`, reachable from the unit of work. Domain type for a stored observation, with `Money`. Close TD-008.
**Tests:** the AC-04 names. `test_snapshot_rejects_invalid_rows` covers a `REAL` amount, zero, a negative amount, a missing currency, every owner reference ADR-0008 forbids, an unknown price type, and an unknown product. The migration test starts from a database with data at `0006`.
**Review:** `reviewer` + `arq`; constraint and key tests by `qa`.
**Out of scope:** writing from `cmt market fetch`; the anomaly rule (only its columns); any table rebuild.

---

## INC-03-05

```
INC-03-05 — Persist market observations     Lane: A (identity, stored data)
Covers: AC-05, AC-12 (part)      Depends on: INC-03-04
```
**Change:** `TcgdexMarketAdapter` writes each card's observations in the same transaction as its candidate changes, and keeps no list of them in memory. Candidate linking applies the ADR-0008 history rule. Run counts gain stored and unchanged; `observations_created_total` is wired. Update the market data contract (close the four open points), ARCHITECTURE, and the code comments that say "never stored".
**Tests:** the AC-05 names; mapping and candidate-history tests by `qa`.
**Live check:** `cmt market fetch --set me04` (122 cards), **once**, on a copy of the development database migrated to head (an empty one would only produce `SET_NOT_FOUND` candidates). Capture the payloads and replay them against a fake server for the rerun and the changed-price cases. Paste the run log and the row counts. Never repeat the live run on the same UTC day.
**Review:** `reviewer` + `arq`.
**Out of scope:** the schedule; anomaly flags; changing what is fetched.

---

## INC-03-06

```
INC-03-06 — ANOMALOUS_INPUT check     Lane: B
Covers: AC-06, AC-12 (part)      Depends on: INC-03-05
```
**Change:** a pure function in `observations/` that takes an observation and its recent history and returns a verdict with a reason, per ADR-0008. The market adapter calls it before storing. Flag and reason are stored; `anomalies_flagged_total` is wired; the run log counts them. Threat-model row to implemented.
**Tests:** the AC-06 names, written by `qa` from ADR-0008 before the implementation, with a property-style check that the verdict never changes the amount.
**Review:** `reviewer`.
**Out of scope:** signals, alerts, price confidence scores; changing a threshold without amending the ADR.

---

## INC-03-07

```
INC-03-07 — Historical queries and cmt history     Lane: B
Covers: AC-07, AC-12 (part)      Depends on: INC-03-06
```
**Change:** a query interface in `observations/` with its SQL implementation in `infrastructure/db/`, and `cmt history show --product <id> [--price-type …] [--window …] [--from …] [--to …] [--include-anomalies]`. JSON on stdout. ARCHITECTURE: the read layer is the only way in for future clients (§6.2).
**Tests:** the AC-07 names.
**Review:** `reviewer`.
**Out of scope:** averages, changes, highs and lows (P9); product search by name; CSV export; HTTP.

---

## INC-03-08

```
INC-03-08 — Backups: create, verify, rotate, schedule, restore     Lane: A (deletes files, guards the main asset)
Covers: AC-08, AC-12 (part)      Depends on: INC-03-03, INC-03-04, OD-13
```
**Change:** reuse `backup_database` from `infrastructure/db/migrate.py` in a new `infrastructure/db/backup.py`: verification with row counts, rotation, and `cmt backup create|verify`. The backup folder is a setting, by default `<data dir>/backups`. A scheduler maintenance job per ADR-0010, with its time in `config/sources.toml`. `docs/runbooks/backup-restore.md`: real commands for Docker and for the PC, restore steps that quarantine the current files first, and a banner naming PI-1 instead of "DRAFT".

**After a restore**, the live database has fewer rows than the newest backup, so a plain "never shrinks" check would reject every new backup and stop rotation just after an incident. Define the explicit, logged reset and make it a step of the restore.
**Tests:** the AC-08 names, with a fixed clock; rotation tests by `qa`, including a month boundary, a missing Sunday, and files that do not match the name pattern, which are never deleted.
**Review:** `reviewer` + `sec`.
**Out of scope:** a second copy on another device (OD-16: register the debt here); encryption; alerts (P6); an automated restore command.

---

## INC-03-09

```
INC-03-09 — Host blocking and market schedule     Lane: A (network behaviour)
Covers: AC-09, AC-12 (part)      Depends on: INC-03-03, INC-03-06, OD-13
```
**Change:** host-level block and deferral per ADR-0010 (close TD-019). Resume of the missing sets per ADR-0010. `_cards_of` runs inside its own unit, so one bad set does not end the run. The once-a-day guard. The `tcgdex-market` job in `cli/run.py`. `config/sources.toml`: watchlist `["me06", "me05", "me04", "30th", "sv08.5", "sv03.5"]`, schedule `enabled = true` at 13:15 ± 900 s; raise the 1,800 s time budget only if the live run shows it is needed. `--max-requests` and `--max-duration` (close TD-017). `docs/sources/tcgdex-market.md` and the scheduler runbook. `TECHNICAL_DEBT.md`: TD-018 horizon to P5.
**Tests:** the AC-09 names; `test_market_schedule_disabled_by_default` is replaced by `test_market_schedule_matches_owner_decision`. Host, once-a-day and resume tests by `qa`.
**Live check:** one full run of the watchlist (about 940 requests) on a migrated copy of the development database, on a UTC day with no other market fetch, with duration, counts and flagged observations in the PR body. Stop at the first 403 or 429 and ask the Owner.
**Review:** `reviewer` + `sec`.
**Out of scope:** other sources or sets; a faster rate; any request to Cardmarket.

---

## INC-03-10

```
INC-03-10 — Pi deployment package     Lane: A (Docker, CI)
Covers: AC-10, AC-12 (part)      Depends on: INC-03-08
```
**Change:** `docker-compose.yml`: `logging` with `max-size` and `max-file` (close TD-006), bind mounts for `/data` and `/backups` from variables documented in `.env.example`. The `Dockerfile` ships the curated sealed files in a read-only path that the import reads (close TD-011); `.dockerignore` is an allow-list and must let them in. The CI arm64 smoke runs the AC-10 sequence. `cmt healthcheck` only checks the data folder and the curated import exits 0 even when it links nothing, so the smoke asserts on row counts. Threat model: the USB SSD, VPN, host-hardening and NTP rows move to PI-1. New `docs/runbooks/pi-deployment.md`: steps for the day the Pi exists, including moving the PC database to it.
**Tests:** the AC-10 names; the smoke log is the evidence.
**Review:** `reviewer` + `sec`; `sre` may implement.
**Out of scope:** real hardware, VPN, host hardening, publishing an image to a registry (all PI-1).

---

## INC-03-11

```
INC-03-11 — PC service: scripts, log file, runbook     Lane: A (unattended service)
Covers: AC-11, AC-12 (part)      Depends on: INC-03-07, INC-03-08, INC-03-09
```
**Change:**
- A stop request that works on Windows, for example a stop file that the scheduler loop checks, used by the stop and update scripts. `stop_on_signals` relies on SIGINT and SIGTERM, and ending a scheduled task kills the process.
- An optional log-file setting with size rotation, using the standard library; stderr stays the default.
- `scripts/windows/`: PowerShell scripts that install an instance at a given tag or commit into its own folder (default `C:\CMT`), with its own environment from the lockfile and its own data folder; copy the curated sealed files into that data folder; register a per-user task at logon, as a separate step; update (stop, back up, migrate, start); stop; and uninstall without touching data or backups.
- `docs/runbooks/pc-service.md`: install, first catalog import (about 12 h; or start from a copy of the development database and then import), daily check, update, restore drill, sleep and power settings, uninstall.

**Check first:** that a per-user logon task can be registered without administrator rights. If it cannot, stop and ask the Owner.
**Tests:** the AC-11 names; the scripts get a dry-run mode, and a test checks that they parse and never name the development data folder.
**Review:** `reviewer` + `sec`.
**Out of scope:** running the scripts on the Owner's PC. The Executor never registers the task: that is O-1. No Windows service, no administrator rights, no installer.

---

## O-1 (Owner action, not an Executor increment)

After INC-03-11 merges, the Owner follows `docs/runbooks/pc-service.md`:
1. Install the instance, migrate its database and run the first catalog import. The service is not running yet: it would hold the writer lock and the import would be refused.
2. Register the task at logon, start it and leave it running.
3. After snapshots exist for 3 different UTC days and 2 scheduled backups exist, do the restore drill on a copy and note the time it took.
4. Give the session that writes the phase report the output of `cmt sources status`, `cmt history show` for one product, `cmt backup verify` and the drill.

Until this is done, AC-11 is NOT MET and the phase cannot close.
