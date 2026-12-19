# Architecture

Refines [context §6](context.md#6-architecture) (module map, boundary rules, data quality, storage, alerting, observability, failure-first checklist) and [§11](context.md#11-repository-structure) (repository layout). The context wins on conflict; significant changes go through an ADR in [`adr/`](adr/).

## Error categories

Closed enum `ErrorCategory` in `src/card_market_tracker/infrastructure/logging.py` (AC-09). Every log record at ERROR or above carries one; a missing or unknown value becomes `INTERNAL_ERROR`. Adding a category is a code change plus a row here.

| Category | Meaning | Typical cause (context §6.7) |
|---|---|---|
| `CONFIG_ERROR` | Settings are missing or invalid; the CLI exits with code 2 | Bad `CMT_*` variable or `.env` value |
| `NETWORK_ERROR` | The network failed before a response arrived | Network loss, DNS, timeout |
| `SOURCE_UNAVAILABLE` | The source answered but cannot serve | API down, 5xx, maintenance, source `DISABLED` |
| `RATE_LIMITED` | The source refused because of rate limits | 429, quota exhausted |
| `ACCESS_BLOCKED` | The source refused us access; two runs in a row mark it `DISABLED`, never worked around (§10, [ADR-0005](adr/0005-adapter-architecture.md)) | 401, 403, anti-bot challenge |
| `INVALID_PAYLOAD` | The response cannot be parsed or fails validation | Invalid JSON, absurd values |
| `SCHEMA_CHANGED` | The response parses but its shape or semantics changed | HTML/selector change, currency or stock-semantics change |
| `EMPTY_RESULT` | A parser found zero items where items are expected (a failure, §6.6) | Silent layout change, blocked page |
| `BUDGET_EXCEEDED` | A run spent its request or time budget and stopped; committed units stay ([ADR-0005](adr/0005-adapter-architecture.md)) | Full resync on a delta budget, slow source |
| `STORAGE_ERROR` | Local persistence failed | Database locked, disk full |
| `ALERT_DELIVERY_FAILED` | An alert could not be delivered | Telegram down |
| `HEALTHCHECK_FAILED` | `cmt healthcheck` found the process unhealthy | Data directory missing or not writable |
| `INTERNAL_ERROR` | Anything else, including bugs | Unhandled exception |

## Logging and metrics

- Logs: one JSON line per record on stderr with `ts` (UTC, ISO-8601), `level`, `logger`, `event`, `run_id` and any extra fields; one `run_id` per CLI invocation. Secrets are `SecretStr` and render as `**********`.
- Logging rules that keep secrets out of logs:
  - Never log a pydantic `ValidationError` as-is (`str(exc)`, `log.exception`): it contains the input values. Log the field names, e.g. `exc.errors(include_input=False)`.
  - The JSON handler sits on the root logger, so third-party loggers reach it. A library that logs URLs or headers containing secrets (for example `httpx`/`httpcore` logging the Telegram bot URL) must be set to `WARNING` or redacted in the increment that introduces it.
- Metrics: the §6.6 baseline catalog lives in memory in `infrastructure/metrics.py`. There is no exporter: `cmt run` logs every metric with its samples as one `metrics_snapshot` event every 15 minutes (PSC-06, ADR-0006); counters restart at zero with the process.
- Source clients: `httpx`/`httpcore` loggers are set to `WARNING` by `configure_logging`, so request URLs and headers never reach the logs.

## Catalog (P01)

- **Domain** (`catalog/`): entities, closed enums, natural-key normalization, repository protocols, `CatalogRepositories` and the `UnitOfWork` protocol. Identity per [ADR-0003](adr/0003-canonical-identity.md). It imports nothing outside the domain, not even `normalization` (`test_catalog_does_not_import_normalization`).
- **Matching** (`normalization/`): `matching.py` is the pure, read-only ADR-0004 engine over source-neutral inputs; `catalog_service.py` applies its outcomes in the caller's transaction ([ADR-0004](adr/0004-matching-strategy.md)). A link from the entity's authority source (per entity type and language) also updates its non-key attributes: name and release date, plus rarity for a single or MSRP for a sealed product; a missing value never clears a stored one, and `updated_at` (migration `0005`) moves only on a real change. Other sources never change them. A TCGdex set is named by the first language present in the run (`en`, else `es`): only that record updates the set (Owner, 2026-12-12).
- **Sources** (`infrastructure/sources/<source>/`): the data contract's Pydantic models, the mapper to match inputs and the importer. `infrastructure/sources/authorities.py` holds the catalog authorities each `docs/sources/` file declares. TCGdex: [`catalog-tcgdex-v1.md`](data-contracts/catalog-tcgdex-v1.md); curated sealed products (OD-02): [`catalog-sealed-curated-v1.md`](data-contracts/catalog-sealed-curated-v1.md). `infrastructure/sources/catalog_import.py` holds what importers share (`CatalogImportError`, metric lookup).
- **Outbound HTTP** (`infrastructure/http.py`): one `SourceClient` per source with HTTPS only, TLS verification, timeout, maximum body size, honest User-Agent, minimum interval between requests, and redirects checked against private, loopback and link-local addresses.
- **Import flow:** for each set, fetch and validate every payload (set detail and each card, `en` then `es`), then apply the whole set in one `BEGIN IMMEDIATE` transaction. A contract or network failure stops the run and writes nothing for that set. Counts per set and per run are logged with the `run_id`; `cmt catalog import --source tcgdex` runs this flow as `TcgdexAdapter` (`infrastructure/sources/tcgdex/adapter.py`) on the framework below, one set per unit with the `stop` policy; `provider_requests_total`, `provider_errors_total`, `products_processed_total`, `new_products_detected_total` and `adapter_duration_seconds` are updated. The curated sealed import validates every file first, then applies all entries in one transaction.

## Source adapters and health (P02)

Per [ADR-0005](adr/0005-adapter-architecture.md) and [ADR-0006](adr/0006-scheduling.md).

- **Configuration:** `config/sources.toml` (`CMT_SOURCES_FILE` overrides the path) holds per-source budgets, scheduled and manual, the schedules, the backup schedule (`[maintenance.backup.schedule]`), and the `[scheduler]` table. It is validated by `infrastructure/sources/config.py`; a missing or invalid file is `CONFIG_ERROR`, exit 2, before any request. The image ships it (`COPY config/`).
- **Framework** (`infrastructure/sources/framework.py`): a `SourceAdapter` returns a `RunResult` from `run(ctx)`. `Runner.run` gates on health (`DISABLED` → `SKIPPED_DISABLED`, no client built) and on the host (below), writes `last_started_at`, calls the adapter inside `try/except`, classifies the outcome (`RunOutcome`: `SUCCEEDED`, `FAILED`, `SKIPPED_DISABLED`, `ABORTED_SHUTDOWN`), records health in its own transaction and always returns. Zero `items_seen` is `EMPTY_RESULT`. `ctx.unit(name)` contains unit-scoped failures (`INVALID_PAYLOAD`, `SCHEMA_CHANGED`, `EMPTY_RESULT`) under the adapter's `continue` or `stop` policy; every other category ends the run. The run log nests the adapter's counts under `counts`: what was committed when the run ended, also after an exception (`ctx.progress`, ADR-0010 section 8.3). `stop_on_signals` makes SIGINT and SIGTERM set the run's stop event, so a manual run ends `ABORTED_SHUTDOWN` and is still recorded.
- **Requests** (`infrastructure/sources/budget.py`): the runner wraps each run's `SourceClient` in a `BudgetedClient`. At most 3 attempts per request, only for network errors, 429 and 5xx; delay `2 s * 2^(n-1) * U(0.5, 1.0)` from the run's seeded random source; a `Retry-After` (seconds or HTTP date) longer than that replaces it. A `Retry-After` over 300 s or over the time left ends the run `RATE_LIMITED` and sets `next_allowed_at = now + min(Retry-After, 24 h)`; until then the runner refuses every source on that host (`RATE_LIMITED`, no request, health unchanged). The request budget (every attempt and redirect hop) and the time budget (monotonic) are checked before each attempt and by `ctx.check_stop()`; a spent budget is `BUDGET_EXCEEDED`. Every wait (backoff, `Retry-After`, minimum interval) is on the run's stop event.
- **Source client limits** (`infrastructure/http.py`): a 30 s total deadline per request, redirects and body read included; clients of one host share one minimum-interval limiter (`HOST_LIMITER`).
- **Single writer** (`infrastructure/db/write_lock.py`): every write transaction (`SqlUnitOfWork`, `SqlSourceHealthStore.update`) takes one in-process `threading.Lock` with a 30 s timeout (a nested write on one thread times out too) (`StorageLockError`, `STORAGE_ERROR`). The write commands (`db upgrade`, `catalog import`, `sources enable|disable`) hold the cross-process lock on `<data dir>/cmt.writer.lock` and exit 1 with `STORAGE_ERROR` while another writer holds it; read-only commands never take it.
- **Health** (`infrastructure/sources/health.py`, table `source_health`, migration `0004`): states `HEALTHY`, `DEGRADED` (1 failure), `FAILED` (3), `DISABLED` (the second `ACCESS_BLOCKED` run on its host with no success in between, or the Owner). One success returns `DEGRADED` or `FAILED` to `HEALTHY`; only `cmt sources enable` leaves `DISABLED`. Transitions log `system.SOURCE_DEGRADED`, `system.ADAPTER_FAILING` (at 3, then every 3), `system.SOURCE_RECOVERED`, `system.SOURCE_DISABLED` and `system.SOURCE_ENABLED`, with a `system_event` field; nothing is delivered in P2.
- **Host blocking** ([ADR-0010](adr/0010-runtime-amendments.md) section 1; `SOURCE_HOSTS` in `health.py`): both TCGdex sources share `api.tcgdex.net`, so what one is told holds for the other. The state of a host is derived from the `source_health` rows of its sources: blocked while one is `DISABLED` by `ACCESS_BLOCKED`, deferred until the latest `next_allowed_at`. One 401 or 403 sets `next_allowed_at` 24 h ahead. A refused start logs `collector.run.host_blocked` or `collector.run.deferred`, with `host` and `blocked_by`. A run already in flight stops before its next request, through a pause on the shared limiter (`HostLimiter.pause`), and ends `RATE_LIMITED` with only `last_finished_at` written. `cmt sources enable <id>` ends the deferrals of the whole host, but lifts a block only on the source named.
- **Metrics and logs:** `collector_runs_total{source}`, `collector_failures_total{source, error_category}`, `adapter_duration_seconds{source}`; `SourceClient` keeps counting `provider_requests_total` and `provider_errors_total{category}`. `collector.run.started`, `.completed`, `.failed`, `.aborted`, `.skipped` and `.deferred` carry the `run_id` as a field; `collector.retry_after.capped` logs a `Retry-After` above 24 h.

- **Skip rule** (TCGdex, TD-015): each stored set records a fingerprint, its `cardCount.total` per language from the set lists, in `source_unit_state` (migration `0006`), in the same transaction as the set. The scheduled delta resync skips a set whose fingerprint is unchanged, so a quiet night costs the two set lists and a run stopped by `BUDGET_EXCEEDED` continues in its next resume. The manual import never skips; a `--set` import records no fingerprint.

## Market prices (P02)

- **Contract:** `infrastructure/sources/tcgdex/pricing.py` ([market-tcgdex-market-v1](data-contracts/market-tcgdex-market-v1.md)): `Decimal` EUR prices in cents, each tagged with a §5.5 `PriceType` (`observations/prices.py`).
- **Adapter** (`infrastructure/sources/tcgdex/market.py`, source `tcgdex-market`, policy `continue`, one card per unit): reads each card of a set once, in the first catalog language listing it; maps each priced printing to canonical products through the TCGdex catalog's mapping (read only, every language: option A) or queues it as a candidate under `tcgdex-market` (`SET_NOT_FOUND`, `NO_MATCH`, `INCOMPLETE_KEY`, `AMBIGUOUS`); normalizes into `MarketObservation` (`observations/market.py`) and stores it (next section), one transaction per card. Counts per run: `stored`, `unchanged`, `conflicting`, `sibling_mismatches`, `flagged`, `lasting_moves`, next to the card and printing counts; `observations_created_total{source}` counts stored rows and `anomalies_flagged_total{source}` the flagged ones. A printing that had prices on a product and stops resolving logs `market.printing.unlinked` once (the one exception is in the data contract). A price dated more than 10 minutes after its fetch, or a wrong mapping, fails its card as `INVALID_PAYLOAD`; changed terms fail it as `SCHEMA_CHANGED`. No price in the whole run is `EMPTY_RESULT`.
- **Daily guard** ([ADR-0010](adr/0010-runtime-amendments.md) section 2, OD-07): within one data folder, the source answers for each card at most once per fetch day (the UTC date of the request). `source_unit_state` holds a mark `card:<id>` once the source has answered, whatever happens after, and `set:<code>` once every listed card is marked or the listing failed. Marked units are skipped without a request, in every run, manual ones included. No answer (network, 5xx, 429, 401/403, spent budget, stop) leaves no mark, so a resume asks again. The listing is a unit of its own: an unknown set is a counted failure and the others go on. A mark dated later than tomorrow is ignored (`market.guard.future_mark`).

## Observation store (P03)

Per [ADR-0008](adr/0008-observation-storage.md). `cmt market fetch` writes to it.

- **Interface** (`observations/store.py`): `ObservationRepository` (`anchors`, `history`, `append`), the stored types and `MarketUnitOfWork`, whose repositories are the catalog ones plus `observations`. `catalog/` does not import it.
- **Tables** (migration `0007`): `market_series` (one owner, a product or a candidate, and one key: source, price type, window) and `market_snapshot` (one value per series and UTC day of `observed_at`, `WITHOUT ROWID`), plus the lookup tables `price_type` and `anomaly_reason`. Rows are only inserted.
- **Logical series** (`infrastructure/db/observations.py`, the only code that knows the rule): the owner's own series, its language siblings' language-agnostic ones, and those of the candidates linked to them. The writer's same-day comparison, the anomaly reference and every read use it.
- **`append`** returns `stored`, `unchanged` or `conflicting`; a stored value is never replaced. It refuses a product that is not the anchor and a candidate that is not `OPEN`. A currency or VAT basis that differs from any stored series of the logical one, or a language scope that differs from the owner's own series, is a `SeriesMismatchError`.
- **Reading** (`observations/history.py`, P03 AC-07): `PriceHistory.prices` returns a product's logical series, filtered by source, price type, window and UTC days, plus the latest value of each with its age. Flagged values are left out unless asked for; a flagged value that holds a day leaves that day empty. This interface is the only way in for clients ([context §6.2](context.md#62-boundary-rules)): `cmt history` today, a dashboard later; none of them touches the tables. `read_history(engine)` opens it on one short read transaction and takes no lock, so it works while `cmt run` writes.
- **Anomaly check** (`observations/anomaly.py`, ADR-0008 §7): a pure function the adapter calls before each `append`, with the last 30 days of the logical series. It returns the verdict stored with the value (flag and reason, reference, lasting move) and never changes the amount. A flagged price does not fail its card.

## Scheduler (P02)

Per [ADR-0006](adr/0006-scheduling.md), amended by [ADR-0010](adr/0010-runtime-amendments.md) sections 1 to 5; `cmt run` is the container `CMD` (`cli/run.py`, loop in `infrastructure/sources/scheduler.py`).

- **Start-up checks**, in order: config valid (an enabled schedule needs an adapter; the market schedule also needs a watchlist and a window that fits in one UTC day), data dir writable, clock not behind the latest `source_health.updated_at` (waits at most 15 min, measured on the monotonic clock, then `scheduler.clock_check_expired`), database at head, writer lock taken. A failed check never exits: `scheduler.not_ready` at ERROR every 5 minutes, recheck every 60 s. Then interrupted runs (started, never finished) are recorded `FAILED` / `INTERNAL_ERROR`, reason `interrupted`, and `scheduler.ready` is logged.
- **Planning:** `daily` (`at`, UTC) or `interval` (anchored at 2026-01-01 00:00 UTC) due times, plus a fresh uniform offset in `[-jitter, +jitter]`. Each due time has one period, from the due time minus jitter to the next one; the market's period is the UTC day of its due time, and it starts no later than 23:30 UTC (24:00 minus its time budget).
- **Done:** a period is done when nothing is missing (catalog: a success since the due time minus jitter; market: every watchlist set marked that day; backup: a verified daily copy), or when it is closed. A manual run that did the work counts; a manual `--set` covers only that set.
- **Attempts:** at most 4 per period, counted in `schedule_state` (migration `0008`) when the run passes the gate, so a restart cannot reset them. A failure worth repeating (network, 5xx, storage, internal, budget, interrupted, aborted) is resumed after 10, 30 and 90 minutes; a refusal, a long `Retry-After` or a failure that would repeat closes the period. Work left undone logs `schedule.period_lost` with what is missing.
- **Catch-up:** a missed or interrupted period runs 60 s after start-up plus `[0, +jitter]` (the backup: 15 min), or at once on wake. The market catches up only on its own day; a catalog that never ran waits for its next due time.
- **Holds**, checked at each due time and never counted as attempts: a blocked host (`schedule.host_blocked`), a deferred one (`schedule.deferred`, planned at its release), and, for the market, a clock that is still behind after `scheduler.clock_check_expired` (`market.clock_blocked`, checked again every 10 minutes).
- **Loop:** the main thread wakes at least every 60 s and recomputes from the wall clock; runs execute in a thread pool of `max_concurrent_runs` (default 2); a source still running when it comes due again is skipped (`schedule.skipped_overlap` with the running `run_id`). Each run goes through the `Runner` with the scheduled budget; the TCGdex job is the delta resync.
- **Shutdown:** SIGTERM or SIGINT sets the stop event that every run checks; queued runs are cancelled; running ones get `shutdown_grace_seconds` (35 s), then exit 0 (`scheduler.stopped`), or `scheduler.shutdown.forced` and `os._exit(1)`. Compose `stop_grace_period` is 45 s.
- **Maintenance jobs** ([ADR-0010](adr/0010-runtime-amendments.md) section 5), today only `maintenance.backup`: no source, no health row, no request. Everything else is as for a source job.
- **Runbook:** [`runbooks/scheduler.md`](runbooks/scheduler.md) (first deployment, writes while the service runs).

## Persistence

- SQLite per [ADR-0002](adr/0002-sqlite-wal-for-mvp.md): `infrastructure/db/engine.py` applies the PRAGMAs on every connection; writers that read first use `BEGIN IMMEDIATE` (`execution_options(**IMMEDIATE)`).
- Schema changes only through Alembic (`infrastructure/db/migrations/`). Models in `infrastructure/db/models.py`, repositories in `repositories.py`, `SqlUnitOfWork` in `unit_of_work.py`.

## Backups (P03)

`infrastructure/db/backup.py`, per [ADR-0010](adr/0010-runtime-amendments.md) section 5; used by the daily job and by `cmt backup`. Folder: `CMT_BACKUP_DIR`, by default `<data dir>/backups`; one folder per database.

- **Create:** online backup API to a `.tmp` file, `integrity_check`, row counts of `market_series` and `market_snapshot` not below those of the newest backup that still passes its own `integrity_check` (a damaged one is renamed to `*.damaged`), atomic rename, then rotation. Any failure deletes only its own `.tmp` file and logs `backup.failed` with a `reason` (`io`, `integrity_check`, `history_shrank`, `internal`).
- **Rotation** (`copies_to_delete`, a pure function of the file names): 7 daily, 4 weekly, 6 monthly and 3 pre-migration copies, counted by UTC day and never by age; today's copies all stay until the day is over. Unknown file names are never touched.
- **After a restore** the Owner creates the marker file `history-reset`: the next backup accepts fewer rows, logs `backup.history_reset`, removes the marker and rotates nothing.
- **Lock:** `cmt.backup.lock` in the backup folder, taken by every command and job that adds or deletes copies, `cmt db upgrade` included. The writer lock is not needed, because nothing here writes the database.
- **Runbook:** [`runbooks/backup-restore.md`](runbooks/backup-restore.md) (restore steps, log events).

## CLI

| Command | Does | Exit codes |
|---|---|---|
| `cmt --version` | prints the version | 0 |
| `cmt run` | the scheduler, until SIGTERM; holds the writer lock; waits (never exits) while a start-up check fails | 0 after a clean stop, 1 forced stop, 2 bad settings |
| `cmt healthcheck` | JSON health status | 0 healthy, 1 unhealthy, 2 config |
| `cmt db upgrade` | backs up an existing database, checks it, migrates to head; holds the writer lock | 0, 1 `STORAGE_ERROR` |
| `cmt db current` | prints the current revision | 0, 1 |
| `cmt backup create` | makes a verified backup, then rotates the old ones; works while the service runs | 0, 1 `STORAGE_ERROR` (or `INTERNAL_ERROR`) |
| `cmt backup verify <file>` | checks a copy (`integrity_check`, a CMT revision, row counts) without changing it or its folder | 0, 1 `STORAGE_ERROR` |
| `cmt catalog import --source tcgdex [--set <id>] [--max-requests <n>] [--max-duration <s>]` | imports sets and singles (`en`, `es`) through the adapter framework with the manual budget of `config/sources.toml`, or the one given for this run; needs a database at head | 0; 1 with the failure's `error_category` (`RATE_LIMITED` while its host is deferred, `ACCESS_BLOCKED` while another source on it is blocked), when the source is `DISABLED`, or on Ctrl-C/SIGTERM (`ABORTED_SHUTDOWN`); 2 on a missing or invalid sources file |
| `cmt catalog import --source curated-sealed` | imports the sealed products of `<data dir>/catalog/sealed/*.json` ([contract](data-contracts/catalog-sealed-curated-v1.md)); import the TCGdex sets first | 0, 1 with the failure's `error_category`, 2 with `--set` |
| `cmt market fetch --source tcgdex-market [--set <code>] [--max-requests <n>] [--max-duration <s>]` | fetches, validates and maps market prices (without `--set`: the source's `watchlist`) with the manual budget or the one given, skipping what was already fetched today (`"status": "skipped"` when nothing is left), and stores one value per price and day; unmatched printings go to the review queue with their prices; holds the writer lock | 0; 1 with the failure's `error_category` (`EMPTY_RESULT` when no price at all); 2 `CONFIG_ERROR` |
| `cmt history show --product <id> [--price-type <type>] [--window <days>\|none] [--from <day>] [--to <day>] [--include-anomalies]` | prints a product's stored prices as JSON, per series: the values of the range, oldest first, and the latest value with its age. Amounts are decimal strings; days are UTC, both ends included. Reads only, so it works while the service runs; needs a database at head | 0, also with no prices; 1 `STORAGE_ERROR`; 2 `CONFIG_ERROR` for an unknown product, or a plain usage message for a bad argument |
| `cmt sources status` | JSON health per configured source, with the schedule flag, its host and the source that blocks it (`host_blocked_by`) as separate fields; needs a database at head | 0, 1 `STORAGE_ERROR`, 2 `CONFIG_ERROR` |
| `cmt sources enable\|disable <id>` | leaves or enters `DISABLED` (reason `OWNER`); `enable` also clears `next_allowed_at` on every source of the host; logs the system event | 0, 1 `STORAGE_ERROR`, 2 unknown source or `CONFIG_ERROR` |
