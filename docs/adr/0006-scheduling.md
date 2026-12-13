# 0006 — Scheduling: a plain in-process loop in `cmt run`

| | |
|---|---|
| Status | Accepted |
| Date | 2026-12-12 |

## Context
CMT runs 24/7 on a Raspberry Pi in one container (`cpus: 0.5`, `mem_limit: 256m`, `restart: unless-stopped`), on a home network with possible power cuts ([context §8](../context.md#8-production-target-raspberry-pi)). A Pi has no battery-backed clock unless one is added: after a power cut it boots with a stale time until NTP syncs.

Today the container idles with `sleep infinity` (TD-005). Manual commands reach the Pi through `docker compose exec`. [Context §7](../context.md#7-technology-stack) leaves scheduling open, "APScheduler in-process, or cron", decided by an ADR.

Constraints:
- **ADR-0002** (Accepted): a single writer process. `engine.py` adds `busy_timeout` 5 s and `BEGIN IMMEDIATE` for writers.
- **ADR-0005:**
  - every run goes through the runner, health, budgets and `check_stop()`;
  - a `DISABLED` source is never called;
  - `source_health` persists `last_started_at`, `last_finished_at` and `next_allowed_at` per source.
- **§8:** per-source intervals, jitter, backoff and a global concurrency limit sized for the Pi.
- **The P2 workload:**
  - the TCGdex catalog resync, once a day (SPIKE-02-01 proposes 04:00 UTC ± 15 min, OD-10);
  - a market schedule that ships disabled until P3 stores observations;
  - a `metrics_snapshot` log event every 15 minutes (PSC-06).
- **Contract:** no new dependency unless an accepted ADR names it and the Owner approves it (OD-09).

## Decision
`cmt run` is a long-running process and the container `CMD`. It runs a **plain in-process loop**, using only the standard library (`threading`, `time`, `signal`, `tomllib`, and `fcntl` or `msvcrt`). It adds no dependency.

### Configuration: one file
- `config/sources.toml` is resolved against the working directory: the repo root in development, `/app` in the image. `CMT_SOURCES_FILE` overrides the path.
- A `[scheduler]` table in the same file holds `max_concurrent_runs` and `shutdown_grace_seconds`.
- The file has one `[sources.<id>]` table per source, holding:
  - its budgets (scheduled and manual, ADR-0005);
  - an optional `[sources.<id>.schedule]` block.
- The CLI and the scheduler both read this file, and `docs/sources/<id>.md` only documents it.
- The file is validated with Pydantic at start-up.
  - For a CLI command, a missing file, an invalid file, or two schedules for one `source_id` exits with code 2 (`CONFIG_ERROR`) before any request.
  - For `cmt run`, the same failures are start-up check 1 and lead to the not-ready wait (below).
- The image ships the file: the first increment that reads it (INC-02-03) adds `COPY config/ ./config/` to the `Dockerfile`.
- A schedule has:
  - `kind`: `daily` (`at = "HH:MM"`, UTC) or `interval` (`every_seconds`, at least 900);
  - `jitter_seconds`;
  - `enabled`.
- `enabled = false` means only that the scheduler never starts this source. The source's health is unchanged, and manual CLI runs still work (ADR-0005).
- The market schedule ships with `enabled = false`. The TCGdex resync uses the OD-10 cadence.

### Start-up preconditions
`cmt run` checks these in order, before it takes the writer lock or schedules anything:
1. The config is valid.
2. The data directory is writable.
3. The clock looks synced (below). If `source_health` does not exist yet (before the first `cmt db upgrade`), this check passes.
4. The database exists and is at the Alembic head. `cmt run` never migrates by itself: `cmt db upgrade` takes its verified backup first (P01 AC-05/AC-06).
5. The writer lock can be taken (below).

**On a failed check, `cmt run` does not exit.** Exiting would make `restart: unless-stopped` restart it in a loop.
- It stays up in a not-ready wait: it runs nothing, does not hold the writer lock, logs `scheduler.not_ready` at ERROR with the reason every 5 minutes, and rechecks every 60 s.
- In P2, `cmt healthcheck` still reports healthy during this wait, because it checks only the data directory. The ERROR logs are the signal. The heartbeat in "Revisit conditions" would close this gap.
- The Owner can therefore fix the cause from outside, for example by running `cmt db upgrade` (sequence below).

The CI arm64 smoke runs `cmt db upgrade` on its empty volume before starting `cmt run`.

### Single writer: an exclusive writer lock
- **Across processes.** `cmt run` holds an exclusive OS lock on `<data_dir>/cmt.writer.lock` for its whole life: `fcntl.flock` on Linux, `msvcrt.locking` on Windows for development. The OS releases it when the process dies, power loss included.
  - Every CLI command that writes (`catalog import`, `market fetch`, `db upgrade`, `sources enable|disable`) takes the same lock for its duration.
  - If the lock is held, the command exits with code 1 and `STORAGE_ERROR` ("another CMT writer is running; stop the service first").
  - Write sequence on the Pi:
    1. `docker compose stop`
    2. `docker compose run --rm <service> cmt …`
    3. `docker compose start`

    `docker compose exec` cannot write while the service holds the lock.
  - Read-only commands (`sources status`, `healthcheck`, `--version`) never take it.
  - This enforces ADR-0002's single writer process instead of relying on a runbook.
- **Inside `cmt run`.** One process-wide write lock (`threading.Lock`, owned by `infrastructure/db` next to the engine) is taken around every write transaction, unit writes and health writes alike. It is acquired with a 30 s timeout; a timeout is `STORAGE_ERROR`. Fetching and validation happen outside it, so two runs fetch in parallel but never write at the same time.

### Per-source interval and jitter
- **Due times.** A `daily` schedule is due at each `at`. An `interval` schedule is due at `anchor + k × every_seconds`, anchored at `00:00 UTC` of 2026-01-01 so that due times survive restarts.
- **Run time.** A run starts at its due time plus a uniform offset in `[−jitter_seconds, +jitter_seconds]`, drawn fresh each time from an injectable random source. If that time has already passed when the run is planned, the run starts at once.
- **Bounds.** Jitter is bounded: validation rejects `jitter_seconds` above 15 minutes or above a quarter of the interval.
- **Deferral.** A source with `next_allowed_at` in the future (a long `Retry-After`, ADR-0005) is deferred to that time.

### Global concurrency limit
- Runs execute in a `ThreadPoolExecutor` with `max_concurrent_runs` workers: default **2**, maximum 4. The main thread only schedules.
- Sources are network-bound, at about 1 request/s per host (ADR-0005 shares one limiter per host). Two workers let a 45-minute catalog run and a short run overlap, within 0.5 CPU and 256 MB.
- The same source never runs twice at once. A due run whose source is still running is skipped and logged as `schedule.skipped_overlap`, with that run's `run_id`.

### Clock after power loss
- **Waking.** The loop never sleeps for a precomputed duration. It wakes at least every 60 s and recomputes due times from the UTC wall clock, so a clock jump after NTP sync is picked up within a minute.
- **Clock check.** At start-up, if the wall clock is earlier than the latest `source_health.updated_at`, the clock is treated as not synced. The scheduler logs `scheduler.clock_not_synced` and waits, rechecking every 60 s.
  - It waits at most 15 minutes. After that it logs `scheduler.clock_check_expired` at ERROR and goes on, so one future timestamp cannot block it forever.
  - The check is necessary but not sufficient: a clock that boots behind, but later than the last write, passes it.
  - The Owner confirmed on 2026-12-12 that the Pi has no known battery-backed clock. This is a **residual risk**: `observed_at` and health times can be wrong until NTP syncs.
  - Interrupted runs are recorded only after this check.
- **Budgets.** Run durations and budgets use the monotonic clock (ADR-0005), never the wall clock.

### Missed runs after downtime or power loss
- **Interrupted runs.** At start-up, a source whose `last_started_at` is later than its `last_finished_at` (or has no finish) was interrupted: a crash, an OOM kill or a power loss.
  - The scheduler records that run as `FAILED` with `INTERNAL_ERROR` and reason `interrupted`, setting `last_finished_at` to now.
  - It does **not** rerun it before the next due time. This stops crash loops: a run that kills the process under `restart: unless-stopped` is retried once a day, not every minute.
- **Done due times.** A due time `D` counts as done if `last_started_at ≥ D − jitter_seconds`. The scheduler never starts a run for a done due time, so a run that started early, on a negative offset, is not repeated, even after a restart before `D`.
- **Missed runs.** For each enabled schedule, check the latest due time `D` before now.
  - If `D` is not done, the schedule runs **once**, 60 s after start-up plus an offset in `[0, +jitter_seconds]`. Any number of missed runs collapse into that one, and they are never caught up run by run.
- **First start.** A source with no health row starts at its next due time.
- **No retry.** There is no retry within a due period in P2. A failed daily run waits for the next day (Owner question below).

### Graceful shutdown
- **Stop event.** SIGTERM or SIGINT sets one stop event. The loop stops starting runs, and every running run sees it at its next `check_stop()` or wait. Every backoff, `Retry-After` and minimum-interval wait waits on this event (ADR-0005), so no run sleeps through a shutdown.
- **Transactions.** A unit transaction in progress either commits or rolls back; it is never left half-written (SQLite WAL atomicity).
- **Outcome.** A run stopped this way ends `ABORTED_SHUTDOWN`. It writes only `last_finished_at` (ADR-0005), so it is neither a failure nor "interrupted" after the restart. Like any started run, it is not repeated before its next due time.
- **Grace period.** The process waits up to `shutdown_grace_seconds` (default 35 s, above the 30 s request deadline) for running runs.
  - If they finish, it exits 0.
  - If not, it logs `scheduler.shutdown.forced`, flushes the log handlers and calls `os._exit(1)`. A plain `sys.exit` would block, because the interpreter joins worker threads at exit.
- **Compose.** Compose sets `stop_grace_period: 45s`, above the grace period.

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
    - we would still write the writer lock, the `DISABLED` gate, budgets, the clock check, interrupted-run handling and graceful shutdown;
    - persistent misfire detection needs its SQLAlchemy job store, which writes outside our unit of work and write lock and adds a second schema to our SQLite file. With the memory store, the missed-run logic is ours anyway;
    - the P2 needs (one daily job, one disabled job, one 15-minute internal job) fit in about 200 lines of tested standard-library code.
- **cron (in the container or on the Pi host).**
  - Pros: no long-running process, and each run is a fresh process.
  - Cons:
    - the slim image has no `crond`, so it would need an extra package and a supervisor;
    - host cron or systemd timers put scheduling outside the container and its CI smoke test;
    - jitter, overlap and concurrency need `sleep $RANDOM` and `flock` scripts;
    - runs missed during a power cut are lost without `anacron`;
    - the in-process metrics needed for PSC-06's `metrics_snapshot` disappear between runs;
    - TD-005 expects the container `CMD` to become the scheduler.
- **A plain in-process loop (chosen).** No dependency. Every rule is in our code and tested with a fake clock: writer lock, health gate, budgets, clock check, missed and interrupted runs, shutdown. The cost is owning that code, in INC-02-07.
- **Relax ADR-0002 so a manual command can write while the service runs.** Rejected: it would supersede an Accepted ADR to save one `docker compose stop`. The writer lock keeps the rule and makes it enforceable.
- **An `asyncio` event loop.** Rejected for the same reason as in ADR-0005: the client and the database layer are synchronous.

## Consequences
- Easier:
  - one process, one container, one config file;
  - the CI arm64 smoke can run `cmt db upgrade`, start `cmt run` and check `cmt healthcheck` (AC-11);
  - the scheduler is unit-tested with a fake clock, a seeded random source and fake adapters.
- Harder:
  - cron expressions are not supported, only `daily` and `interval`, so a new kind is a code change;
  - we maintain the loop, signals, the writer lock and shutdown ourselves;
  - the Owner must stop the service before a manual write command (`docker compose stop`, run the command, `docker compose start`). The command says so when it refuses.
- Follow-up:
  - INC-02-03:
    - the in-process write lock, and the writer lock file taken by the CLI write commands that exist then;
    - `COPY config/` in the `Dockerfile`.
  - INC-02-07:
    - `cmt run` and its start-up checks, and `config/sources.toml` schedules;
    - `Dockerfile` `CMD ["cmt", "run"]` (closes TD-005), and Compose `stop_grace_period: 45s`;
    - `metrics_snapshot` (closes TD-004);
    - the AC-11 tests;
    - a runbook note on manual imports, the first deployment, and avoiding restarts around a daily due time (an aborted run waits for its next due time).

## Revisit conditions
- A source needs a schedule that `daily` or `interval` cannot express. Then add a kind, or reconsider APScheduler.
- More than 10 schedules, or any schedule more often than every 15 minutes.
- Peak RSS of `cmt run` above 200 MB, or CPU throttling visible on the Pi. Then lower `max_concurrent_runs` or split the work.
- An interrupted run (`reason: interrupted`) shows up in production logs more than once a month. Then look for the cause (OOM, power) before adding retries.
- The Owner wants failed daily runs retried within the day (an Owner question at OD-09).
- A wrong timestamp is traced to an unsynced clock after boot. Then add an NTP sync check, for example `timedatectl show -p NTPSynchronized` read through a mounted file, or an RTC module.
- `cmt healthcheck` reports healthy while the scheduler loop is dead. Then add a heartbeat file that the loop writes and the healthcheck reads.
