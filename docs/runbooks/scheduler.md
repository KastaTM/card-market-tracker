# Runbook — the scheduler (`cmt run`)

The container `CMD` is `cmt run` ([ADR-0006](../adr/0006-scheduling.md)). It holds the writer lock for its whole life, so every command that writes runs with the service stopped.

## First deployment, or after migration `0006`
The scheduled TCGdex resync is a delta: it fetches only sets that are new or whose `cardCount` changed since they were stored. A database with no recorded fingerprints (a new volume, or one from before migration `0006`) makes the first delta try every set and stop at its budget (`BUDGET_EXCEEDED`, 2,000 requests) night after night until it catches up. Seed it once with a full manual import:

1. `docker compose stop`
2. `docker compose run --rm cmt cmt db upgrade` (backs up an existing database first)
3. `docker compose run --rm cmt cmt catalog import --source tcgdex` (about 12 h at 1 request/s; manual budget 50,000 requests / 14 h)
4. `docker compose start`

Check with `docker compose logs cmt`: `scheduler.ready` once the start-up checks pass, then `schedule.planned` with the next run time (04:00 UTC ± 15 min).

## Any other write
`cmt sources enable|disable`, `cmt catalog import` and `cmt db upgrade` refuse while the service runs (exit 1, `STORAGE_ERROR`, "another CMT writer is running"):

1. `docker compose stop` (waits up to 45 s; running runs get 35 s, then the process exits)
2. `docker compose run --rm cmt cmt …`
3. `docker compose start`

Read-only commands (`cmt sources status`, `cmt history show`, `cmt healthcheck`) and the backup commands (`cmt backup create|verify`) work with `docker compose exec cmt cmt …`.

## `scheduler.not_ready` in the logs
The service never exits on a failed start-up check. It logs `scheduler.not_ready` at ERROR every 5 minutes with the reason and rechecks every 60 s. Fix the cause from outside:

| Reason | Fix |
|---|---|
| `config: …` | Fix `config/sources.toml` in the image, or the file named by `CMT_SOURCES_FILE`. An enabled schedule for a source with no adapter (the market schedule, while OD-07 is open) is refused. |
| `data dir: …` | The `/data` volume is missing or not writable by uid 10001. |
| `clock not synced` | The clock is behind the last health write (after a power cut, before NTP). It waits at most 15 minutes, then logs `scheduler.clock_check_expired` and goes on. |
| `database is not at the latest migration` | Run `cmt db upgrade` (sequence above). |
| `writer lock: …` | Another writer (a `docker compose run` command) is running; let it finish. |

`cmt healthcheck` stays healthy during this wait (it checks the data dir only); the ERROR logs are the signal.

## After a crash or power cut
A run that started and never finished is recorded `FAILED` / `INTERNAL_ERROR` with reason `interrupted` (`scheduler.run.interrupted`) and is not repeated before its next due time. Missed due times collapse into one run about a minute after start-up.

The daily backup is different ([ADR-0010](../adr/0010-runtime-amendments.md) sections 3 and 5): an interrupted one runs again 15 minutes after start-up, with at most 4 attempts per period, counted in `schedule_state`. A period closed by a failed integrity check or a shrunk history is not tried again before the next due time, not even after a restart. Its log events are in the [backup runbook](backup-restore.md).
