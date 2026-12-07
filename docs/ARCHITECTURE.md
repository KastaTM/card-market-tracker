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
| `INVALID_PAYLOAD` | The response cannot be parsed or fails validation | Invalid JSON, absurd values |
| `SCHEMA_CHANGED` | The response parses but its shape or semantics changed | HTML/selector change, currency or stock-semantics change |
| `EMPTY_RESULT` | A parser found zero items where items are expected (a failure, §6.6) | Silent layout change, blocked page |
| `STORAGE_ERROR` | Local persistence failed | Database locked, disk full |
| `ALERT_DELIVERY_FAILED` | An alert could not be delivered | Telegram down |
| `HEALTHCHECK_FAILED` | `cmt healthcheck` found the process unhealthy | Data directory missing or not writable |
| `INTERNAL_ERROR` | Anything else, including bugs | Unhandled exception |

## Logging and metrics

- Logs: one JSON line per record on stderr with `ts` (UTC, ISO-8601), `level`, `logger`, `event`, `run_id` and any extra fields; one `run_id` per CLI invocation. Secrets are `SecretStr` and render as `**********`.
- Logging rules that keep secrets out of logs:
  - Never log a pydantic `ValidationError` as-is (`str(exc)`, `log.exception`): it contains the input values. Log the field names, e.g. `exc.errors(include_input=False)`.
  - The JSON handler sits on the root logger, so third-party loggers reach it. A library that logs URLs or headers containing secrets (for example `httpx`/`httpcore` logging the Telegram bot URL) must be set to `WARNING` or redacted in the increment that introduces it.
- Metrics: the §6.6 baseline catalog lives in memory in `infrastructure/metrics.py`; no exporter yet (TD-004).
