# 0005 — Adapter architecture and source health

| | |
|---|---|
| Status | Proposed |
| Date | 2026-12-12 |

## Context
Every source reaches CMT through an adapter. Each adapter is isolated behind a shared interface, and one broken adapter never affects the others ([context §6.2](../context.md#62-boundary-rules)). A source that returns zero items where it normally returns items has failed ([§6.6](../context.md#66-observability-from-phase-0)). Every component states its behaviour under API down, rate limiting, invalid JSON, database locked, disk full, network loss, restart and power loss. Re-running ingestion is always safe ([§6.7](../context.md#67-failure-first-checklist)). Polling is polite: intervals, jitter, backoff and a global concurrency limit sized for the Pi ([§8](../context.md#8-production-target-raspberry-pi)). A source that blocks access is marked `DISABLED`, never worked around ([§10](../context.md#10-source-policy)).

P01 left two importers (TCGdex, curated sealed) that stop on the first failed request, with no health, backoff or budget (TD-010). The first full TCGdex import took 11.4 h and about 43,000 requests. Some limits already exist and stay: `SourceClient` enforces HTTPS only, public addresses only, a timeout, a response-size cap, a redirect cap and a minimum interval between requests (`infrastructure/http.py`). `ErrorCategory` is the closed list of `error_category` values in logs (`infrastructure/logging.py`).

P2 needs one framework for the TCGdex catalog (INC-02-04), the first market source (INC-02-06) and the scheduler (ADR-0006, INC-02-07). It must fix the adapter contract, failure mapping, health, retries and budgets before any of them is built (contract AC-04).

## Decision

### Adapter interface
- One package per source under `infrastructure/sources/<id>/`. Each package exposes one adapter class that satisfies a `SourceAdapter` protocol in `infrastructure/sources/framework.py`:
  - `source_id: str`, the id of its `docs/sources/<id>.md` file (for example `tcgdex`, `tcgdex-market`).
  - `run(ctx: RunContext) -> RunResult`.
- `RunContext` is built by the runner and is the adapter's only way out:
  - `run_id`;
  - a `BudgetedClient`, which wraps the adapter's own `SourceClient` with retries, backoff and budgets (below), so no adapter calls `httpx` directly;
  - the unit of work, for writes;
  - a `should_stop()` check, true after SIGTERM (ADR-0006) or when a budget is spent;
  - an injectable clock and random source, for tests.
- `RunResult` carries `items_seen` (validated records read from the source, list entries included), the per-run counts already logged by the importers, and `stopped_early`.
- Adapters split their work into **units** (a set, a page, a file). Each unit is validated completely, then written in one transaction. A unit committed before a failure stays committed. Writes are idempotent through natural keys and `external_id_mapping` (ADR-0003, ADR-0004), so a rerun repeats nothing.
- Domain packages never import the framework or the adapters (existing import-boundary test).

### Run lifecycle
1. **Gate.** The runner reads the source's health row. A `DISABLED` source returns at once with outcome `SKIPPED_DISABLED`: no client is built and no request is made.
2. **Start.** A new `run_id` (`new_run_id()`); `collector_runs_total{source}` +1; log `collector.run.started`.
3. **Run.** `adapter.run(ctx)` inside `try/except Exception`. `KeyboardInterrupt` and `SystemExit` propagate.
4. **Classify.** Success if the adapter returns, `items_seen > 0` and no budget was hit. Otherwise one `ErrorCategory` (mapping below).
5. **Record.** Health is updated in its **own** transaction, after the run, so a rolled-back unit never rolls back health. On failure, `collector_failures_total{source, error_category}` +1. `adapter_duration_seconds{source}` is always observed. Log `collector.run.completed` or `collector.run.failed` with `run_id`, outcome, category, counts and duration.
6. **Return** the outcome to the caller: the CLI maps failure to exit 1; the scheduler logs it and moves on.

### Mapping of failures to `ErrorCategory`
| Failure | `ErrorCategory` | Retried per request |
|---|---|---|
| Timeout, connection error, DNS failure | `NETWORK_ERROR` | yes |
| HTTP 429 | `RATE_LIMITED` | yes, honouring `Retry-After` |
| HTTP 5xx | `SOURCE_UNAVAILABLE` | yes |
| HTTP 401, 403, other 4xx; redirect off policy; non-public address | `SOURCE_UNAVAILABLE` | no |
| Body over the size cap, undecodable, not valid JSON | `INVALID_PAYLOAD` | no |
| Valid JSON that breaks the data contract (missing field, wrong type, unexpected null) | `SCHEMA_CHANGED` | no |
| Zero items where the source normally returns items | `EMPTY_RESULT` | no |
| Request or time budget spent | `BUDGET_EXCEEDED` (new value) | no |
| Database locked after the engine's busy timeout, disk full, integrity error | `STORAGE_ERROR` | no |
| Missing or invalid source configuration | `CONFIG_ERROR` | no |
| Any other exception | `INTERNAL_ERROR` | no |

P01 importers log contract violations as `INVALID_PAYLOAD`. They move to `SCHEMA_CHANGED` when they are ported (INC-02-04). `INVALID_PAYLOAD` then means the body could not be read at all.

### Zero-items rule
`EMPTY_RESULT` is raised by the parser when a list the source always fills is empty, as P01 already does. The runner also checks it as a backstop: a run that ends with `items_seen == 0` fails with `EMPTY_RESULT`. A quiet delta resync still reads the set lists, so its `items_seen` is never zero. There is no adapter flag to allow an empty run.

### Retries, backoff, jitter and `Retry-After`
- Retries live in `BudgetedClient`, per request, only for the categories marked "yes" above. At most **3 attempts** per request (2 retries).
- Delay before retry *n* (1-based): `d = min(60 s, 2 s × 2^(n−1))`, then **bounded jitter**: `d × U(0.5, 1.0)` from the context's random source. With a fixed seed and clock the sequence is deterministic.
- **`Retry-After`** (seconds or HTTP date) on a 429 or 503 replaces the computed delay when it is longer: `max(Retry-After, d)`. It is never shortened. If it exceeds **300 s** or the time budget left, the run stops with `RATE_LIMITED` instead of sleeping.
- Every attempt counts toward the request budget and increments `provider_requests_total{source}`. Every failed attempt increments `provider_errors_total{source, error_category}`. The client's minimum interval between requests still applies on top.

### Budgets
- Every run has a **request budget** (`max_requests`) and a **time budget** (`max_duration_seconds`). Both come from the source's settings, with defaults in its `docs/sources/<id>.md`. The scheduler (ADR-0006) and the CLI pass the same values. The CLI can raise them with `--max-requests` / `--max-duration` for a manual full import.
- `BudgetedClient` checks both **before** each attempt and between units (`should_stop()`). The time budget is cooperative. One request is bounded by the client timeout and at most the 300 s `Retry-After` wait, so a run overruns its time budget by at most one request.
- A spent budget ends the run as failed, with `BUDGET_EXCEEDED` and `stopped_early = true`. Units committed so far stay. The next run continues where an idempotent rerun naturally does.
- Initial defaults, to be confirmed in each source document: TCGdex delta resync 2,000 requests / 45 min. Market source: set in INC-02-06 from its OD-10 cadence.

### Source health state machine
States are exactly `HEALTHY`, `DEGRADED`, `FAILED`, `DISABLED`. A source with no row yet is treated as `HEALTHY`.

| From | Event | To | System event (log, system family) |
|---|---|---|---|
| any but `DISABLED` | successful run | `HEALTHY`, counter reset to 0 | `SOURCE_RECOVERED` if the previous state was `DEGRADED` or `FAILED` |
| `HEALTHY` | failed run (counter → 1) | `DEGRADED` | `SOURCE_DEGRADED` |
| `DEGRADED` | failed run, counter reaches **3** | `FAILED` | `ADAPTER_FAILING` |
| `FAILED` | failed run | `FAILED` | `ADAPTER_FAILING` again every 3 further failures (not on every run) |
| any | **access blocked**: HTTP 401 or 403 in **2 consecutive** runs | `DISABLED` (`disabled_reason = ACCESS_BLOCKED`) | `SOURCE_DISABLED` |
| any | Owner disables (config `enabled: false`) | `DISABLED` (`disabled_reason = OWNER`) | `SOURCE_DISABLED` |
| `DISABLED` | Owner re-enables (config, or `cmt sources enable <id>` if added later) | `HEALTHY`, counter reset | `SOURCE_RECOVERED` |

- Every failure category counts, including `STORAGE_ERROR` and `INTERNAL_ERROR`. Health answers "is collection from this source working?", and the event carries the category, so P6 can route CMT-side faults differently.
- **Recovery** is automatic for `DEGRADED` and `FAILED`: the scheduler keeps running them at their normal interval, and one successful run returns them to `HEALTHY`. `DISABLED` is never left automatically (§10).
- System events use `system.<TYPE>` log event names with a `system_event` field. They never use a §5.6 market or discovery type, and nothing is delivered in P2 (delivery is P6).

### Isolation
- The runner catches every `Exception` from one adapter run, maps it, records it and returns. The caller (scheduler or CLI) never sees an adapter exception.
- Each adapter gets its own `SourceClient` (own rate limiter and connection pool) and its own `RunContext`. Adapters share no mutable state except the database (writes serialized, ADR-0006) and the in-process metrics, which are thread-safe.
- A hung request is bounded by the client timeout. A run cannot be killed from outside, so isolation from hangs relies on the timeout plus the cooperative budget checks.

### Persisted
One table, `source_health`, created by one reversible migration (INC-02-03):
- `source_id` (primary key), `state`, `consecutive_failures`;
- `last_attempt_at`, `last_success_at`, `last_failure_at`, `last_failure_category`;
- `disabled_reason` (nullable), `state_changed_at`, `updated_at` (UTC, timezone-aware).

The scheduler reads `last_attempt_at` for its missed-run policy (ADR-0006). That is why each schedule maps to exactly one `source_id`. `cmt sources status` prints these rows as JSON.

### Not persisted
- **Raw payloads**: not stored in P2. Retention and pruning are P3 (§6.4).
- **Observations**: built and validated in memory, never stored in P2 (P3 observation store).
- **Per-run history**: logs only (`run_id`, counts, duration). No run table. Metrics stay in process memory (TD-004; PSC-06 adds the periodic `metrics_snapshot` log).

## Alternatives
- **Keep each importer self-contained, adding retries and health in each one.** Rejected: duplicated logic per source; one source could forget the zero-items rule, budgets or the `DISABLED` gate.
- **A third-party retry library (`tenacity`, `backoff`) or an `httpx` retry transport.** Rejected: a new dependency for about 40 lines. It also does not know our budgets or `Retry-After` cap. `httpx`'s transport retries cover connection errors only.
- **An async (`asyncio`) adapter interface.** Rejected for P2: all current code and the `SourceClient` are synchronous. Sources are polled sequentially and politely, so concurrency inside one source buys nothing. Revisit if a source needs many parallel requests.
- **Health derived from logs or metrics instead of a table.** Rejected: metrics are lost on restart (TD-004), and health must survive restarts (AC-07).
- **Automatic `DISABLED` after N failures of any kind.** Rejected: an outage would need the Owner to re-enable the source. Only an access block, which §10 requires to be respected, disables automatically.
- **Partial-success outcome (`PARTIAL`).** Rejected: a run that cannot finish is a failure. Committed units are kept and the idempotent rerun completes them, so no extra state is needed.

## Consequences
- Easier:
  - a new source is one package plus its contract and fixtures;
  - backoff, budgets, the zero-items rule and the `DISABLED` gate are tested once, in the framework (AC-06);
  - health and metrics are uniform (AC-07).
- Harder:
  - the TCGdex importer must be restructured into units on `RunContext` (INC-02-04);
  - a full TCGdex import now needs an explicit raised budget;
  - contract errors change category from `INVALID_PAYLOAD` to `SCHEMA_CHANGED` (log readers and tests adjust).
- Follow-up:
  - INC-02-03: the framework, `BudgetedClient`, `source_health` migration and `cmt sources status`;
  - `ErrorCategory.BUDGET_EXCEEDED`, and the system events `SOURCE_DEGRADED`, `ADAPTER_FAILING`, `SOURCE_RECOVERED`, `SOURCE_DISABLED`;
  - the threat-model "External responses" row moves to `implemented (P2)`;
  - each source document states its budget defaults.

## Revisit conditions
- A source needs parallel requests or streaming (a large file over the client size cap, for example a 16 MB Cardmarket price guide). The interface or the client limits change then, in a Lane A change.
- More than 5 sources, or a source polled more often than every 15 minutes. Then the thresholds (1 → `DEGRADED`, 3 → `FAILED`) and the in-memory per-run history are reviewed.
- A run overruns its time budget by more than one request timeout in production logs.
- P6 delivers system alerts and needs a stored event or run history.
- An `ACCESS_BLOCKED` disable fires on a transient 403 (false positive) more than once.
