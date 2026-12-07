# Runbook — SQLite backup and restore

> **DRAFT — drill in P3.** P0 has no database. Paths and commands are the intended procedure; P3 makes them real (backup job on the Pi) and runs the drill below. Refines [context §8](../context.md#8-production-target-raspberry-pi) and [ADR-0002](../adr/0002-sqlite-wal-for-mvp.md).

History is the main asset: losing it is the worst failure. Every step here prefers keeping an extra copy over deleting anything.

## Layout (Raspberry Pi)

| What | Where |
|---|---|
| Database (WAL mode) | **USB SSD**, never the SD card: `/mnt/ssd/cmt/data/cmt.db` (+ `cmt.db-wal`, `cmt.db-shm`), mounted into the container at `/data` |
| Local backups | `/mnt/ssd/cmt/backups/` (same SSD: fast restore, does **not** survive SSD failure) |
| Off-device copy | A second disk or NAS, synced after each backup (Owner decides in P3) |

P3 replaces the named volume `cmt-data` in `docker-compose.yml` with a bind mount of `/mnt/ssd/cmt/data`.

## Backup procedure (online, while the service runs)

Use the SQLite **online backup API**. It produces a consistent snapshot that includes committed transactions still in the WAL file, without stopping the writer.

```sh
STAMP=$(date -u +%Y%m%dT%H%M%SZ)
docker compose exec -T cmt python - "$STAMP" <<'PY'
import sqlite3, sys
src = sqlite3.connect("file:/data/cmt.db?mode=ro", uri=True)
import os
tmp, final = f"/backups/cmt-{sys.argv[1]}.db.tmp", f"/backups/cmt-{sys.argv[1]}.db"
dst = sqlite3.connect(tmp)
with dst:
    src.backup(dst)
ok = dst.execute("PRAGMA integrity_check").fetchone()[0]
dst.close()
if ok != "ok":
    os.replace(tmp, tmp + ".failed")  # keep it for diagnosis; rotation ignores it
    raise SystemExit(f"integrity_check: {ok}")
os.replace(tmp, final)  # atomic: only verified backups ever get the final name
print("ok", final)
PY
```

(P3 mounts `/mnt/ssd/cmt/backups` at `/backups`, or adds a `cmt backup` command. Either way the logic stays the same: write to `*.tmp`, verify, then rename atomically. Rotation only considers files named `cmt-<stamp>.db`.)

### Before a migration

Migrate only with `cmt db upgrade` (since P1). If the database exists, it first writes `<data dir>/backups/pre-migration-<UTC stamp>.sqlite3` with the online backup API and checks it with `PRAGMA integrity_check`. Only then does it migrate. If the backup fails, nothing is migrated, the exit code is non-zero and the log has `error_category=STORAGE_ERROR`. The command prints the backup path: record it in the migration PR or the deployment note. A failed migration is recovered by the restore procedure, never by editing the database by hand.

The database file is `cmt.sqlite3` (INC-01-02); the `cmt.db` name in this draft is updated in P3.

### WAL handling

- **Never** copy `cmt.db` with `cp` or `rsync` while the service runs. Recent commits live in `cmt.db-wal`, so the copy would be stale or inconsistent.
- If files must be copied directly (for example a full-disk migration), stop the container first. A clean shutdown checkpoints the WAL and removes it. Copy `cmt.db` only if no `cmt.db-wal` remains. If one does remain, start and stop the service again, or take an online backup instead.
- A backup file made with the online API is a self-contained database. It has no `-wal` file to carry along.

### Rotation policy

| Tier | Frequency | Keep |
|---|---|---|
| Daily | every day, 03:00 local | last 7 |
| Weekly | Sunday's daily copy | last 4 |
| Monthly | first daily copy of the month | last 6 |

- Rotation deletes only files older than the retention **after** a new backup has passed verification.
- A failed backup never triggers rotation, and it raises a system alert from P6 onwards.
- Every new backup is copied off-device.

## Verification

For each new backup:

1. `PRAGMA integrity_check;` returns `ok` (included in the backup script above).
2. Row counts of the main tables are within the expected range compared with the previous backup. History only grows, so a large drop means something is wrong.
3. The backup file size is not zero and not much smaller than the previous one.

## Restore procedure

1. Stop the service: `docker compose stop cmt`.
2. **Verify the chosen backup before using it**, inside the image (no host `sqlite3` needed): `docker compose run --rm --no-deps -v /mnt/ssd/cmt/backups:/backups:ro cmt python -c "import sqlite3,sys; print(sqlite3.connect('file:/backups/'+sys.argv[1]+'?mode=ro', uri=True).execute('PRAGMA integrity_check').fetchone()[0])" cmt-<stamp>.db`. It must print `ok`.
3. **Keep the current state:** move `cmt.db`, `cmt.db-wal` and `cmt.db-shm` into `/mnt/ssd/cmt/quarantine/<timestamp>/`. Never delete them.
4. Copy the verified backup to `/mnt/ssd/cmt/data/cmt.db`. Make sure no stale `-wal` or `-shm` files are left beside it.
5. Fix ownership for the container user, on the directory and the file. SQLite must be able to create `-wal` and `-shm` next to the database: `chown 10001:10001 /mnt/ssd/cmt/data /mnt/ssd/cmt/data/cmt.db`.
6. Start the service with `docker compose up -d cmt`. Then check `docker compose exec cmt cmt healthcheck`, which must exit 0, and confirm the latest observations are present.
7. Record the restore (date, backup used, data window lost) in the P3 retro or an incident note.

## Drill checklist (P3)

- [ ] The backup job runs on schedule and produces a file that passes `PRAGMA integrity_check`.
- [ ] Rotation keeps exactly 7 daily, 4 weekly and 6 monthly copies, and never deletes before verification.
- [ ] The off-device copy exists and matches the local backup's checksum.
- [ ] A full restore runs on a copy of production (or on the Pi during a maintenance window), and the time taken is recorded.
- [ ] After the restore, `cmt healthcheck` exits 0 and the latest history is present up to the backup time.
- [ ] Power-cut simulation (unplug during writes), **on spare media or a copy, never the production SSD**: the database opens cleanly and `integrity_check` returns `ok`.
- [ ] An interrupted backup (kill it mid-copy) leaves only a `*.tmp` file, which rotation ignores.
- [ ] This runbook is updated with real paths and timings, and the `DRAFT` banner is removed.
