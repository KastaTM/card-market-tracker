# 0010 — Runtime amendments: host-level blocking, the daily market guard, resumed runs, maintenance jobs and clarifications

| | |
|---|---|
| Status | Accepted |
| Date | 2026-12-18 |

## Context
P03 enables the first unattended market collection. Before the market schedule can be switched on, the [P03 contract](../phases/P03-observations/contract.md) (AC-03, AC-09, OD-13) asks for one ADR that amends the runtime rules of [ADR-0005](0005-adapter-architecture.md) and [ADR-0006](0006-scheduling.md). INC-03-08, INC-03-09 and INC-03-11 build on it.

**Scope.** Sections 1–5, 7 and 8.1–8.3 answer AC-03 and the INC-03-03 brief.
- Section 6 (stopping the service on Windows) is decided here because AC-11 needs it: a fetch must end as aborted, and section 3 resumes it.
- Section 8.4 comes from the PR #63 review.

**What `main` does today** (checked in the code):
- **Health and deferral are per source.** `source_health` has one row per source. `next_allowed_at` is set only by a `Retry-After` too long to wait (`BudgetedClient`). `DISABLED` follows two consecutive `ACCESS_BLOCKED` runs of the same source (`health.py`).
- **Two sources share one host.** `tcgdex` and `tcgdex-market` both call `api.tcgdex.net` and share only the 1 request/s limiter (`HOST_LIMITER`). A 403 or a long `Retry-After` seen by one leaves the other calling the host. That is **TD-019**, and it conflicts with the risk acceptance's "never worked around".
- **"Done" means "started".** `_done()` in `scheduler.py` counts a due time as done when `last_started_at ≥ D − jitter`. That is one time per source, written by every run, manual ones included. So a manual `cmt market fetch --set me04` after 13:15 UTC marks the whole day done, and the other five watchlist sets are not fetched.
- **No retry.** A failed, interrupted or aborted run is never repeated before the next due time (ADR-0006 "No retry", "Interrupted runs", "Graceful shutdown"; ADR-0005 run lifecycle step 5).
- **Missed runs are caught up across days.** They collapse into one run 60 s after start-up, on any day.
- **Market progress is not persisted.** `TcgdexMarketAdapter` reads the sets in order, one card per unit with the `continue` policy. `items_seen` counts priced cards. `_cards_of` runs outside any unit, so one unknown set ends the whole run.
- **Stopping needs a signal.** `stop_on_signals` handles SIGINT and SIGTERM only.
- **`curated-sealed` is outside the framework.** It runs without the `Runner` (TD-016).

**Limits the decision must respect:**
- **OD-07 risk acceptance** ([`tcgdex-market.md`](../sources/tcgdex-market.md)): watchlist only, each set at most once a day, at most 1 request/s, and a block is never worked around. CMT can enforce the daily limit only within one data folder (contract, architectural constraints).
- **OD-14:** 6 sets, 931 cards, daily at 13:15 UTC ± 15 min. A run takes about 16 min. Its scheduled budget is 1,200 requests and 1,800 s (`config/sources.toml`).
- **Price days:** TCGdex refreshes Cardmarket prices around 12:30 UTC. [ADR-0008](0008-observation-storage.md) stores each price under the UTC day of its `observed_at`, whenever it is fetched, and refuses an `observed_at` more than 10 minutes after `fetched_at`.
- **OD-15:** the service is `cmt run` on the Owner's Windows PC, started at logon.
  - The network may not be up at logon.
  - A shutdown or logoff can cut a run short.
  - A scheduled task gets no SIGTERM: ending it kills the process (AC-11).
  - A day with the PC off all day is lost; a short interruption must not lose one (AC-09).
- **Clock:** ADR-0006 waits at most 15 minutes for a clock that looks behind, then logs `scheduler.clock_check_expired` and goes on.
- **AC-08:** a daily backup, with catch-up after downtime. It is the first scheduled job that is not a source.
- **No table rebuild** (contract). `source_health.disabled_reason` has a closed `CHECK` (`ACCESS_BLOCKED`, `OWNER`), so a new reason there is a rebuild. `source_unit_state` (migration `0006`) already exists. INC-03-08 or INC-03-09 may each add one additive migration if this ADR asks for it.

**Pending clarifications:**
- [PR #49](https://github.com/KastaTM/card-market-tracker/pull/49) review, ruling 2: `next_allowed_at` after a deferred run that ends `SUCCEEDED`.
- [PR #50](https://github.com/KastaTM/card-market-tracker/pull/50) review, follow-ups 4 and 5: ADR-0006's "a CLI command exits 2", and the failed-run log `counts: {}` (`arq` L2).
- [PR #63](https://github.com/KastaTM/card-market-tracker/pull/63) review, minor finding: ADR-0008 §6 calls a currency or VAT mismatch `INVALID_PAYLOAD`, while ADR-0005 maps a currency change to `SCHEMA_CHANGED`.

## Decision
Eight rules, each written for the recommended options of the OD-13 section. Sections 1–3 change behaviour; section 4 says where their state lives and what a restore does to it; sections 5–7 add the backup job, the Windows stop and the request-free exception; section 8 settles the clarifications.

### 1. Host-level block and deferral (closes TD-019)
**Host of a source.** The host of its `HttpPolicy.base_url`: `api.tcgdex.net` for both TCGdex sources. INC-03-09 keeps a source-to-host table next to the policies, and a test checks that it matches them. A request-free source (section 7) has no host.

**Host state, derived from existing rows:**
- **blocked** while any source on the host is `DISABLED` with `disabled_reason = ACCESS_BLOCKED`. An `OWNER` disable blocks only its own source;
- **deferred** until the latest `next_allowed_at` in the future among the sources on the host.

**What sets it:**
- **A long `Retry-After`** sets `next_allowed_at` on the source that received it (ADR-0005, unchanged).
- **New: one 401 or 403.** A run that ends `ACCESS_BLOCKED` also sets its source's `next_allowed_at` to the end of the run + 24 h. One refusal therefore stops every source on the host for 24 hours.
- **New: two refusals on the host.** A run that ends `ACCESS_BLOCKED` disables its source (`ACCESS_BLOCKED`, `SOURCE_DISABLED`) when, before it, some source on the same host (itself included) has `last_failure_category = ACCESS_BLOCKED` with a `last_failure_at` later than every `last_success_at` on the host.
  - This is ADR-0005's "2 consecutive", counted on the host. A success of any source on the host in between resets it, as a success of the same source does today.
  - `cmt sources enable` does not reset it: if the first run after it is refused again, the source is disabled at once. That is stricter than ADR-0005, where `enable` resets the count, and it is intended. As in ADR-0005, a later failure of the refused source with another category does reset it, because the refusals are then not consecutive.
  - It reads only columns that already exist. The disabled source then blocks the host.

**The persisted gate.**
- Every run checks it before any request, in the same transaction as its start, and before the scheduler counts an attempt in `schedule_state` (section 4).
- A blocked host acts like the source's own `DISABLED` gate, and a deferred host like its own deferral gate: no client is built and no request is made. Health and metrics are unchanged (no `collector_runs_total`, no failure counter).
- The outcome is `FAILED` with `ACCESS_BLOCKED` (blocked) or `RATE_LIMITED` (deferred), and the CLI exits 1.
- The log is `collector.run.host_blocked` or `collector.run.deferred`, with `host` and `blocked_by` (the source whose row holds the block).

**Runs in flight (the in-process flag).**
- When a client receives a 401 or 403, or decides a deferral, it marks the host on the shared per-host limiter.
- The flag carries its release time: the end of the deferral, or the time of the 403 + 24 h.
- While `now` is before that time, any other run on that host stops before its next request.
- The stopped sibling is logged `FAILED` / `RATE_LIMITED` with `blocked_by`, and the CLI exits 1. Its health gets what the gate would leave, plus the end of the run: only `last_finished_at` is written, as for an aborted run, so the run does not show as interrupted. There is no failure counter, and it never counts as a refusal.
- **Only the persisted gate decides whether a run starts,** so a restart sees exactly what was stored. Once started, every run checks the flag before each request, its first one included. A run that starts between a refusal and its health write, or after that write failed, therefore makes no request.
- The in-process flag covers every concurrent case: a manual writer cannot run beside `cmt run`, because of the writer lock (ADR-0006).

**What the scheduler does** (OD-13 point 6, option (a)):
- A long `Retry-After` (`RATE_LIMITED`) or an `ACCESS_BLOCKED` ends the affected job's period. It is not resumed (section 3), and its sets wait for the next due time.
- A job's next due time that falls while its host is deferred is planned at the release time. That applies to the affected job and to the other jobs on the host, and it is the only use of the release time. For the market, the period rule of section 2 wins: if the release falls after that day's latest start, the day is a gap and the job waits for the next day's planned time.
- At each due time the scheduler checks a blocked host, and logs `schedule.host_blocked`.

**Release:**
- **Deferral:** automatic when `next_allowed_at` passes. Or `cmt sources enable <id>` for any source on the host, which now clears `next_allowed_at` on **every** source of that host. That is the Owner's explicit release.
- **Block:** only `cmt sources enable <the disabled source>`, never automatically ([context §10](../context.md#10-source-policy)).
- `cmt sources enable` takes the writer lock, so on the PC the service is stopped first (runbook, INC-03-11).

**Visible:** `cmt sources status` adds the derived fields `host` and `host_blocked_by` to each source. No column is added.

### 2. Each set at most once a day: the daily market guard
**Reading of OD-07** (OD-13 point 7, option (a)).
- "Each set at most once a day" limits the **per-card price requests** of the market source.
- A set's listing (`/{lang}/sets/{id}`) carries no prices. It may be read on each attempt and each manual run that still needs the set: at most 4 attempts a day, one or two requests each.
- The guard counts only `tcgdex-market` requests. The catalog delta uses the same card endpoints under the rules of [`tcgdex.md`](../sources/tcgdex.md), and is not limited by it.

**Rule.** The guard applies to market sources with a daily limit, today `tcgdex-market`; the adapter declares it, like its ADR-0005 skip rule.
- The **fetch day** is the UTC date on which a request is made.
- Within one data folder, the source answers for each card at most once per fetch day. A request that got no answer (see "Never" below) may be repeated, by the ADR-0005 retries or by a resume. The only exception is the residual below.
- On a day without interruptions, one run reads each listing once and each card once.

**Progress.** Rows in `source_unit_state` under source `tcgdex-market`:
- `card:<card id>` and `set:<set code>`, with `fingerprint` = the fetch day (`YYYY-MM-DD`) and `completed_at` = when;
- the adapter's skip rule: a card or set whose row holds today's date, **or tomorrow's** (the clock went back), is skipped without a request. A row dated later than tomorrow is ignored, as if absent, and logged `market.guard.future_mark` at WARNING, so a clock that ran more than a day ahead cannot silence a set for days. Below, "today's row" means a row dated today or tomorrow.

**A card is marked once the source has answered** (HTTP 200, or 404), whatever happens after:
- **Success:** the mark is written in the card's own transaction, together with its observations and candidate changes (INC-03-05).
- **Nothing to store** (no price, or a 404): in a short transaction of its own.
- **Processing fails after the answer** (a unit failure such as `INVALID_PAYLOAD` or `SCHEMA_CHANGED`, or a run-scoped one such as `STORAGE_ERROR` or `INTERNAL_ERROR`):
  1. the card's transaction rolls back;
  2. the mark is written in its own transaction;
  3. then the unit or the run ends with its category.

  Asking again the same day would get the same answer.
- **Never** when no answer came: a network error, a 5xx after retries, a 429, a 401 or 403, a spent budget or a stop.
- **Residual.** A kill or power cut between the answer and the mark's commit, or a mark that cannot be written because storage fails, can repeat at most one card per such attempt.

**When a set's row is written:**
- **Complete:** when every card its listing names has today's row.
- **Failed listing:** an unknown or empty set (`EMPTY_RESULT`), or another set's ID (`INVALID_PAYLOAD`). `_cards_of` runs inside its own unit `set:<code>`, so this is a counted unit failure and the other sets are still fetched (AC-09).

**Done and partly fetched.**
- A set is **done today** when its set row holds today's date, or tomorrow's; a later date is ignored with the same WARNING.
- A set is **partly fetched** when some of its cards have today's row and the set has none. A later run the same day reads its listing again and requests only the cards without today's row.

**Zero-items rule.** `items_seen` counts priced cards plus the cards the guard skipped. A resume whose remaining cards were all fetched already is therefore not `EMPTY_RESULT`. A run that requests cards and finds no price at all still is, as today (ADR-0005).

**Manual runs.** `cmt market fetch [--set <code>]` obeys the same guard.
- A done set is skipped without a request.
- If every requested set is done today, no run starts and nothing is written to health. The command prints `{"status": "skipped", …}` with the sets, logs `market.fetch.skipped` at INFO and exits 0.
- A manual `--set` marks only that set. It never makes the day done for the other sets, because the scheduler's done rule (section 3) reads set rows, not `last_started_at`.
- `--max-requests` and `--max-duration` (TD-017) only raise the budget. No flag bypasses the guard.

**Which run wins** (OD-13 point 1, option (a); point 8, option (a)).
- The market job's **period is the UTC day of its due time**.
- A scheduled attempt starts no earlier than that day's planned time. It starts no later than **23:30 UTC**: the end of the day minus the scheduled `max_duration_seconds` (1,800 s), so the latest start follows the budget.
- **First start:** on a first start too (no health row), the market follows the period rule. A start after the due time catches up the same day. ADR-0006 "First start" stays as it is for the catalog.
- **Started after the due time, same day, sets missing:** a catch-up, at start-up + 60 s + `[0, jitter]` (ADR-0006).
- **Started before the day's due time:** the job waits for it. The previous day's sets are not fetched, so that day is a gap.
- **Worked example**, ADR-0008's: the PC is off at 13:15 UTC on 2026-12-20 and starts at 07:05 UTC on 2026-12-21.
  - Nothing is fetched at 07:05.
  - The run at 13:15 ± 15 min stores 2026-12-21's prices.
  - 2026-12-20 is a gap.
- **A manual fetch before about 12:30 UTC** returns the previous day's prices, which ADR-0008 stores under that day. It spends the set's fetch day: the 13:15 run then skips the set, and today becomes the gap for it. The runbook says so. Fetching in the morning is how the Owner chooses, for one day, to fill yesterday instead of today.

**Edges:**
- **Midnight.** With the 23:30 latest start, a scheduled run ends before midnight, except for an overrun of at most one request deadline (ADR-0005). A card requested after 00:00 UTC still belongs to the new fetch day, and that day's run skips it.
- **Clock.**
  - After `scheduler.clock_check_expired`, no market attempt starts until the clock check passes again: the wall clock must be no earlier than the latest `source_health.updated_at`. A clock that is behind would otherwise date both the guard and the prices wrongly.
  - A clock running behind can also make a stored fetch day later than today; such a day counts as done only up to tomorrow (see Progress).
  - The block is logged `market.clock_blocked` at ERROR at every due time it skips. If a `source_health.updated_at` was written far in the future, it never clears by itself: the runbook (INC-03-09) says how to correct that row with the service stopped.
- **Restore.** A restore rolls the guard back (section 4).
- **Other data folders.** The guard does not see them: the development checkout and the PC instance each have their own. People keep the limit across folders (contract).

### 3. Resuming a run the same day (amends ADR-0006 "no retry" and "done")
**Jobs.** This applies to every scheduled job: the TCGdex catalog delta, the market job and the backup job (section 5).

**Period.** From the due time `D` minus jitter until the next period starts. For the market, it is `D`'s UTC day, with the 23:30 latest start (section 2).

**Attempts.**
- An attempt is a run the scheduler starts in the period, after the gate has passed: the first run, a catch-up or a resume. Manual CLI runs are not attempts.
- An attempt starts only while `attempts < 4`: the first and at most 3 resumes.

**Outcomes:**
| Outcome of the last attempt | Resumed? |
|---|---|
| `FAILED` with `NETWORK_ERROR`, `SOURCE_UNAVAILABLE`, `STORAGE_ERROR`, `INTERNAL_ERROR` (including `interrupted`) or `BUDGET_EXCEEDED` | yes |
| `ABORTED_SHUTDOWN` (a stop request, including the Windows stop of section 6) | yes |
| `SUCCEEDED` | no: done |
| `FAILED` with `RATE_LIMITED` or `ACCESS_BLOCKED`, including a sibling stopped by the host flag | no: the period closes (section 1, OD-13 point 6) |
| `FAILED` with `CONFIG_ERROR`, or with a unit-scoped category only (`INVALID_PAYLOAD`, `SCHEMA_CHANGED`, `EMPTY_RESULT`) | no: those cards are already marked (market), or would fail the same way (catalog, `stop` policy) |
| A gate (`SKIPPED_DISABLED`, a deferred or blocked host) | not an attempt |

A maintenance job states its own resumable reasons (section 5).

**Spacing.**
- The k-th resume (k = 1, 2, 3) starts at the end of the previous attempt + 10 × 3^(k−1) minutes (10, 30, 90), plus `U[0, 60 s]`.
- It never starts after the period's latest start. A period that ends with work missing is logged `schedule.period_lost` at WARNING, with the missing sets.
- **After a restart** (an interrupted or aborted attempt), the resume is planned like a missed run: start-up + 60 s + `[0, jitter]`, unless the job says otherwise (backup, section 5).
  - The attempt limit bounds a crash loop under `restart: unless-stopped` to 4 runs a day, where ADR-0006 allowed 1.
- **After sleep** (ADR-0006 "Waking"), a due or resume time that passed while the PC slept starts on wake, if its period has not ended. A run cut by sleep usually ends `NETWORK_ERROR` or `BUDGET_EXCEEDED`, so it is resumed.

**Done rule.** This replaces ADR-0006 "Done due times" and `_done()`. A period is done when either holds:
1. **The job's own completion check passes:**
   - market: every watchlist set is done today, as section 2 defines it (a set row with today's or tomorrow's date; a later date is ignored with the WARNING);
   - catalog delta: `last_success_at ≥ D − jitter`, so a manual import that succeeded counts, as it did before;
   - backup: a verified daily backup stamped at or after `D − jitter` (section 5).
2. **The period is closed:** `closed_at IS NOT NULL OR attempts >= 4` in `schedule_state` for that period.

**Unchanged from ADR-0005 and ADR-0006:**
- an interrupted run is still recorded `FAILED` / `INTERNAL_ERROR` (`interrupted`) at start-up;
- an aborted run still writes only `last_finished_at`;
- both are now resumed, within the limit;
- every attempt is a run for ADR-0005's health counters.

### 4. Where each state is stored, without a table rebuild
| State | Stored in | Why no rebuild | After a restore |
|---|---|---|---|
| Host blocked or deferred | Derived from the `source_health` rows of the host's sources: `state`, `disabled_reason`, `last_failure_category`, `last_failure_at`, `last_success_at`, `next_allowed_at`. Runs in flight: in-process flag with its release time | No new column. No new `disabled_reason` value, so its `CHECK` is unchanged | **Rolled back** (runbook rule below) |
| 403 cool-down | `source_health.next_allowed_at` of the refused source | Existing column | **Rolled back** |
| Cards and sets fetched today | `source_unit_state` (`tcgdex-market`, `card:<id>` / `set:<code>`, `fingerprint` = fetch day). One row per card, overwritten each day: about 940 rows for OD-14 | Existing table (`0006`) | **Rolled back** |
| Attempts and closed periods | New table `schedule_state`, one row per job | `CREATE TABLE` only | **Rolled back**: at worst up to 4 more attempts that day |
| Last backup | The backup folder: the newest file with the **daily** final name pattern, which only verified copies get (AC-08). `pre-migration-*` copies do not count | Not in the database | Kept |
| Shrink-check reset after a restore (AC-08) | A marker file in the backup folder, written by the restore step (INC-03-08 names it) | Not in the database | Kept |
| Stop request (section 6) | The file `cmt.stop` in the data folder | Not stored state | Not applicable |

**`schedule_state` columns:**
- `job_id TEXT PRIMARY KEY`: a source ID, or `maintenance.backup`. A dot cannot appear in a source ID, so the two never collide;
- `period_due_at TEXT NOT NULL` (`UtcDateTime`): the due time `D` of the period the count belongs to;
- `attempts INTEGER NOT NULL`, with `CHECK (typeof(attempts) = 'integer' AND attempts >= 0)`. The limit of 4 is not in the `CHECK`, so changing it needs no rebuild;
- `last_attempt_at TEXT NOT NULL` (`UtcDateTime`);
- `closed_at TEXT` (`UtcDateTime`, nullable): set when the period ends without another resume.

**Writes:**
- When an attempt starts, under the write lock and after the gate: a new period resets the row (`period_due_at = D`, `attempts = 1`, `closed_at = NULL`); otherwise `attempts + 1`.
- When the attempt ends: `closed_at` is set if the attempt is not resumable or was the 4th.
- An interrupted attempt was already counted when it started.

**Migration.** One additive migration creates `schedule_state`. INC-03-08 adds it. If INC-03-09 merges first, INC-03-09 adds it and INC-03-08 adds none. The table is not a history table: the backup row-count check (AC-08) ignores it.

**Restore rule** (OD-13 point 9, option (a); the restore runbook, INC-03-08). A restore brings back the backup's `source_health` and guard rows, so it can lift a block, a deferral or the day's guard. The Owner follows these steps:
1. **Before restoring**, run `cmt sources status` on the current database and keep its output. The current files are then quarantined, never deleted. If that database cannot be read, use the service log of the last 48 hours: `collector.run.failed` with `ACCESS_BLOCKED` or `RATE_LIMITED`, `system.SOURCE_DISABLED`, `schedule.host_blocked`, `schedule.deferred`, `collector.run.host_blocked` and `collector.run.deferred` for the host; `collector.run.started` for the market. Finding none of them does not prove that there is no block. Unless the log clearly settles it, treat the host as blocked in step 2 and the market as already run in step 3.
2. **After restoring, before starting the service:** if step 1 showed, or could not rule out, a source `DISABLED` with `ACCESS_BLOCKED` or a `next_allowed_at` in the future, run `cmt sources disable` for every source on that host. The Owner re-enables them later with `cmt sources enable`, as a deliberate decision.
3. **If the market ran that UTC day**, according to step 1:
   - make no manual market fetch that day;
   - start the service only after 00:00 UTC, or set the market schedule's `enabled = false` until then.

### 5. Maintenance jobs: the backup
**What a maintenance job is.**
- A scheduled job that is not a source: no adapter, no `Runner`, no `source_health` row, no budget, no request.
- It uses the scheduler's planning, period, done and resume rules (section 3), and runs in a worker slot.
- The overlap rule applies: never two runs of one job at once.
- `metrics_snapshot` stays a built-in that takes no slot (ADR-0006).

**Where it runs.** Inside `cmt run`, on the Pi (the container `CMD`) and on the PC (the logon task) alike (OD-13 point 4).

**Configuration.**
- `[maintenance.backup.schedule]` in `config/sources.toml`, with the fields of a source schedule. Only `cmt run` reads it.
- It ships as `kind = "daily"`, `at = "16:00"`, `jitter_seconds = 900`, `enabled = true`.
- The backup folder is an application setting (environment, like the data folder; INC-03-08, default `<data dir>/backups`), not a `sources.toml` value. So section 8.2 holds for `cmt backup`.

**Time of day: 16:00 UTC ± 15 min.**
- That is 2 h 45 min after the market due time, so each day's backup holds that day's prices; and 12 hours after the 04:00 catalog delta.
- No source is due then. A late market resume may still overlap. The online backup API copies a consistent snapshot while the writer works (INC-03-08 proves it with `test_backup_while_writing_is_consistent`).

**Catch-up on any day.**
- At start-up, if no verified daily backup is stamped at or after the latest due time minus jitter, one backup runs **15 min after start-up**. That includes a first start with no backup at all.
- This 15-minute delay replaces section 3's "start-up + 60 s" for this job, so the start-up market catch-up goes first.
- Missed days collapse into one (ADR-0006). A day can then hold two backups; rotation counts its tiers by UTC day (INC-03-08).

**The backup lock.**
- A lock file in the backup folder, the same OS lock as the writer lock, is taken by the scheduled job, by `cmt backup create`, by rotation, and by `cmt db upgrade` for its pre-migration copy.
- A second holder exits 1 with `STORAGE_ERROR`. A scheduled job that finds the lock held fails with reason `io`.
- `cmt backup create` and `cmt backup verify` never write the database, so they never take `cmt.writer.lock`. They work while the service runs.

**Temporary files.**
- A failed attempt deletes its own `.tmp` file, as `backup_database` does today.
- An orphan `.tmp` file, left by a process killed mid-copy, never gets the final name and is ignored by rotation (INC-03-08 test `test_interrupted_backup_is_ignored`). The next verified backup deletes it, under the backup lock.
- The online copy runs in one step and cannot be interrupted. If it outlives the shutdown grace period, the process exits as ADR-0006 says, and the next start-up catches up.

**Failure reporting.**
- `backup.failed` is logged at ERROR, with `error_category` and `reason`:
  - `STORAGE_ERROR` for I/O, disk full or a held lock (`io`), a failed `integrity_check` (`integrity_check`) or a shrunk history (`history_shrank`);
  - `INTERNAL_ERROR` for anything else.
- Nothing is deleted except the attempt's own `.tmp`, and rotation does not run.
- Only `io` and interrupted backups are resumed (section 3). A failed integrity check or a shrunk history closes the period, because retrying copies the same data and a person has to look.
- `backup.created` and `backup.rotated` follow the contract's observability list. P6 turns `backup.failed` into an alert.

### 6. Stopping the PC service on Windows
Decided here; INC-03-11 builds it.
- **The stop file.** `cmt run` treats `<data dir>/cmt.stop` as a stop request.
  - A watcher checks for it at least every 5 s, during the not-ready wait as well as while the scheduler runs.
  - It then sets the same stop event as SIGTERM, so a running fetch ends `ABORTED_SHUTDOWN` (ADR-0005) and is resumed (section 3).
  - The process deletes the file when it obeys it. The start script deletes any leftover before starting, so a stale file never stops a new instance.
- **The scripts.** The stop and update scripts create the file, then wait up to 60 s for the process to exit (grace 35 s + check 5 s + margin). Only then do they end the task. A run killed at that point shows as interrupted, and is resumed.
- **Logoff and shutdown** kill the process without notice. The run shows as interrupted at the next start-up and is resumed within the section 3 limits. The runbook (INC-03-11) says to run the stop script before a planned shutdown, and to stop the service before any write command, such as `cmt sources enable`.
- **Both operating systems.** The same file works on Linux, so `test_stop_request_stops_cleanly` runs on Windows and on Linux. SIGTERM keeps working on the Pi.
- **Security.** Anyone who can write the data folder can already stop the service or delete the database. Nothing listens on the network.

### 7. Exception to ADR-0005 for request-free sources (closes TD-016)
A source that makes no network request may run outside the adapter framework when **all** of these hold. It then has no `Runner`, no `source_health` row, no budget, no retries and no schedule.
1. It builds no `SourceClient` and sends no request of any kind.
2. It runs only on demand, never from the scheduler.
3. It validates every input before writing, then writes in one transaction: all or nothing.
4. Zero items is `EMPTY_RESULT` and exits 1, like ADR-0005's zero-items rule.
5. It takes the writer lock (ADR-0006).
6. It logs its end with counts (`catalog.import.completed`, `.stopped`, `.failed`) and observes `adapter_duration_seconds`.

`curated-sealed` meets all six today (`CuratedSealedImporter`, `cli._run_sealed_import`). Without a signal handler, Ctrl-C raises `KeyboardInterrupt`, the open transaction rolls back and nothing partial stays.

A request-free source that loses any condition, for example by downloading its file or being scheduled, moves onto the framework.

### 8. Clarifications of ADR-0005 and ADR-0006
1. **`next_allowed_at` after a deferred run that ends `SUCCEEDED`** (ADR-0005, PR #49):
   - "A successful run clears `next_allowed_at`" means the deferral that existed before the run.
   - A deferral set during that same run stands, because a run that was told to wait is not successful for this rule (`test_deferral_survives_an_adapter_that_swallows_it`).
   - A success never clears another source's deferral. The 403 cool-down of section 1 follows the same rule.
2. **"A CLI command exits 2"** (ADR-0006, PR #50) applies to every command that reads the sources file:
   - today `sources status|enable|disable`, `market fetch` and `catalog import --source tcgdex`, and any later command that reads it;
   - commands that do not read it are unaffected: `catalog import --source curated-sealed`, `db upgrade|current`, `healthcheck`, `--version`, and `backup create|verify` (section 5);
   - `cmt run` never exits 2: it waits as not ready.
3. **Counts in a failed run's log** (PR #50, `arq` L2):
   - `collector.run.completed`, `.failed` and `.aborted` carry the counts the adapter had committed when the run ended, for every outcome. Today a run-scoped failure logs `counts: {}`.
   - Adapters keep their counts where the runner can read them after an exception, for example on the `RunContext`.
   - Counts are added after each commit, so they match what is stored (ADR-0008 `stored`, `unchanged`, `flagged`).
4. **Category of a currency or VAT mismatch** (PR #63; OD-13 point 5, option (a)). The category follows where the mismatch is found:
   - **A value the data contract rejects while validating** is `INVALID_PAYLOAD` (the ADR-0005 row "fails the data contract"), even when the contract calls its cause a schema change. Today that is a `unit` other than `EUR` (`pricing.py`, market contract V1). Unchanged.
   - **An observation that passes validation but whose currency or VAT differs from its stored series** (ADR-0008 §6) is `SCHEMA_CHANGED`: in ADR-0005's words, it "parses and validates, but shape or semantics changed".
   - Both are unit-scoped, so the card rolls back and the run goes on either way. Only the label differs: it tells the Owner that the contract needs a new version, not that one payload was bad.
   - It cannot happen while V1 accepts only `EUR` and `UNKNOWN` VAT.

### Amendments to other decisions
- **ADR-0005 is amended, not edited:**
  - host-level gate, in-flight flag, 403 cool-down and host-level disable count (section 1);
  - `cmt sources enable` releases the host's deferrals (section 1);
  - run lifecycle step 5: "not repeated before its next due time" yields to the resume rule (section 3);
  - "Persisted": "each schedule maps to exactly one `source_id`" holds for source jobs only. A maintenance job has no source and keeps its state in `schedule_state` (sections 4 and 5);
  - the zero-items count of the market adapter (section 2);
  - the request-free exception (section 7);
  - clarifications 1, 3 and 4 (section 8).
- **ADR-0006 is amended, not edited:**
  - period, attempts, resume and done rule, replacing "Done due times", "No retry", and "not repeated before its next due time" for interrupted and aborted runs (section 3);
  - the market catch-up only within its UTC day, with the 23:30 latest start, and "First start" for the market (section 2);
  - no market attempt after `scheduler.clock_check_expired` until the clock check passes (section 2);
  - maintenance jobs and the backup lock (section 5);
  - the stop file (section 6);
  - clarification 2 (section 8).
- **ADR-0008 is amended, not edited:** in §6 only, "refused and the card's unit fails (`INVALID_PAYLOAD`)" becomes `SCHEMA_CHANGED`, if the Owner chooses OD-13 point 5(a).
- ADR-0002, ADR-0003, ADR-0004, ADR-0007 and ADR-0009 are unchanged.

## Alternatives
**Host blocking**
- **A `host_health` table with its own state machine.** Explicit, but it duplicates what the source rows already hold, needs a migration and a second machine to test. Rejected for derivation from `source_health`.
- **A new `disabled_reason` (`HOST_BLOCKED`) on the sibling source.** Rejected: it changes a `CHECK`, which is a rebuild of `source_health` and stops the increment (contract).
- **Keep blocks per source, plus a runbook rule.** Rejected: it leaves TD-019 open and fails AC-09.
- **The first 403 disables the host at once.** Stricter, but ADR-0005 chose two consecutive refusals so that one transient 403 does not need the Owner. Offered as OD-13 point 3(b).
- **A sibling stopped in flight counts as a refusal.** Rejected: one 403 could then disable two sources.
- **The in-process flag without a release time, or used to decide whether a run starts.** Rejected: a process that ran for days would keep a stale block that no restart would show.

**Daily guard**
- **`last_started_at` per source (today's `_done()`).** Rejected: one time per source, so a manual `--set` marks the whole day done.
- **Derive "fetched today" from `market_snapshot.fetched_at`.** Rejected: unchanged prices, unpriced cards and rejected candidates write no snapshot row.
- **Set-level marks only.** Rejected: a partly fetched set either loses its remaining cards for the day, or requests its done cards twice.
- **Mark a card only when its data commits.** Rejected: a card whose processing fails would be requested again on each resume, up to 4 times a day.
- **A progress file outside the database.** It survives a restore. Rejected: it cannot be written in the card's transaction, so a crash between the two either loses prices or requests a card twice.
- **Which run wins:** see OD-13 point 1.

**Resume**
- **No retry (ADR-0006 as is).** Rejected: a network not yet up at logon, or a shutdown mid-run, loses the day, and AC-09 requires a resume.
- **Retry until success.** Rejected: a broken unit or a crash loop would run all day.
- **Only the per-request retries** (3 attempts, 2 s and 4 s). They already exist. Rejected as the only retry: they cover neither an outage of minutes nor a shutdown.
- **Resume at the host's release time, counted as an attempt.** Offered as OD-13 point 6(b).
- **Attempts counted in memory.** Rejected: a restart, or a crash loop under `restart: unless-stopped`, resets the count.
- **Attempts kept in `source_unit_state` slots.** No migration. Rejected: it puts scheduler state in a per-unit table and has no place for maintenance jobs.

**Backup**
- **An operating-system scheduler** (cron or a systemd timer on the Pi host, Task Scheduler on Windows). Mature. Rejected:
  - scheduling would leave the container and its CI smoke;
  - Windows would need a second task, and catch-up would work differently on each system;
  - configuration would be split. ADR-0006 rejected cron for the same reasons.
- **A backup right after the market run.** Rejected: it ties a maintenance job to a source, and there would be no backup while the market schedule is disabled.
- **A backup before the market run** (03:00 local in the draft runbook). Rejected: each day's prices would wait almost a day for their first copy.
- **The last backup recorded in the database.** Rejected: a restore would roll it back.

**Restore**
- **A restore command that reads the quarantined database and re-applies blocks and the guard.** Safer, but an automated restore command is outside INC-03-08 (its brief). Offered as OD-13 point 9(b), for a later increment.

**Windows stop**
- **CTRL_BREAK (`SIGBREAK`) through `GenerateConsoleCtrlEvent`.** Rejected: it needs a shared console, and a hidden scheduled task has none.
- **A named Win32 event through `ctypes`.** It works. Rejected: Windows-only code and a second test path.
- **A local socket or named pipe.** Rejected: it adds a listener, a new attack surface (AC-11: nothing listens).
- **Leave the mechanism to INC-03-11.** The brief allows it. Rejected: the resume rule depends on a stop that ends as aborted, and both the scripts and the loop depend on the mechanism.

**Request-free sources**
- **Move `curated-sealed` onto the `Runner`** (TD-016, first exit). Rejected: a health row, a budget and a stop handler for a source that makes no request. `DEGRADED` or `ACCESS_BLOCKED` mean nothing for local files.

## Consequences
**Easier:**
- every AC-09 point maps to one rule and one test;
- the scheduler has one done rule for every job;
- host blocking needs no migration;
- backups work the same way on the Pi and on the PC, and a PC that was off catches up;
- the Owner releases a host with the command that already exists.

**Harder:**
- the scheduler grows periods, attempts, the latest start and host checks;
- the market adapter writes a mark per card: about 931 small upserts a day, most of them inside transactions it already opens;
- a source's health can reach `FAILED` and log `ADAPTER_FAILING` in one bad day (3 failed attempts);
- `cmt sources enable` now releases the whole host;
- one more table;
- a restore needs the runbook rule (section 4).

**Accepted risks:**
- a PC off at 13:15 UTC that starts the next morning loses that day (OD-13 point 1);
- one card may be answered twice after a kill or a storage failure between its answer and its mark (section 2);
- a catalog delta that ends `BUDGET_EXCEEDED` is resumed like any other job, so a large backlog can reach 4 × 2,000 requests in one day, still at 1 request/s or less. Each resume continues the work, because the sets already stored are skipped. Until now the rest waited for the next night;
- a refusal whose health write failed is forgotten by a restart, because the flag lives in memory; the run then shows as interrupted and is resumed;
- **the local clock.** ADR-0008 refuses an `observed_at` more than 10 minutes after `fetched_at`, and `fetched_at` comes from the PC clock. A PC more than 10 minutes behind therefore fails every card with `INVALID_PAYLOAD`; the cards are marked, and the day is lost. The clock check of section 2 catches only a clock behind the last health write;
- a `Retry-After` or a 403 during the market run loses the rest of that day (OD-13 point 6);
- the daily limit holds within one data folder only;
- logoff and shutdown end a run as interrupted, not aborted;
- a restore relies on the Owner running the runbook steps (OD-13 point 9).

**Follow-up:**
- **INC-03-03:** TD-016 closes in this PR; `docs/sources/curated-sealed.md` is already updated.
- **INC-03-05:** the series currency and VAT check raises `SCHEMA_CHANGED`, per OD-13 point 5.
- **INC-03-08:**
  - the backup job and `[maintenance.backup.schedule]`;
  - the backup lock, also taken by `cmt db upgrade`;
  - `.tmp` cleanup and the `reason` field;
  - the `schedule_state` migration, if INC-03-08 is first;
  - the restore runbook: the reset marker and the steps of section 4;
  - the tests `test_interrupted_backup_is_ignored` and `test_backup_while_writing_is_consistent`.
- **INC-03-09:**
  - section 1: host table, persisted gate, in-flight flag with its release time, cool-down, host disable count, `enable` releasing the host, `sources status` fields;
  - section 2: the guard with marks on answer, `_cards_of` in its own unit, the `items_seen` change, the latest start, the clock hold;
  - section 3: replacing `_done()`;
  - `schedule_state`, if INC-03-09 is first;
  - section 8.3;
  - docs: `docs/sources/tcgdex-market.md` (the OD-07 reading), the scheduler runbook (an aborted run is now resumed, and the "avoid restarts around a due time" note changes), ARCHITECTURE.
- **INC-03-11:** the stop file and its watcher, the scripts that use it, and the runbook on logoff, shutdown and stopping before write commands.

## Revisit conditions
- **Resumes:** more than one resume on 3 days within 30, or a period lost after 4 attempts twice within 30 days. Find the cause (network at logon, sleep, crashes) before changing the limit.
- **Interruptions:** an `interrupted` run more than once a month (the ADR-0006 condition stays).
- **Host:**
  - any 401, 403 or 429 from `api.tcgdex.net` (contract: stop and ask the Owner);
  - a 24 h cool-down followed by a normal successful run more than once in 90 days, which suggests false positives;
  - a market day lost to a `Retry-After` (OD-13 point 6) more than once in 30 days;
  - a third source on one host;
  - a source whose requests redirect to another host.
- **Daily guard:**
  - any card answered twice in one UTC day within one data folder, except the residual of section 2 (a kill or storage failure between answer and mark, at most one card per attempt). That is a bug;
  - a watchlist above about 1,150 cards. The binding limit is the scheduled budget of 1,200 requests, which also pays for the listings and retries;
  - a market attempt still running at 00:00 UTC.
- **Which run wins:** more than 4 market gap days in 30 on which the PC was on before 12:30 UTC and off at 13:15 UTC. OD-13 point 1(b) would have stored those days.
- **Clock:** any card failed by the future-`observed_at` check, or any `scheduler.clock_check_expired` on the PC.
- **Backup:**
  - one backup above 5 minutes (ADR-0008);
  - two consecutive UTC days without a verified backup;
  - PI-1: check the job inside the 0.5 CPU / 256 MB container.
- **Restore:** any restore. Check afterwards that the runbook steps of section 4 were enough, and if not, consider OD-13 point 9(b).
- **Stop:** a stop request that takes more than 60 s to end the process, or an `interrupted` run after a stop request.
- **Maintenance jobs:** a second one (raw-payload pruning, ADR-0008 §9, P4). Revisit slot use and the configuration table.
- **P6:** alert delivery starts. Route `backup.failed`, `schedule.period_lost` and host blocks to alerts.

## Owner decision (OD-13)
**Decided by the Owner on 2026-12-18** ([PR #64](https://github.com/KastaTM/card-market-tracker/pull/64#issuecomment-7845346111)): every recommended option, 1(a) to 9(a). The options below are kept as the record.

Accepting this ADR decides the points below. Each has a recommendation, and the Decision is written for the recommended options, so accepting them needs no further edit. The alternatives are viable unless marked otherwise.

1. **A PC that was off at 13:15 UTC and starts the next morning** (section 2).
   - **(a) Recommended: today's run wins.**
     - The market period is the UTC day of its due time, and a catch-up runs only on that day.
     - A morning start waits for 13:15, stores today's prices, and leaves yesterday as a gap.
     - It keeps the OD-14 cadence and the freshest prices.
   - (b) Yesterday first.
     - A start before 13:15, when yesterday has no fetch, fetches at once and stores yesterday's prices.
     - Today's 13:15 run is then skipped, because of the daily limit, and today is the gap unless the next morning catches it up.
     - A PC on through 13:15 gets the same number of gaps as (a). A PC used only in the mornings gets more days.
     - Prices arrive up to a day later, and the rule is harder to follow.
   - (c) Both runs on the catch-up day. **Not viable without amending OD-07:** a set would be fetched twice in one UTC day.
2. **Resume limit and spacing** (section 3).
   - **(a) Recommended:** 3 resumes per period, at 10, 30 and 90 minutes. Covers a network that comes up late at logon, an outage of about 2 hours, and a shutdown during the run.
   - (b) 1 resume after 30 minutes. Fewer requests on a bad day; a second short failure loses the day.
   - No retry at all is not viable: it fails AC-09.
3. **A single 401 or 403 from a host** (section 1).
   - **(a) Recommended:** every source on the host is deferred 24 h. A second refusal on the host disables the source that receives it, until `cmt sources enable`.
   - (b) The first refusal disables at once. The strictest reading of "never worked around", but a transient 403 then needs the Owner.
   - Per-source behaviour, as today, is not viable: it fails AC-09 (TD-019).
4. **Backup job** (section 5).
   - **(a) Recommended:** inside `cmt run`, daily at 16:00 UTC ± 15 min, with catch-up 15 minutes after start-up on any day.
   - (b) Inside `cmt run`, at another time the Owner names. Before 13:15 UTC, the day's prices wait almost a day for their first copy.
   - (c) An operating-system scheduler (Task Scheduler on the PC, cron or a systemd timer on the Pi). See Alternatives.
5. **Category of a currency or VAT mismatch with a stored series** (section 8.4).
   - **(a) Recommended:** `SCHEMA_CHANGED`. A contract rejection while validating stays `INVALID_PAYLOAD`. Amends one sentence of ADR-0008 §6.
   - (b) `INVALID_PAYLOAD` for both. ADR-0008 stays as written, and ADR-0005's example "currency … change" under `SCHEMA_CHANGED` is read as applying only to sources whose contract cannot reject a currency while validating.
6. **A long `Retry-After` or a 403 during a run** (sections 1 and 3).
   - **(a) Recommended: the period closes.**
     - The affected job is not resumed that day.
     - The release time is used only to plan the next due time of the jobs on the host.
     - The source asked CMT to wait, so CMT waits until the next day.
   - (b) Resume at the release time within the same period, counted as an attempt. It may save the day's prices after a short deferral, but it requests the host again the same day it pushed back. A 403 cool-down of 24 h always ends after the period, so (b) only changes the `Retry-After` case.
7. **Reading of OD-07, "each set at most once a day"** (section 2). The Owner confirms the reading.
   - **(a) Recommended:**
     - the limit applies to per-card price requests of `tcgdex-market`;
     - a set's listing, which carries no prices, may be read on each attempt (at most 4 a day, one or two requests each);
     - the catalog delta's card requests follow [`tcgdex.md`](../sources/tcgdex.md) and are not counted.
   - (b) Strict: the listing too, at most once a UTC day. A resume could then not find the cards of a partly fetched set without storing the listing, which needs a new table or file.
8. **Latest start of a market attempt** (section 2; optional).
   - **(a) Recommended:** 23:30 UTC, that is the end of the day minus the scheduled `max_duration_seconds`. No scheduled run crosses midnight.
   - (b) No latest start. A catch-up or resume may start until 23:59:59. Cards requested after midnight count for the next fetch day, and their next-day price is a gap.
9. **Re-applying host blocks and the guard after a restore** (section 4).
   - **(a) Recommended:** the Owner runs the runbook steps: keep `cmt sources status` from before the restore, `cmt sources disable` the host's sources if it showed a block or a future deferral, and no market fetch on a day the market already ran.
   - (b) A restore command that reads the quarantined database and re-applies them. Safer, but it is new scope for a later increment; INC-03-08 excludes an automated restore command.
