# Runbook — SQLite backup and restore

> **PI-1 pending: not yet proven on a Raspberry Pi.** CMT runs on the Owner's PC until a Pi exists (P03 contract, PSC-09 and OD-15). The commands below are real and tested, for the PC and for Docker. The Pi layout, its restore drill and the power-cut test are part of PI-1, and the first drill on the PC is O-1. This banner goes when PI-1 is met.

History is the main asset: a past day's prices cannot be downloaded again. Every step here prefers keeping an extra copy over deleting anything. Rules: [ADR-0010](../adr/0010-runtime-amendments.md) sections 4 and 5, [ADR-0002](../adr/0002-sqlite-wal-for-mvp.md).

**All copies are on one disk** (OD-16, TD-022). If that disk fails, the history is lost.

**One database, one backup folder.** Never let two data folders (the instance, a development checkout, a drill) share a `CMT_BACKUP_DIR`: each would take the other's copies for its own, skip its backup, and rotate the other's away. Whenever you change `CMT_DATA_DIR`, change or clear `CMT_BACKUP_DIR` too.

## Where things are

| What | PC | Docker |
|---|---|---|
| Database (WAL mode) | `<data dir>\cmt.sqlite3`, with `-wal` and `-shm` beside it while in use | `/data/cmt.sqlite3` |
| Backups | `<data dir>\backups`, or `CMT_BACKUP_DIR` | `/data/backups` |
| Quarantine (made by a restore) | `<data dir>\quarantine\<UTC stamp>` | `/data/quarantine/<UTC stamp>` |

In the backup folder:

| File | What it is |
|---|---|
| `cmt-<UTC stamp>.sqlite3` | A verified daily backup. Only a verified copy ever gets this name |
| `pre-migration-<UTC stamp>.sqlite3` | The copy `cmt db upgrade` makes before it migrates |
| `*.sqlite3.tmp` (and `-journal`) | A copy in progress, or one left by a killed process. Never use it; the next backup that rotates deletes it |
| `*.sqlite3.damaged` | A copy found damaged later. Set aside, never deleted or counted |
| `history-reset` | The reset marker of a restore (below). Normally absent |
| `cmt.backup.lock` | The backup lock. Leave it there |

On the Pi the database and its backups go on the **USB SSD**, never on the SD card (PI-1).

## Commands

| | PC (PowerShell, in the instance folder) | Docker (in the compose folder) |
|---|---|---|
| Back up now | `uv run cmt backup create` | `docker compose exec cmt cmt backup create` |
| Check a copy | `uv run cmt backup verify <file>` | `docker compose exec cmt cmt backup verify /data/backups/<file>` |

Both work while the service runs: they take the backup lock, never the writer lock. Exit 0 and JSON on success; exit 1 and an ERROR in the log otherwise.

`create` uses the SQLite **online backup API**, so the copy is consistent even while CMT writes, and includes commits that are still in the WAL file. It writes to `*.tmp` and checks `PRAGMA integrity_check` and the row counts of `market_series` and `market_snapshot`, which must not be lower than in the previous backup. Only then does it rename the copy and rotate the old ones.

**Never** copy `cmt.sqlite3` by hand while the service runs: recent commits are in `cmt.sqlite3-wal`.

## The daily backup
`cmt run` backs up every day at 16:00 UTC ± 15 min (`[maintenance.backup.schedule]` in `config/sources.toml`), after the market run. If the last due backup is missing at start-up, it makes one 15 minutes later, on any day. A copy made with `cmt backup create` since 15:45 UTC counts as that day's backup.

| In the log | Meaning | What to do |
|---|---|---|
| `backup.created` | File, size, duration and row counts | Nothing |
| `backup.rotated` | The files it removed | Nothing |
| `backup.failed`, `reason: io` | Disk full, folder not reachable, another backup running, or the attempt could not be counted in the database | It tries again after 10, 30 and 90 minutes. Free space if it persists |
| `backup.failed`, `reason: integrity_check` | The live database is damaged | **Act now:** it is not tried again until the next day. Restore the newest good copy |
| `backup.failed`, `reason: history_shrank` | The database has fewer prices than the previous backup | **Act now:** nothing may delete prices. Find out why; after a restore, see step 6 |
| `backup.history_reset` | A restore's marker was used | Expected once after a restore, never otherwise |
| `backup.previous_unreadable` | An old copy is damaged, or cannot be opened now | Check the disk. The comparison used an older copy, and the damaged one is renamed to `*.damaged` |
| `schedule.state_failed` | The attempt counter (`schedule_state`) cannot be read or written | Check the disk, and the database with `cmt backup create` |
| `backup.rotation_failed`, `backup.reset_marker_not_removed` | A file could not be deleted | Close the program that has it open. Delete a `history-reset` that stays there by hand |
| `schedule.period_lost` | That day has no backup | Read the `backup.failed` before it |
| `schedule.disabled`, `job: maintenance.backup` | There are no automatic backups | Restore the `[maintenance.backup.schedule]` table |

**If you suspect that the data is wrong, secure the good copies the same UTC day:** stop the service and copy them out of the backup folder. The checks see damaged files and missing prices, not wrong or missing catalog rows. From the next day on, rotation keeps only the newest copy of a day, which may be the bad one.

## Before a migration
Migrate only with `cmt db upgrade`. If the database exists, it first writes `pre-migration-<UTC stamp>.sqlite3` and checks it with `PRAGMA integrity_check`, under the backup lock. If that fails, nothing is migrated and the exit code is 1. A failed migration is recovered with the restore procedure, never by editing the database by hand.

## Rotation

| Tier | What is kept |
|---|---|
| Daily | The last 7 days that have a copy. A day with several copies keeps them all until it is over (UTC), then its newest |
| Weekly | The last 4 finished weeks (Monday to Sunday): Sunday's copy or, if it is missing, the last one of that week |
| Monthly | The last 6 months, each with the copy of its first day that has one |
| Pre-migration | The last 3 |

- One copy can serve several tiers.
- Copies are counted, not aged: a PC that was off for a month deletes nothing because of it.
- Rotation runs only after a new backup has passed every check. `cmt db upgrade` deletes nothing.
- It deletes nothing after a backup that used the reset marker, nor when no previous copy could be read.
- Files with any other name are never touched. A copy stamped in the future, by a clock that ran ahead, is never deleted and does not count: delete it by hand once newer copies exist.

## Restore procedure

Read all the steps first. Nothing is deleted at any point. **If a command fails, stop there:** `cmt db upgrade` would create an empty database where none was copied.

**PC:** in the instance folder, with the folders of its settings:
```powershell
$data = "<data dir>"; $backups = "$data\backups"   # or its CMT_BACKUP_DIR
$env:CMT_DATA_DIR = $data; $env:CMT_BACKUP_DIR = $backups   # cmt and the file commands agree
$quarantine = "$data\quarantine\" + (Get-Date).ToUniversalTime().ToString("yyyyMMddTHHmmssZ")
```

**Docker:** in the compose folder. Each file command below runs in a one-off container, as the right user:
```sh
STAMP=$(date -u +%Y%m%dT%H%M%SZ)
```

1. **Note what a restore will forget.** It brings back old `source_health` and daily-guard rows, so it can lift a block or a deferral, or let a set be fetched twice in one day. Keep the output of:
   - PC: `uv run cmt sources status`
   - Docker: `docker compose exec cmt cmt sources status`

   **If the database cannot be read,** search the service log of the last 48 hours:
   - for a block or a deferral: `collector.run.failed` with `ACCESS_BLOCKED` or `RATE_LIMITED`, `system.SOURCE_DISABLED`, `schedule.host_blocked`, `schedule.deferred`, `collector.run.host_blocked`, `collector.run.deferred`;
   - for today's market run: `collector.run.started` of `tcgdex-market`.

   Finding none of them does not prove that there is no block. Unless the log clearly settles it, treat the host as blocked in step 7 and the market as already run today in step 8.
2. **Stop the service.** PC: stop `cmt run`. Docker: `docker compose stop`.
3. **Choose a copy and verify it.** It must print `"status": "ok"`. Check that its `row_counts` are what you expect.
   - PC: `uv run cmt backup verify "$backups\cmt-<stamp>.sqlite3"`
   - Docker: `docker compose run --rm cmt cmt backup verify /data/backups/cmt-<stamp>.sqlite3`
4. **Quarantine the current files.** Move them, never delete them. Do it even if they look broken. If you are not restoring the newest backup, also move the `cmt-*` copies that are newer than the chosen one: they may hold prices that the restored database lacks, and rotation would delete them in time.
   ```powershell
   New-Item -ItemType Directory $quarantine
   Move-Item "$data\cmt.sqlite3*" $quarantine
   Move-Item "$backups\cmt-<newer stamp>.sqlite3" $quarantine   # each newer copy
   ```
   ```sh
   docker compose run --rm cmt sh -c "mkdir -p /data/quarantine/$STAMP && mv /data/cmt.sqlite3* /data/quarantine/$STAMP/"
   docker compose run --rm cmt mv /data/backups/cmt-<newer stamp>.sqlite3 /data/quarantine/$STAMP/   # each newer copy
   ```
5. **Copy the backup into place.** Copy it, do not move it. No `cmt.sqlite3`, `-wal` or `-shm` may be left there (step 4 moved them): if the move failed, something still has the database open, so go back to step 2.
   ```powershell
   if (Test-Path "$data\cmt.sqlite3") { "STOP: step 4 did not move the database" } else { Copy-Item "$backups\cmt-<stamp>.sqlite3" "$data\cmt.sqlite3" }
   uv run cmt backup verify "$data\cmt.sqlite3"
   ```
   ```sh
   docker compose run --rm cmt sh -c "test ! -e /data/cmt.sqlite3 && cp /data/backups/cmt-<stamp>.sqlite3 /data/cmt.sqlite3"
   docker compose run --rm cmt cmt backup verify /data/cmt.sqlite3
   ```
   `verify` must print the same `row_counts` as in step 3. (It refuses a database that CMT has open; here nothing has.)
6. **Reset the row-count check, migrate and back up again.** The restored database may have fewer rows than the newest backup, and without the marker every new backup would be refused. The marker works once: the backup logs `backup.history_reset`, deletes the marker and rotates nothing. Both commands must exit 0, and `backup create` must print the `row_counts` of step 3.
   ```powershell
   New-Item -ItemType File "$backups\history-reset"
   uv run cmt db upgrade
   uv run cmt backup create
   ```
   ```sh
   docker compose run --rm cmt touch /data/backups/history-reset
   docker compose run --rm cmt cmt db upgrade
   docker compose run --rm cmt cmt backup create
   ```
7. **Put a lost block back.** If step 1 showed, or could not rule out, a source `DISABLED` with `ACCESS_BLOCKED` or a `next_allowed_at` in the future, disable **every** source on that host. Today both TCGdex sources share one:
   ```powershell
   uv run cmt sources disable tcgdex
   uv run cmt sources disable tcgdex-market
   ```
   ```sh
   docker compose run --rm cmt cmt sources disable tcgdex
   docker compose run --rm cmt cmt sources disable tcgdex-market
   ```
   Enable them later with `cmt sources enable <id>`, as a deliberate decision.
8. **If the market ran today (UTC)**, according to step 1: make no manual market fetch today, and start the service only after 00:00 UTC, or set the market schedule to `enabled = false` until then.
9. **Start the service** and check it: `cmt healthcheck` exits 0, the log shows `scheduler.ready`, and `cmt history show --product <id>` shows prices up to the day of the backup.
10. **Record it** in an incident note: date, copy used, days lost, time taken. Keep the quarantine folder until you are sure that nothing in it is needed.

## Restore drill on a copy
Never drill on the live data. Open a **new** terminal in the instance folder and paste this block **instead of** the one at the start of the restore procedure: there, `$data` is the live folder.
```powershell
$copy = "<data dir>\backups\cmt-<stamp>.sqlite3"   # read only, never moved
$data = "$env:TEMP\cmt-drill"; $backups = "$data\backups"
$env:CMT_DATA_DIR = $data; $env:CMT_BACKUP_DIR = $backups
$quarantine = "$data\quarantine\drill"
New-Item -ItemType Directory $backups
Copy-Item $copy $backups
Copy-Item $copy "$data\cmt.sqlite3"   # plays the database to replace
```
Before each step, check that `$data` still prints the `cmt-drill` folder. Then follow steps 3 to 6 and time them. The drill passes when the `row_counts` of steps 3, 5 and 6 are the same and `uv run cmt history show --product <id>` prints that product's prices. Do not start the service there. Afterwards, close the terminal (the variables go with it) and delete the `cmt-drill` folder.

## Drill checklist

Automated (P03, `tests/integration/test_backup.py` and `tests/unit/`): a restore with these steps brings back every row; rotation keeps the tiers above; a failed or interrupted backup deletes nothing.

On the PC (O-1):
- [ ] Two scheduled backups exist and `cmt backup verify` accepts both.
- [ ] A restore drill on a copy, with the time it took.

On the Pi (PI-1):
- [ ] The backup job runs on schedule inside the container limits (0.5 CPU, 256 MB).
- [ ] A second copy on another device exists and matches the local one (OD-16, TD-022).
- [ ] A full restore drill on a copy, with the time it took.
- [ ] Power-cut simulation (unplug during writes), **on spare media or a copy, never the production SSD**: the database opens cleanly and `PRAGMA integrity_check` returns `ok`.
- [ ] This runbook has the real Pi paths and timings, and the PI-1 banner is removed.
