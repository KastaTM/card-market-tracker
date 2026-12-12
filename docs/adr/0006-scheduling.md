# 0006 — Scheduling: a plain in-process loop in `cmt run`

| | |
|---|---|
| Status | Proposed |
| Date | 2026-12-12 |

## Context
CMT runs 24/7 on a Raspberry Pi in one container. The limits are `cpus: 0.5`, `mem_limit: 256m` and `restart: unless-stopped`, on a home network with possible power cuts ([context §8](../context.md#8-production-target-raspberry-pi)). Today the container idles with `sleep infinity` (TD-005), and nothing runs the importers except a manual `cmt` command. [Context §7](../context.md#7-technology-stack) leaves scheduling open: "APScheduler in-process, or cron", decided by an ADR.

The scheduler must respect:
- **ADR-0002:** SQLite in WAL mode with one writer process or serialized writes (`busy_timeout` 5 s; writers open `BEGIN IMMEDIATE`).
- **ADR-0005:** each run goes through the adapter runner, health, budgets and `should_stop()`. A `DISABLED` source is never called. `source_health.last_attempt_at` is persisted per source.
- **Polite polling (§8):** per-source intervals, jitter, backoff and a global concurrency limit sized for the Pi.
- **The P2 workload:**
  - the TCGdex catalog resync, once a day (SPIKE-02-01 proposes 04:00 UTC ± 15 min, OD-10);
  - one market schedule that ships `DISABLED` until P3 stores observations (contract out of scope);
  - a `metrics_snapshot` log event every 15 minutes (PSC-06).

  That is a handful of jobs a day, not a high-frequency queue.
- **Contract:** no new dependency unless an accepted ADR names it and the Owner approves it (OD-09).

## Decision
`cmt run` is a long-running process and the container `CMD`. It runs a **plain in-process loop**, standard library only (`threading`, `time`, `signal`, `tomllib`). There is no new dependency.

### Schedules from config
- Schedules come from a TOML file:
  - `config/schedules.toml` in the image;
  - the path can be overridden with `CMT_SCHEDULES_FILE`.
- The file is validated with Pydantic at start-up. An invalid file exits with `CONFIG_ERROR` before any run.
- Each schedule maps to **exactly one** `source_id` (ADR-0005) and has:
  - `kind`: `daily` (`at = "HH:MM"`, UTC) or `interval` (`every_seconds`, minimum 900);
  - `jitter_seconds`;
  - `enabled`;
  - its budget: `max_requests`, `max_duration_seconds`.
- `enabled = false` (shown as `DISABLED` in `cmt sources status`) means the schedule never runs. The market schedule ships with `enabled = false`.
- The TCGdex resync uses the OD-10 cadence once the Owner decides it.

### Per-source interval and jitter
- The next run is the next due time (the next `at`, or the previous due + `every_seconds`) plus a uniform offset in `[−jitter_seconds, +jitter_seconds]`. The offset is drawn again for every run, from an injectable random source.
- Jitter is **bounded**: config validation rejects `jitter_seconds` above 15 minutes or above a quarter of the interval.

### Global concurrency limit
- Runs execute in a `ThreadPoolExecutor` with `max_concurrent_runs` workers: default **2**, maximum 4. The main thread only schedules.
- Sources are network-bound, at about 1 request/s each by their client policy. Two workers let a 45-minute catalog run and a short run overlap, within 0.5 CPU and 256 MB.
- The same schedule never runs twice at once. If it is still running when due, the new run is skipped and logged as `schedule.skipped_overlap`.

### Single writer and serialized writes
- All writes in the process go through one process-wide **write lock** (`threading.Lock`), taken by the unit of work around each write transaction. Network fetches and validation happen outside the lock, so two runs fetch in parallel but never write at the same time.
- A manual `cmt` command started while `cmt run` is running is a second process. ADR-0002's `busy_timeout` and `BEGIN IMMEDIATE` handle that: a unit that cannot get the lock in 5 s fails with `STORAGE_ERROR`, and its rerun is safe (ADR-0005 idempotency). The runbook says to stop the service for a full manual import.

### Missed runs after downtime or power loss
- At start-up, for each enabled schedule, the scheduler compares the latest due time before *now* with `source_health.last_attempt_at`.
- If an attempt is missing, it runs **once**, 60 s after start-up plus that schedule's jitter. This coalesces any number of missed runs into one, and never catches up run by run. Otherwise the next due time applies.
- A source with no health row (first deploy) starts at its next due time, not at once.
- `last_attempt_at` is written when a run ends (ADR-0005 step 5). A run cut by power loss is therefore seen as missed and rerun after the restart. That is safe because writes are per unit and idempotent.

### Graceful shutdown
- SIGTERM or SIGINT sets a stop event. The loop stops starting runs, and every running run sees `should_stop()` at its next check, between requests and between units.
- A unit transaction in progress either commits or rolls back; it is never left half-written (SQLite WAL atomicity).
- A run stopped this way ends as `ABORTED_SHUTDOWN`. It does **not** count as a source failure and does not update `last_attempt_at`, so the missed-run policy reruns it after the restart.
- The process waits up to `shutdown_grace_seconds` (default 20 s) for running runs, then exits 0. If runs are still alive after the grace, it logs `scheduler.shutdown.forced` and exits 1.
- Compose sets `stop_grace_period: 30s`, above the grace.

### Built-in jobs
The `metrics_snapshot` event (PSC-06) is an internal 15-minute job on the same loop. It runs no adapter, takes no worker slot and writes nothing to the database.

## Alternatives
- **APScheduler in-process (3.x line, `BackgroundScheduler`).**
  - What it gives: cron and interval triggers with `jitter`, `misfire_grace_time`, `coalesce`, `max_instances=1` and a thread-pool executor. It is a mature library.
  - Dependency facts, to be re-verified at OD-09 if the Owner prefers it:
    - MIT licence;
    - pure-Python wheel, so ARM64 is not an issue;
    - pulls in `tzlocal`;
    - maintained, but the 4.x rewrite has stayed pre-release for a long time, a future migration risk.
  - Why not chosen:
    - we would still write the write lock, the `DISABLED` gate, budgets and graceful shutdown;
    - missed-run detection after a power loss needs a persistent job store, and its SQLAlchemy job store would be a second writer and a second schema in our SQLite file. With the memory store, the missed-run logic is ours anyway;
    - the P2 needs (one daily job, one disabled job, one 15-minute internal job) fit in about 150 lines of tested standard-library code.
- **cron (in the container or on the Pi host).**
  - Pros: no long-running process, and each run is a fresh process.
  - Cons:
    - the slim image has no `crond`, so it would need an extra package and a supervisor;
    - host cron or systemd timers put scheduling outside the container and its CI smoke test;
    - jitter, overlap and concurrency need `sleep $RANDOM` and `flock` scripts;
    - runs missed during a power cut are lost without `anacron`;
    - the in-process metrics needed for PSC-06's `metrics_snapshot` disappear between runs;
    - TD-005 expects the container `CMD` to become the scheduler.
- **A plain in-process loop (chosen).** No dependency. Every rule (write lock, health gate, budgets, missed runs, shutdown) is in our code and tested with a fake clock. The cost is that we own the code: about 150 lines plus tests, in INC-02-07.
- **An `asyncio` event loop.** Rejected for the same reason as in ADR-0005: the client and the database layer are synchronous.

## Consequences
- Easier:
  - one process and one container;
  - the CI arm64 smoke can start `cmt run` and check `cmt healthcheck` (AC-11);
  - schedules are reviewed as a committed file;
  - the scheduler is unit-tested with a fake clock, a seeded random source and fake adapters.
- Harder:
  - cron expressions are not supported: only `daily` and `interval`. A new kind is a code change;
  - we maintain the loop, signal handling and shutdown ourselves;
  - a manual write command while the service runs can hit `STORAGE_ERROR`, which the runbook covers.
- Follow-up (INC-02-07):
  - `cmt run`, `config/schedules.toml`, the write lock in the unit of work;
  - `Dockerfile` `CMD ["cmt", "run"]` (closes TD-005) and Compose `stop_grace_period: 30s`;
  - `metrics_snapshot` (closes TD-004);
  - the tests named in AC-11, and a runbook note on manual imports.

## Revisit conditions
- A source needs a schedule that `daily` or `interval` cannot express (for example weekday-only or several times a day at fixed hours). Then add a kind, or reconsider APScheduler.
- More than 10 schedules, or any schedule more often than every 15 minutes.
- Peak RSS of `cmt run` above 200 MB, or CPU throttling visible on the Pi. Then lower `max_concurrent_runs` or split work.
- A crash loop: a run that kills the process is rerun at every start-up by the missed-run policy. If that happens twice in production logs, add a "started but not finished" marker and a cool-down.
- `STORAGE_ERROR` from lock contention appears in normal operation, not only during manual imports.
