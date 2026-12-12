# 0005 — Adapter architecture and source health

| | |
|---|---|
| Status | Accepted |
| Date | 2026-12-12 |

## Context
Every source reaches CMT through an adapter. Each adapter is isolated behind a shared interface, and one broken adapter never affects the others ([context §6.2](../context.md#62-boundary-rules)). A source that returns zero items where it normally returns items has failed ([§6.6](../context.md#66-observability-from-phase-0)). Every component states its behaviour under API down, rate limiting, invalid JSON, database locked, disk full, network loss, restart and power loss. Re-running ingestion is always safe ([§6.7](../context.md#67-failure-first-checklist)). Polling is polite: intervals, jitter, backoff and a global concurrency limit sized for the Pi ([§8](../context.md#8-production-target-raspberry-pi)). A source that blocks access is marked `DISABLED`, never worked around ([§10](../context.md#10-source-policy)).

P01 left two importers (TCGdex, curated sealed) that stop on the first failed request, with no health, backoff or budget (TD-010). The first full TCGdex import took 11.4 h and about 43,000 requests. Some limits already exist in `SourceClient` (`infrastructure/http.py`) and stay:
- HTTPS only and public addresses only;
- a per-operation timeout of 10 s, a response-size cap and a redirect cap;
- a minimum interval between requests;
- it counts `provider_requests_total` and `provider_errors_total{category}`.

`ErrorCategory` is the closed list of `error_category` values. Its meanings are fixed in [ARCHITECTURE](../ARCHITECTURE.md), ADR-0004 and the v1 data contracts:
- `INVALID_PAYLOAD`: the response cannot be parsed or fails validation;
- `SCHEMA_CHANGED`: the response parses, but its shape or semantics changed.

P2 needs one framework for the TCGdex catalog (INC-02-04), the first market source (INC-02-06) and the scheduler (ADR-0006, INC-02-07). It must fix the adapter contract, failure mapping, health, retries and budgets before any of them is built (contract AC-04). Its persisted columns are fixed here, so INC-02-03 needs only one migration.

## Decision

### Adapter interface
- One package per source under `infrastructure/sources/<id>/`. Each package exposes one adapter class that satisfies a `SourceAdapter` protocol in `infrastructure/sources/framework.py`:
  - `source_id: str`, the id of its `docs/sources/<id>.md` file;
  - `run(ctx: RunContext) -> RunResult`.
- `RunContext` is built by the runner and is the adapter's only way out:
  - `run_id`;
  - a `BudgetedClient`, which wraps the adapter's `SourceClient` with retries, backoff, budgets and stop checks. No adapter calls `httpx` or sleeps on its own;
  - the unit of work, for writes;
  - `unit(name)`, a context manager per unit of work (below);
  - `check_stop()`, which raises `RunStopped(reason)` when a stop was requested;
  - an injectable wall clock, monotonic clock and random source, for tests.

  Run parameters (delta or full, `--set`) are passed to the adapter's constructor, not through `RunContext`.
- `RunResult` carries:
  - `items_seen`: validated records read from the source, list entries included;
  - `units_done`, `units_skipped`, `units_failed`;
  - the per-run counts the importers already log.
- **Units.** Adapters split their work into units (a set, a page, a file). Each unit is validated completely, then written in one transaction under the write lock (ADR-0006). A unit committed before a failure stays committed. Writes are idempotent through natural keys and `external_id_mapping` (ADR-0003, ADR-0004).
- **Unit failure policy.** Each adapter declares `on_unit_failure`: `continue` (the default for new adapters) or `stop`.
  - The TCGdex catalog adapter keeps `stop` in P2, with its unit being the P01 per-set batch (both languages). P01 stops a run at the first failed set and rolls that set back, and its tests assert that (AC-08, "P01 tests unchanged").
  - A switch to `continue` is a later Lane A change that updates those tests.
- **Skip rule.** Each adapter declares how it skips units already done, so a rerun after `BUDGET_EXCEEDED` makes progress instead of starting over. For example, the TCGdex delta resync skips sets whose `cardCount` is unchanged (SPIKE-02-01).
- Domain packages never import the framework or the adapters (existing import-boundary test).

### Run lifecycle
Outcomes are a closed enum `RunOutcome`: `SUCCEEDED`, `FAILED`, `SKIPPED_DISABLED`, `ABORTED_SHUTDOWN`. Stop reasons are a closed enum `StopReason`: `SHUTDOWN`, `REQUEST_BUDGET`, `TIME_BUDGET`.

1. **Gate.** The runner reads the source's `source_health` row.
   - A `DISABLED` source returns `SKIPPED_DISABLED` at once: no client is built and no request is made.
   - The CLI prints the reason and exits 1.
2. **Start.**
   - A new `run_id` (`new_run_id()`).
   - `last_started_at` is written in its own transaction. If that write fails, the run does not start: the outcome is `FAILED` with `STORAGE_ERROR`.
   - `collector_runs_total{source}` +1, and `collector.run.started` is logged.
3. **Run.** `adapter.run(ctx)` runs inside `try/except Exception`.
   - The CLI and `cmt run` install the same handler for SIGINT and SIGTERM. It sets the stop event, so Ctrl-C or `docker compose stop` during a manual run ends it as `ABORTED_SHUTDOWN` and still records it.
   - `SystemExit` propagates.
4. **Classify.** The runner classifies on its own state, never on the adapter's word alone:
   - a stop was requested with reason `SHUTDOWN` → `ABORTED_SHUTDOWN`, even if the adapter returned normally;
   - a budget stop → `FAILED` / `BUDGET_EXCEEDED`;
   - a run-scoped exception (below) → `FAILED` with its category;
   - the adapter returned, but `units_failed > 0` → `FAILED` with the first unit's category;
   - the adapter returned, but `items_seen == 0` → `FAILED` / `EMPTY_RESULT`;
   - otherwise → `SUCCEEDED`.
5. **Record.** Health is updated in its own transaction, under the write lock:
   - `last_finished_at` is written for every started run, that is every outcome except `SKIPPED_DISABLED`;
   - an `ABORTED_SHUTDOWN` run writes only `last_finished_at`. State, counter and category are unchanged, so it is not a failure and not "interrupted" at the next start-up. Like any finished run, it is not repeated before its next due time (ADR-0006);
   - if this write fails (disk full, database locked), the runner logs `collector.health.write_failed` with `STORAGE_ERROR` and still returns. It never raises. At the next start-up the run shows as interrupted (ADR-0006).
   - On `FAILED`, `collector_failures_total{source, error_category}` +1. `adapter_duration_seconds{source}` is always observed.
   - `collector.run.completed`, `collector.run.failed` or `collector.run.aborted` is logged with `run_id`, outcome, category, counts and duration.
6. **Return** the outcome:
   - The CLI exits 0 for `SUCCEEDED`, 2 for `CONFIG_ERROR` (as today) and 1 for everything else.
   - The scheduler logs the outcome and moves on.

INC-02-04 keeps the P01 log events `catalog.import.completed`, `.stopped` and `.failed` alongside `collector.run.*`, so P01 tests stay unchanged (AC-08).

### Mapping of failures to `ErrorCategory`
"Scope" says what a failure ends: the current unit, or the whole run.

| Failure | `ErrorCategory` | Retried per request | Scope |
|---|---|---|---|
| Timeout, connection error, DNS failure | `NETWORK_ERROR` | yes | run (after retries) |
| HTTP 429 | `RATE_LIMITED` | yes, honouring `Retry-After` | run |
| HTTP 5xx | `SOURCE_UNAVAILABLE` | yes | run (after retries) |
| HTTP 401, 403 | `ACCESS_BLOCKED` (new value) | no | run |
| HTTP 404 for one item inside a unit | adapter rule: TCGdex skips the item and counts it (`skipped_cards`, P01) | no | item, not a failure |
| Other 4xx; redirect off policy; non-public address | `SOURCE_UNAVAILABLE` | no | run |
| Body over the size cap, undecodable, not valid JSON, fails the data contract (missing field, wrong type, unexpected null, absurd value) | `INVALID_PAYLOAD` (unchanged) | no | unit |
| Parses and validates, but shape or semantics changed (selector, currency or stock-semantics change) | `SCHEMA_CHANGED` (unchanged) | no | unit |
| Zero items in one unit's list, or zero `items_seen` in the run | `EMPTY_RESULT` | no | unit / run |
| Request or time budget spent | `BUDGET_EXCEEDED` (new value) | no | run |
| Database locked after the engine's busy timeout, write lock timeout, disk full | `STORAGE_ERROR` | no | run |
| Missing or invalid source configuration | `CONFIG_ERROR` | no | run |
| Any other exception | `INTERNAL_ERROR` | no | run |

- **Scope is decided by where the failure happens.**
  - A unit-scoped category raised inside `ctx.unit()` rolls back that unit and is logged with the unit name.
  - With `continue`, the run goes on to the next unit and ends `FAILED` with the first unit's category and `units_failed`. With `stop`, the run ends at that unit.
  - Run-scoped categories end the run at once, even when they happen inside a unit.
- **Known consequence:** a unit that is broken for good keeps every run `FAILED` (and the source `FAILED`) until it is fixed or excluded, because it is never "done" by the skip rule. The repeated `ADAPTER_FAILING` event with the unit name is how the Owner finds it (Owner question at OD-08).
- `INVALID_PAYLOAD` and `SCHEMA_CHANGED` keep their P01 meanings: no P01 test, ADR or v1 data contract changes.
- A non-public address and an off-policy redirect are also logged with `security_refusal: true`, because they are security signals rather than outages.
- An anti-bot challenge served with HTTP 200 or 503 is not detected by status codes. Each market data contract (INC-02-05) states how its adapter recognises one and maps it to `ACCESS_BLOCKED`.

### Zero-items rule
`EMPTY_RESULT` is raised by the parser when a list the source always fills is empty, as P01 already does. The runner also checks it as a backstop: a run that ends with `items_seen == 0` fails with `EMPTY_RESULT`. A quiet delta resync still reads the set lists, so its `items_seen` is never zero. No adapter flag allows an empty run.

### Retries, backoff, jitter and `Retry-After`
- Retries live in `BudgetedClient`, per request, only for the categories marked "yes" above. At most **3 attempts** per request.
- Delay before retry *n* (1-based): `d = 2 s × 2^(n−1)`, so 2 s and 4 s. Then **bounded jitter**: `d × U(0.5, 1.0)` from the context's random source. With a fixed seed and clock the sequence is deterministic.
- **`Retry-After`** (seconds or an HTTP date) on a 429 or 503 replaces the computed delay when it is longer: `max(Retry-After, d)`. It is never shortened.
  - If it exceeds **300 s**, or the time budget left, the run stops with `RATE_LIMITED`.
  - The source is then deferred until `next_allowed_at = now + min(Retry-After, 24 h)`, a persisted column, so a restart does not ignore it. A longer value is capped and logged, because the header is untrusted input.
  - A successful run clears `next_allowed_at`, and so does `cmt sources enable <id>`.
  - The CLI respects it as a gate, like `DISABLED`: no request is made, health is unchanged, and the command exits 1 with `RATE_LIMITED`.
  - `SourceRequestError` gains `retry_after` (INC-02-03).
- A backoff delay longer than the time budget left is not waited: the run ends with `BUDGET_EXCEEDED`.
- **Every wait is interruptible.** Backoff, `Retry-After` and the client's minimum interval all wait on the run's stop event, never `time.sleep`. A SIGTERM ends a wait at once (ADR-0006).
- Metrics:
  - every attempt and every redirect hop counts toward the request budget;
  - `SourceClient` keeps counting `provider_requests_total` and `provider_errors_total{category}`, and `BudgetedClient` does not count them again;
  - the label name stays `category`, as in P01.
- **Per-host politeness.** Clients for different sources on the same host (`tcgdex`, `tcgdex-market`) share one per-host minimum-interval limiter. Two runs on one host never exceed its interval together.
  - The limiter is thread-safe: a run reserves its turn under a lock, then waits outside it, interruptibly.
- **Total deadline per request.** `SourceClient` gets a total deadline per request (default 30 s), covering redirects and the capped body read. `httpx`'s timeout applies per operation, so without it a slow body could take far longer. DNS resolution (`getaddrinfo`) has no timeout in the standard library: it is bounded by the system resolver's timeout, a residual risk.

### Budgets
- Every run has a **request budget** (`max_requests`) and a **time budget** (`max_duration_seconds`, measured on the monotonic clock).
- **One source of truth:** `config/sources.toml`, one `[sources.<id>]` table per source (see ADR-0006). Each source has a scheduled budget and a manual budget.
  - The scheduler uses the scheduled budget.
  - CLI commands use the manual budget, and `--max-requests` / `--max-duration` can raise it for one run.
  - `docs/sources/<id>.md` only documents the values.
- `BudgetedClient` checks both budgets **before** each attempt; adapters call `check_stop()` between units. Waits never exceed the time budget left, so a run overruns its time budget by at most one request deadline (30 s).
- A spent budget ends the run as `FAILED` / `BUDGET_EXCEEDED`. Units committed so far stay, and the adapter's skip rule lets the next run continue.
- Initial values, confirmed in each source document:
  - TCGdex delta (scheduled): 2,000 requests / 45 min;
  - TCGdex full (manual): 50,000 requests / 14 h;
  - market source: set in INC-02-06 from its OD-10 cadence.

### Source health state machine
States are exactly `HEALTHY`, `DEGRADED`, `FAILED`, `DISABLED`. A source with no row yet is treated as `HEALTHY`. Only `SUCCEEDED` and `FAILED` outcomes move the machine.

| From | Event | To | System event (log, system family) |
|---|---|---|---|
| `HEALTHY` | failed run (counter → 1) | `DEGRADED` | `SOURCE_DEGRADED` |
| `DEGRADED` | failed run, counter < 3 | `DEGRADED` | none |
| `DEGRADED` | failed run, counter reaches **3** | `FAILED` | `ADAPTER_FAILING` |
| `FAILED` | failed run | `FAILED` | `ADAPTER_FAILING` again every 3 further failures |
| `HEALTHY`, `DEGRADED`, `FAILED` | successful run | `HEALTHY`, counter 0 | `SOURCE_RECOVERED` if it was `DEGRADED` or `FAILED` |
| any but `DISABLED` | a run ends `ACCESS_BLOCKED` while, before it, `consecutive_failures ≥ 1` and `last_failure_category = ACCESS_BLOCKED` (**2 consecutive**) | `DISABLED` (`disabled_reason = ACCESS_BLOCKED`) | `SOURCE_DISABLED` |
| any | `cmt sources disable <id>` | `DISABLED` (`disabled_reason = OWNER`) | `SOURCE_DISABLED` |
| `DISABLED` | `cmt sources enable <id>` | `HEALTHY`, counter 0 | `SOURCE_ENABLED` |

- "Two consecutive" is read from the persisted `consecutive_failures` and `last_failure_category`. A success in between resets the counter, so blocked → success → blocked only reaches `DEGRADED`. No extra counter is needed.
- Every failure category counts toward the counter, including `STORAGE_ERROR` and `INTERNAL_ERROR`. Health answers "is collection from this source working?". The event carries the category, so P6 can route CMT-side faults differently.
- **Recovery** is automatic for `DEGRADED` and `FAILED`: their schedules keep running, and one successful run returns the source to `HEALTHY`.
- **`DISABLED` is a database state, never a config flag.** It is left only by `cmt sources enable <id>`, never automatically (§10).
  - The command is **part of this decision**: accepting this ADR (OD-08) approves `cmt sources enable|disable <id>` as INC-02-03 scope, recorded as a proposed scope change in `docs/STATUS.md`.
  - There is no fallback without it, because §10 requires a source that blocks access to be marked `DISABLED`. If the Owner does not want the command, this ADR goes back to `Proposed` with a different exit from `DISABLED`.
- **Disabling a schedule is a different thing.** A schedule's `enabled = false` (ADR-0006) only stops the scheduler from starting runs. The source stays `HEALTHY`, and manual CLI runs still work. AC-10's live `cmt market fetch` runs while the market schedule ships disabled (AC-11). `cmt sources status` shows the health state and the schedule flag as separate fields.
- System events are logged with event names `system.<TYPE>` and a `system_event` field. They never use a §5.6 market or discovery type, and nothing is delivered in P2 (delivery is P6).

### Isolation
- The runner catches every `Exception` from one adapter run, and from its own Record step. It maps and logs it, then returns. The caller (scheduler or CLI) never sees an adapter exception.
- Each adapter gets its own `SourceClient` and `RunContext`. Adapters share only:
  - the database (writes serialized, ADR-0006);
  - the per-host limiter;
  - the in-process metrics, which are thread-safe.
- Main-thread logs about a run carry its `run_id` as an explicit field, because the `run_id` context variable is per thread.
- A run cannot be killed from outside. Isolation from hangs relies on the 30 s total deadline per request, interruptible waits and the budget checks.

### Persisted
One table, `source_health`, created by one reversible migration in INC-02-03, with a verified backup first. Its columns:
- `source_id` (primary key), `state`, `consecutive_failures`;
- `last_started_at`, `last_finished_at`, `last_success_at`, `last_failure_at`, `last_failure_category`;
- `next_allowed_at` (nullable), `disabled_reason` (nullable);
- `state_changed_at`, `updated_at`.

Every time column is UTC and timezone-aware. The scheduler reads `last_started_at`, `last_finished_at` and `next_allowed_at` (ADR-0006), so each schedule maps to exactly one `source_id`. `cmt sources status` prints these rows as JSON.

### Not persisted
- **Raw payloads:** not stored in P2. Retention and pruning are P3 (§6.4).
- **Observations:** built and validated in memory, never stored in P2 (P3 observation store).
- **Per-run history:** logs only (`run_id`, counts, duration). There is no run table. Metrics stay in process memory (TD-004; PSC-06 adds the periodic `metrics_snapshot` log).

## Alternatives
- **Keep each importer self-contained, adding retries and health in each one.** Rejected: the logic is duplicated per source, and one source could forget the zero-items rule, budgets or the `DISABLED` gate.
- **Reclassify contract violations from `INVALID_PAYLOAD` to `SCHEMA_CHANGED`.** Rejected: it contradicts ADR-0004, the v1 data contracts and AC-08 ("P01 tests unchanged") for no gain.
- **A third-party retry library (`tenacity`, `backoff`) or an `httpx` retry transport.** Rejected:
  - a new dependency for about 40 lines;
  - they know nothing of our budgets, the `Retry-After` cap or the stop event;
  - `httpx`'s transport retries cover connection errors only.
- **An async (`asyncio`) adapter interface.** Rejected for P2: the code and `SourceClient` are synchronous. Sources are polled sequentially and politely, so concurrency inside one source buys nothing.
- **Health derived from logs or metrics instead of a table.** Rejected: metrics are lost on restart (TD-004), and health must survive restarts (AC-07).
- **Automatic `DISABLED` after N failures of any kind.** Rejected: an outage would need the Owner to re-enable the source. Only an access block, which §10 requires CMT to respect, disables automatically.
- **Stop the whole run on any unit failure (P01 behaviour) as the default.** Rejected as the default: a permanently broken set would block every later set and leave the source `FAILED` forever. TCGdex keeps it in P2 only for AC-08.
- **A partial-success outcome.** Rejected: a run with failed units is `FAILED`, and `units_failed` says how much failed. No extra state is needed.

## Consequences
- Easier:
  - a new source is one package plus its contract and fixtures;
  - backoff, budgets, the zero-items rule and the `DISABLED` gate are tested once, in the framework (AC-06);
  - health and metrics are uniform (AC-07);
  - P01 error categories, ADRs and data contracts are untouched.
- Harder:
  - the TCGdex importer is restructured into units with a skip rule (INC-02-04);
  - `SourceClient` changes: total deadline, interruptible minimum interval, shared per-host limiter, `retry_after` on `SourceRequestError`.
- Follow-up in INC-02-03:
  - the framework, `BudgetedClient`, `RunOutcome` and `StopReason`;
  - the in-process write lock (ADR-0006), because health is written under it;
  - the `source_health` migration and `config/sources.toml` loading;
  - `cmt sources status`;
  - `ErrorCategory.ACCESS_BLOCKED` and `BUDGET_EXCEEDED`;
  - the events `SOURCE_DEGRADED`, `ADAPTER_FAILING`, `SOURCE_RECOVERED`, `SOURCE_DISABLED`, `SOURCE_ENABLED`;
  - `adapter_duration_seconds` buckets extended to 1 h (today they stop at 60 s);
  - the threat-model "External responses" row moves to `implemented (P2)`.
- Follow-up in INC-02-03, if the Owner approves the scope change: `cmt sources enable|disable <id>`.
- Runbook (INC-02-07): on a first deployment, run a full manual import before enabling the delta schedule. Otherwise the delta tries every set and hits `BUDGET_EXCEEDED` night after night.

## Revisit conditions
- A source needs parallel requests or streaming, for example a 16 MB Cardmarket price guide over the client size cap. That interface or limit change is Lane A.
- More than 5 sources, or a source polled more often than every 15 minutes. Then review the thresholds (1 → `DEGRADED`, 3 → `FAILED`) and the in-memory run history.
- A run overruns its time budget by more than one request deadline in production logs.
- P6 delivers system alerts and needs a stored event or run history.
- An `ACCESS_BLOCKED` disable fires on a transient 401/403 (a false positive) more than once.
