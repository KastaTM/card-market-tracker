# Technical debt

Deliberate debt only, with the fields of [context §13.10](context.md#1310-engineering-artifacts). A bare TODO in code is not enough.

| ID | Title | Phase | Reason | Impact | Module | Exit condition | Revisit horizon |
|---|---|---|---|---|---|---|---|
| TD-002 | Coverage gate is overall only | P00 | No domain code yet; `scripts/gates.py` is the only measured code | Gate-script lines inflate the overall figure; the §13.9 rules "≥ 90 % for normalization/domain" and "never lower than `main`" are not enforced | gates | `scripts/gates.py` enforces per-package ≥ 90 % and a no-regression check against `main` | Before the first domain code (P1) |
| TD-003 | Secret scan passes every file on one command line | P00 | Simple and correct while the repo is small (~45 files, ~1.3 KB of paths) | On Windows the ~32 KB command-line limit breaks the gate at roughly 1,000 files | gates | `secrets_check` batches paths or reads a file list | When the repo passes ~500 files |
| TD-004 | No metrics exporter | P00 | P0 ships only the in-process §6.6 catalog (contract out of scope: exporter, Prometheus, dashboards) | Metrics are lost on restart and cannot be scraped or graphed | infrastructure/metrics | An exporter or periodic metrics log is chosen (ADR) and wired to the catalog | When the first collector runs on the Pi (P2–P3) |
| TD-005 | Container idles with `sleep infinity` | P00 | No long-running service exists yet; the container must stay up for its health check | The container does no work; `restart: unless-stopped` only guards the placeholder. Plain Docker (no swarm) does not act on an `unhealthy` status | deployment | The scheduler/collector entry point (P2) replaces the `CMD` | P2 |
| TD-006 | No container log rotation | P00 | Logs are small while the service is a placeholder | Docker json-file logs can grow without bound on the Pi (disk full, SD wear) | deployment | `docker-compose.yml` sets `logging` max-size/max-file (or the daemon default is set) and a test checks it | P3 (Pi deployment) |
