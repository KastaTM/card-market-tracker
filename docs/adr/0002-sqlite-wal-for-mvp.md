# 0002 — SQLite in WAL mode for the MVP

| | |
|---|---|
| Status | Accepted |
| Date | 2026-12-07 |

## Context
CMT keeps its own price history on a Raspberry Pi with limited CPU and RAM, local storage, a home network and possible power cuts ([context §8](../context.md#8-production-target-raspberry-pi)). The workload is small: a few collector runs per hour, low write volume, a handful of readers (CLI, Telegram, later a dashboard) and one maintainer. History is the main asset: losing or corrupting it is the worst failure. [Context §7](../context.md#7-technology-stack) already decides SQLite for the MVP with SQLAlchemy 2.x and Alembic, and allows PostgreSQL only with an ADR and a real need.

## Decision
- Use **SQLite** as the only database for the MVP (through the end of P8), stored on the USB SSD.
- Open every connection with these settings:
  - `PRAGMA journal_mode=WAL`, so readers never block the writer.
  - `PRAGMA synchronous=FULL`: committed transactions survive power loss, at a write cost that is negligible at our volume.
  - `PRAGMA foreign_keys=ON`.
  - A `busy_timeout` of a few seconds.
- **A single writer process.** All writes go through one process with serialized writes. The scheduler design (P2 ADR) must respect this.
- Schema changes go only through reversible Alembic migrations.
- WAL checkpoints: keep SQLite's automatic checkpoint (`wal_autocheckpoint`, 1000 pages) and avoid long-lived read transactions, which stop checkpoints and let the WAL grow. Readers open short transactions.
- Back up with the SQLite online backup API and rotation, as described in the [backup runbook](../runbooks/backup-restore.md).

## Alternatives
- **PostgreSQL:** concurrent writers, richer types, mature tooling. But it means another always-on service on the Pi (RAM, upgrades, separate backups) with no workload that needs it. Rejected for the MVP and kept as the upgrade path.
- **SQLite with the rollback journal (default):** simpler, but a writer blocks readers and readers block the writer, which suits a 24/7 collector badly. Rejected.
- **DuckDB:** excellent for analytics, but designed for analytical batch work rather than many small transactional writes, and it allows a single read-write process per file. Possible later for analytics exports (P9 and later).
- **Flat files (CSV/Parquet):** no transactions, no constraints, and easy to corrupt partially. Rejected.

## Consequences
- No database server to run: the backup is a single file, and the database works the same in tests, on Windows and on the Pi.
- Only one process may write. Parallel collectors must hand their results to a single writer.
- The data directory must be on the SSD, and WAL files must never be copied by hand while the service runs (see the runbook).
- `synchronous=FULL` trades a little write latency for durability, which is the right trade for this asset.
- Moving to PostgreSQL later means a migration project. SQLAlchemy and Alembic keep that possible.

## Revisit conditions
- `database is locked` errors (category `STORAGE_ERROR`) show up in normal operation after the busy timeout is tuned.
- A real need for several concurrent writers or several hosts appears, for example collectors on separate machines.
- The database grows beyond what the Pi can back up within the nightly window, or queries for analytics (P9) become too slow on SQLite.
- A dashboard (P10) needs concurrent access patterns that SQLite cannot serve.
