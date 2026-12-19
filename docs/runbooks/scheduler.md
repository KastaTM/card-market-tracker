# Runbook — the scheduler (`cmt run`)

The container `CMD` is `cmt run` ([ADR-0006](../adr/0006-scheduling.md)). It holds the writer lock for its whole life, so every command that writes runs with the service stopped.

## First deployment, or after migration `0006`
The scheduled TCGdex resync is a delta: it fetches only sets that are new or whose `cardCount` changed since they were stored. A database with no recorded fingerprints (a new volume, or one from before migration `0006`) makes the first delta try every set and stop at its budget (`BUDGET_EXCEEDED`, 2,000 requests) night after night until it catches up. Seed it once with a full manual import:

1. `docker compose stop`
2. `docker compose run --rm cmt cmt db upgrade` (backs up an existing database first)
3. `docker compose run --rm cmt cmt catalog import --source tcgdex` (about 12 h at 1 request/s; manual budget 50,000 requests / 14 h)
4. `docker compose start`

Check with `docker compose logs cmt`: `scheduler.ready` once the start-up checks pass, then one `schedule.planned` per job with its next run time.

## What runs, and when
| Job | When (UTC, ± 15 min) | After a missed or interrupted run |
|---|---|---|
| `tcgdex` (catalog delta) | 04:00 | 1 to 16 minutes after start-up, on any day |
| `tcgdex-market` (watchlist prices) | 13:15 | 1 to 16 minutes after start-up, **only on the same UTC day** and not after 23:30 |
| `maintenance.backup` | 16:00 | 15 minutes after start-up, on any day ([backup runbook](backup-restore.md)) |

A due time that passed while the computer slept runs on wake, under the same rules. A computer that is off from 13:15 UTC until the next day loses that day's prices: they cannot be downloaded later.

Each job makes at most 4 attempts per period: the first, and resumes after 10, 30 and 90 minutes when the failure may pass (network, server errors, storage, an interrupted run). A market resume asks only for the cards that are still missing. The count survives a restart.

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
| `config: …` | Fix `config/sources.toml` in the image, or the file named by `CMT_SOURCES_FILE`. An enabled schedule for a source with no adapter is refused, and so is a market schedule that is not daily, has no watchlist or does not fit in one UTC day. |
| `data dir: …` | The `/data` volume is missing or not writable by uid 10001. |
| `clock not synced` | The clock is behind the last health write (after a power cut, before NTP). It waits at most 15 minutes, then logs `scheduler.clock_check_expired` and goes on. |
| `database is not at the latest migration` | Run `cmt db upgrade` (sequence above). |
| `writer lock: …` | Another writer (a `docker compose run` command) is running; let it finish. |

`cmt healthcheck` stays healthy during this wait (it checks the data dir only); the ERROR logs are the signal.

## Manual market fetches
`cmt market fetch --source tcgdex-market [--set <code>]` follows the same daily limit as the job: what was already fetched today (UTC) is skipped without a request, and if nothing is left it prints `"status": "skipped"` and exits 0.

- **Not before about 12:30 UTC:** TCGdex still has the previous day's prices, and the fetch uses up the set for today. Do it only to fill yesterday instead of today.
- **Never from another data folder** (a development checkout) on a day when the service runs: CMT cannot see it, and the source would be asked twice (OD-07).
- `--set` covers only that set: the job still fetches the others at 13:15.
- `--max-requests` and `--max-duration` (seconds) change the budget of one run, here and in `cmt catalog import --source tcgdex`.

## Events that need attention
| In the log | Meaning | What to do |
|---|---|---|
| `schedule.period_lost` | A period ended with work missing (`missing` names it). For the market, those sets have no prices that day | Read the `collector.run.failed` before it. More than 4 lost market days in 30 is a reason to revisit the hours (ADR-0010). A day with the computer off from start to end logs nothing: it shows as a missing day in `cmt history show` |
| `collector.run.failed` with `ACCESS_BLOCKED` or `RATE_LIMITED` | TCGdex refused CMT, or asked it to wait | **Do not retry by hand.** After a refusal (401, 403) both TCGdex sources stop for 24 hours; after a long `Retry-After`, for as long as it asked. A plain 429 only ends that job for the day. Ask the Owner before doing anything else |
| `schedule.deferred`, `collector.run.deferred` | The host is still waiting; `blocked_by` is the source that was told to | Nothing: it ends by itself at `next_allowed_at` |
| `schedule.host_blocked`, `collector.run.host_blocked`, `system.SOURCE_DISABLED` | Two refusals. The host stays blocked | An Owner decision: find out why, then `cmt sources enable <blocked_by>` with the service stopped. If the next run is refused again, it is disabled at once |
| `market.clock_blocked` | The clock is behind the last stored health time, so prices would get a wrong date | Fix the clock (NTP) **before any restart**: the time it waits for is kept only while the service runs. The job looks again every 10 minutes. If it never clears, a past clock that ran ahead left a time in the future: see below |
| `market.guard.future_mark` | Marks of fetched cards dated in the future, from a clock that ran ahead | Nothing: they are ignored. Check the clock |
| `schedule.state_failed` | The attempt counter cannot be read or written | Check the disk, and the database with `cmt backup create` |

**A health time in the future.** `cmt sources status` shows an `updated_at` later than now. First check that no source of that host is `DISABLED` and that none has a `next_allowed_at` ahead: the next commands lift a block and end a deferral, which is an Owner decision. Then, with the service stopped, make a backup (`cmt backup create`) and run `cmt sources disable <id>` and `cmt sources enable <id>` for that source: both write the current time.

## After a crash or power cut
A run that started and never finished is recorded `FAILED` / `INTERNAL_ERROR` with reason `interrupted` (`scheduler.run.interrupted`), and is resumed after start-up as the table above says, within its 4 attempts. So is a run that a stop aborted.

A period closed by a refusal, or by a failure that would repeat, is not tried again before the next due time, not even after a restart.
