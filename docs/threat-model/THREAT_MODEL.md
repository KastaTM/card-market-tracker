# Threat model

Baseline for P00 (AC-13). It covers every asset row of [context §9](../context.md#9-security-baseline) and refines it; the context wins on conflict. Review it whenever an increment changes the attack surface (new source, new secret, new network path, new agent tooling).

**Status values:** `implemented (P0)` links to the file or test that enforces the control; `planned (PN)` names the roadmap phase ([context §12](../context.md#12-roadmap)); `Owner` is a manual control outside the repo.

**Context:** single maintainer, one Raspberry Pi at home, no inbound exposure, public GitHub repository, AI agents (Claude Code) with access to the working copy and the Owner's GitHub CLI.

---

### API keys, Telegram token

**Threats:** secret committed to git or baked into an image; secret printed in logs, CLI output, test output or CI logs; secret read by an agent and leaked through a prompt or tool call.

| Control | Status | Evidence |
|---|---|---|
| `.env` ignored by git (also `.env.*`, `*.env`, `.envrc`); only `.env.example` is versioned | implemented (P0) | [`.gitignore`](../../.gitignore), `test_env_files_ignored_except_example` in [`test_security_gate.py`](../../tests/unit/test_security_gate.py) |
| `.env.example` holds placeholders only | implemented (P0) | [`.env.example`](../../.env.example), `test_env_example_holds_placeholders_only` |
| Secret scan in CI (detect-secrets against a committed baseline, tracked and untracked files) | implemented (P0) | [`scripts/gates.py`](../../scripts/gates.py) `secrets_check`, [`.secrets.baseline`](../../.secrets.baseline), `test_secret_gate_detects_planted_token` |
| Secrets typed as `SecretStr`: masked in `repr`, dumps, logs and CLI output | implemented (P0) | [`config.py`](../../src/card_market_tracker/infrastructure/config.py), `test_secrets_never_logged` in [`test_logging.py`](../../tests/unit/test_logging.py), `test_secret_never_in_cli_output` in [`test_cli.py`](../../tests/unit/test_cli.py) |
| Config errors log field names only, never input values | implemented (P0) | [`cli/__init__.py`](../../src/card_market_tracker/cli/__init__.py), `test_invalid_config_exit_code` |
| Logging rules: no raw `ValidationError`; silence or redact third-party loggers that print secret URLs (httpx + Telegram) | implemented (P0) as a rule; enforced in P6 | [`ARCHITECTURE.md`](../ARCHITECTURE.md#logging-and-metrics) |
| `.env` never enters the Docker build context or image | implemented (P0) | [`.dockerignore`](../../.dockerignore), `test_dockerignore_excludes_secrets_and_git` in [`test_compose_policy.py`](../../tests/unit/test_compose_policy.py) |
| Compose policy tests never resolve `.env` values into output | implemented (P0) | [`test_compose_policy.py`](../../tests/unit/test_compose_policy.py) (`--no-env-resolution --no-interpolate`) |
| Agent hooks block reading or editing secret files (`.env*` except `.env.example`, keys, `.netrc`, `credentials.json`) in file tools, Grep and shell commands | implemented (P0); shell part is a heuristic (TD-007) | [`cmt_hooks.py`](../../scripts/hooks/cmt_hooks.py), [`settings.json`](../../.claude/settings.json), `test_secret_read_is_blocked`, `test_command_is_blocked` in [`test_hooks.py`](../../tests/tooling/test_hooks.py) |

| Owner account: 2FA on GitHub; a secret that reaches git history is **revoked and rotated** at the provider (rewriting history is not a fix: the repo is public) | Owner | — |

**Residual risk (medium):** on the Pi the token sits in plain text in `.env`, so anyone with shell access to the Pi has it. A leaked token must be revoked through BotFather; that procedure is not written yet (add it with P6). Hooks now block the file tools technically. Shell commands are only matched by heuristics, which an obfuscated command can bypass (TD-007), and the hooks only protect Claude Code sessions in this folder.

### Database / history

**Threats:** corruption (power loss, SD-card wear, concurrent writers); loss (disk failure, accidental deletion, bad migration); data poisoning (absurd or malicious prices entering history and producing false signals); wrong timestamps (the Pi has no hardware clock, so after a power cut time is wrong until NTP syncs).

| Control | Status | Evidence |
|---|---|---|
| SQLite in WAL mode, single writer, `synchronous=FULL` | implemented (P2): WAL and `synchronous=FULL` on every connection (P1); single writer by an in-process write lock around every write transaction and the cross-process `cmt.writer.lock` held by every write command and by `cmt run` for its whole life ([ADR-0006](../adr/0006-scheduling.md); INC-02-07, `test_writer_lock_held_while_running`, `test_writes_are_serialized`) | [ADR-0002](../adr/0002-sqlite-wal-for-mvp.md), [`write_lock.py`](../../src/card_market_tracker/infrastructure/db/write_lock.py), `test_writer_lock_refuses_a_second_writer`, `test_write_commands_refuse_while_another_writer_runs` |
| Database on a USB SSD, not the SD card | planned (P3) | [context §8](../context.md#8-production-target-raspberry-pi), [backup runbook](../runbooks/backup-restore.md) |
| Scheduled online backups with rotation; restore tested by drill | planned (P3); runbook draft in P0 | [`backup-restore.md`](../runbooks/backup-restore.md) |
| Verified backup before every migration | implemented (P1) **only through `cmt db upgrade`**: it backs up and checks `integrity_check` before migrating, and aborts on failure. Running Alembic directly or a downgrade takes no backup (developer use only, per the runbook) | [`migrate.py`](../../src/card_market_tracker/infrastructure/db/migrate.py), `test_upgrade_backs_up_existing_db`, `test_upgrade_aborts_when_backup_fails` |
| Collectors refuse to write observations until the system clock is NTP-synchronised; all timestamps UTC | partly implemented (P2): `cmt run` waits while the wall clock is behind the latest `source_health.updated_at` (at most 15 min, measured on the monotonic clock, then `scheduler.clock_check_expired` and it goes on); a backward jump while running re-plans from the corrected time. A clock that boots behind but later than the last write, or one that is ahead, is not detected (ADR-0006 residual risk); observations arrive in P3 | [`AGENTS.md`](../../AGENTS.md) (time is UTC), [`run.py`](../../src/card_market_tracker/cli/run.py), `test_clock_behind_the_last_health_write_waits_at_most_15_minutes`, `test_clock_jumping_back_replans_from_the_corrected_time` |
| Reversible migrations (Alembic) | implemented (P1): every migration has a downgrade, checked by a round trip | [`migrations/`](../../src/card_market_tracker/infrastructure/db/migrations/env.py), `test_migrations_roundtrip`, `test_models_match_migrations` |
| Validation at the boundary through versioned data contracts | implemented (P1) for the TCGdex catalog and the curated sealed files: strict Pydantic models, failures roll the set back (TCGdex) or write nothing (curated sealed); P2 adds the TCGdex market pricing contract (`Decimal` EUR in cents, a violation fails only its card); retail contracts arrive with P4 | [`catalog-tcgdex-v1.md`](../data-contracts/catalog-tcgdex-v1.md), [`contract.py`](../../src/card_market_tracker/infrastructure/sources/tcgdex/contract.py), `test_invalid_payload_rolls_back`; [`catalog-sealed-curated-v1.md`](../data-contracts/catalog-sealed-curated-v1.md), [`contract.py`](../../src/card_market_tracker/infrastructure/sources/curated_sealed/contract.py), `test_sealed_invalid_entry_reported`; [`market-tcgdex-market-v1.md`](../data-contracts/market-tcgdex-market-v1.md), [`pricing.py`](../../src/card_market_tracker/infrastructure/sources/tcgdex/pricing.py), `test_contract_violation_fails_only_its_card` |
| Anomaly flag `ANOMALOUS_INPUT`: stored, never produces signals | planned (P3) | [context §6.3](../context.md#63-data-quality-and-price-confidence) |
| Container restart policy after a crash or reboot | implemented (P0); since P2 the service is `cmt run`, which never exits on a failed start-up check (not-ready wait, no restart loop), records interrupted runs on the next start and does not rerun them before their next due time; Docker enabled at boot is Owner (P3) | [`docker-compose.yml`](../../docker-compose.yml) (`restart: unless-stopped`, `init: true`, `stop_grace_period: 45s`), `test_restart_policy`, `test_not_ready_until_the_database_is_upgraded`, `test_interrupted_run_is_recorded_at_start_up` |

**Residual risk (high until P3):** from P1 the database exists, but only migrations take a backup until the scheduled job runs on the Pi (P3). Pre-migration backups pile up in `<data dir>/backups/` with no rotation until then. Backups on the same SSD do not survive SSD failure: the runbook requires an off-device copy.

### Raspberry Pi / endpoints

**Threats:** unauthorized network access to the Pi or a container; container escape or privilege escalation; resource exhaustion taking the Pi down, including container logs filling the disk (Docker's json-file logs grow without bound, usually on the SD card).

| Control | Status | Evidence |
|---|---|---|
| No published ports; nothing listens | implemented (P0) | [`docker-compose.yml`](../../docker-compose.yml), `test_no_published_ports` |
| Non-root container (uid 10001), root-owned code, read-only filesystem, `cap_drop: ALL`, `no-new-privileges` | implemented (P0) | [`Dockerfile`](../../Dockerfile), `test_runs_as_non_root_and_hardened`, CI smoke test `id -u` ≠ 0 in [`ci.yml`](../../.github/workflows/ci.yml) |
| Memory and CPU limits | implemented (P0) | `test_resource_limits` in [`test_compose_policy.py`](../../tests/unit/test_compose_policy.py) |
| Base images pinned by digest | implemented (P0) | `test_base_images_pinned_by_digest` |
| Remote access only through a VPN (WireGuard or Tailscale); no router port forwarding | Owner (P3 deployment) | [context §8](../context.md#8-production-target-raspberry-pi) |
| Container log rotation (`logging` max size and files) | planned (P3) | [`TECHNICAL_DEBT.md`](../TECHNICAL_DEBT.md) TD-006 |
| Host OS hardening (updates, SSH keys only, no password login) | Owner (P3 deployment) | — |
| Future `/health` endpoints bind to localhost or LAN only | planned (when a service exists) | [context §8](../context.md#8-production-target-raspberry-pi) |

**Residual risk (low in P0; medium from P2):** since P2 the container runs 24/7 and logs continuously (`metrics_snapshot` every 15 minutes, `scheduler.not_ready` every 5 minutes while not ready), so unrotated Docker logs (TD-006) now grow on the Pi until P3. The host itself (OS updates, SSH configuration, other services on the Pi) is outside the repo and depends on the Owner. A runbook for Pi hardening should arrive with P3 (`cmt-pi-ops`).

### External responses

**Threats:** malicious or malformed payloads (oversized bodies, deep JSON, hostile HTML); silent semantic changes (currency, stock, selectors) that corrupt data without errors; resource exhaustion through slow or huge responses; requests steered into the home LAN (redirects to private IPs); man-in-the-middle if TLS checks are weakened; the home IP being banned by a source.

| Control | Status | Evidence |
|---|---|---|
| External data is untrusted and validated at the boundary; a parser that finds zero items is a failure | implemented (P0) as a rule | [`AGENTS.md`](../../AGENTS.md) (Code conventions), `EMPTY_RESULT` / `INVALID_PAYLOAD` / `SCHEMA_CHANGED` in [`ARCHITECTURE.md`](../ARCHITECTURE.md#error-categories) |
| Schema validation with Pydantic data contracts plus contract tests and fixtures | implemented (P1) for the TCGdex catalog; (P2) for TCGdex market pricing | [`catalog-tcgdex-v1.md`](../data-contracts/catalog-tcgdex-v1.md), [`test_catalog_tcgdex_contract.py`](../../tests/contract/test_catalog_tcgdex_contract.py), [`market-tcgdex-market-v1.md`](../data-contracts/market-tcgdex-market-v1.md), [`test_market_tcgdex_market_contract.py`](../../tests/contract/test_market_tcgdex_market_contract.py) |
| Size and time limits on every request; no `eval`; no unsafe HTML parsing paths | implemented (P1) in the shared source client (timeout, maximum body size counted on uncompressed bytes because the client asks for `Accept-Encoding: identity`, JSON only); P2 adds a 30 s total deadline per request, checked before every hop and between body chunks, and each hop's per-operation timeout is capped at the time left (`test_total_deadline_covers_a_slow_body`) | [`http.py`](../../src/card_market_tracker/infrastructure/http.py), `test_client_enforces_timeout_and_size_limit` |
| TLS verification always on; redirects limited and never followed to private, loopback or link-local addresses | implemented (P1): HTTPS only, `verify=True`, `trust_env=False` (no proxy, CA bundle or credentials taken from the environment), at most 3 redirects, every hop's host must resolve only to public addresses | [`http.py`](../../src/card_market_tracker/infrastructure/http.py), `test_client_rejects_private_redirect` |
| Polite polling (intervals, jitter, backoff, honest User-Agent); a blocking source becomes `DISABLED`, never worked around | implemented (P2) in the adapter framework: honest User-Agent; minimum interval per host shared by every client of that host; at most 3 attempts with exponential backoff and bounded jitter; `Retry-After` honoured, never shortened, and a long one defers the source (`next_allowed_at`, capped at 24 h); request and time budgets per run (`BUDGET_EXCEEDED`); 401/403 is `ACCESS_BLOCKED`, twice in a row marks the source `DISABLED`, left only by `cmt sources enable`. `cmt catalog import --source tcgdex` runs on the framework with the manual budget (INC-02-04, `test_manual_budget_from_the_sources_file_caps_the_run`). `cmt run` schedules each source at its configured interval with bounded jitter (at most 15 min and a quarter of the interval), one run per source at a time, a global concurrency limit and the scheduled budget; the TCGdex resync reads only the set lists on a quiet day (OD-10, skip rule) (INC-02-07, `test_scheduler_jitter_within_bounds`, `test_delta_skips_an_unchanged_set_with_no_request`) | [`budget.py`](../../src/card_market_tracker/infrastructure/sources/budget.py), [`framework.py`](../../src/card_market_tracker/infrastructure/sources/framework.py), [`health.py`](../../src/card_market_tracker/infrastructure/sources/health.py), [`scheduler.py`](../../src/card_market_tracker/infrastructure/sources/scheduler.py), `test_retry_backoff_with_jitter`, `test_retry_after_is_honoured`, `test_budget_stops_run`, `test_access_blocked_twice_disables_and_stops_requests`, `test_hosts_share_one_limiter` |
| Source registry with ToS and robots.txt review before any adapter | implemented (P1): TCGdex assessed (`ALLOWED`, OD-03) before its import was built; the curated sealed files registered (`ALLOWED`, OD-02); P2: TCGdex pricing (`tcgdex-market`) `ALLOWED` only under the Owner's risk acceptance (OD-07, 2026-12-14), the market candidates assessed by SPIKE-02-01 | [`sources/tcgdex.md`](../sources/tcgdex.md), [`sources/curated-sealed.md`](../sources/curated-sealed.md), [`sources/tcgdex-market.md`](../sources/tcgdex-market.md) |

**Residual risk (low in P1, high from P2):** P1 reads one JSON API (TCGdex) on demand. P2 adds a second source on the same host (`tcgdex-market`, `cmt market fetch`): both share the 1 request/s host limiter, but health, blocking (`ACCESS_BLOCKED` → `DISABLED`) and `Retry-After` deferral are kept per source, so a block seen by one source does not stop the other (TD-019). The private-address check resolves the host before httpx connects, so a DNS answer that changes in between (rebinding) is not caught; acceptable for a fixed, Owner-chosen host, to revisit when sources are user-configurable. The check relies on `ipaddress.is_global`, which classifies IPv4-mapped IPv6 addresses correctly from CPython 3.12.4. A full import (an estimated 43,000 requests at 1 request/s; the first full run on 2026-12-11 took 11.4 h, with 35 sets failed and 11 TCG Pocket sets later excluded) is capped from P2 by the manual budget (50,000 requests, 14 h). Source IDs that reach URL paths are checked twice (as sent and once percent-decoded) and fully percent-encoded; a set payload whose `id` differs from the requested set fails before any series exclusion or empty-language skip can apply, so a wrong answer cannot hide a set. P2 adds per-run request and time budgets in the framework; `cmt catalog import --source tcgdex` runs under them from INC-02-04. DNS resolution has no timeout of its own and is bounded by the system resolver's timeout. The total deadline is checked between operations: a server that trickles its headers within the per-operation timeout can hold one request longer, and a request in flight is not interrupted by the stop event (ADR-0006's forced exit bounds a shutdown). A wall clock that is ahead when a deferral is written lengthens it after the NTP sync; `cmt sources enable` clears it. `data_dir` must be a local file system for `flock` to hold. Each adapter increment must state its limits and failure behaviour ([context §6.7](../context.md#67-failure-first-checklist)).

### Dependencies

**Threats:** a compromised or vulnerable package (typosquatting, malicious release); a mutable build input changing underneath us (unpinned image, action or tool).

| Control | Status | Evidence |
|---|---|---|
| Lockfile committed; CI and Docker install with `--locked` | implemented (P0) | [`uv.lock`](../../uv.lock), [`ci.yml`](../../.github/workflows/ci.yml), [`Dockerfile`](../../Dockerfile), [ADR-0001](../adr/0001-packaging-with-uv.md) |
| Dependency audit in CI: any known vulnerability fails unless ignored with a reason and expiry | implemented (P0) | `audit_check` in [`scripts/gates.py`](../../scripts/gates.py), [`audit-ignore.toml`](../../audit-ignore.toml), `test_audit_gate_reports_fail_on_high` |
| GitHub Actions pinned to full commit SHA; base images pinned by digest | implemented (P0) | [`ci.yml`](../../.github/workflows/ci.yml), `test_base_images_pinned_by_digest` |
| Minimal dependencies; each new one is a Lane A change | implemented (P0) as a rule | [`AGENTS.md`](../../AGENTS.md) (Lanes) |

**Residual risk (medium):** the build backend `uv_build` is fetched from PyPI by version range and is not hash-pinned. `alembic` brings `mako` (a template engine) into the runtime image, although only `alembic revision` uses it, in development. pip-audit only finds already-known vulnerabilities and needs network access. Updating the pins (digests, SHAs, lock) is manual, with no automated update PRs yet.

### Telegram bot

**Threats:** someone else uses the bot to read data or trigger actions (spoofing, abuse); the bot sends alerts to the wrong chat; scraped text (product names, links) injected into message formatting to produce misleading alerts.

| Control | Status | Evidence |
|---|---|---|
| Allowlisted chat ID (`CMT_TELEGRAM_CHAT_ID`) | setting implemented (P0); enforcement planned (P6) | [`config.py`](../../src/card_market_tracker/infrastructure/config.py) |
| Untrusted text escaped for the chosen `parse_mode` (or plain text); only links to registered source domains | planned (P6) | [`sources/`](../sources/README.md) |
| Outbound-only by default (no webhook, no inbound commands) | planned (P6) | [context §6.5](../context.md#65-alerting-rules) |
| Token-handling controls (see "API keys, Telegram token") | implemented (P0) | above |

**Residual risk (none in P0):** no bot code exists yet. P6 must add tests that a message from a non-allowlisted chat is ignored.

### Agent tooling (skills, plugins, MCP, hooks, CI agents)

**Threats:**
- Prompt injection from fetched content (web pages, issues, payloads) that makes an agent leak secrets or change code.
- A malicious third-party skill, plugin or MCP server.
- Secret exfiltration through agent tool calls.
- Over-privileged credentials used by agents.

| Control | Status | Evidence |
|---|---|---|
| Any new skill, plugin, MCP server or hook is a Lane A change, pinned or vendored and fully reviewed | implemented (P0) as a rule | [`AGENTS.md`](../../AGENTS.md), [`THIRD_PARTY_SKILLS.md`](../THIRD_PARTY_SKILLS.md) |
| Third-party tooling evaluated before any adoption | planned (P0, SPIKE-00-01) | [`THIRD_PARTY_SKILLS.md`](../THIRD_PARTY_SKILLS.md) |
| Hooks block secret access and edits to the context file, accepted ADRs, `decision.md` and secret files; fail closed on errors or a missing interpreter; STATUS injected at session start; lint + unit tests at stop | implemented (P0) | [`cmt_hooks.py`](../../scripts/hooks/cmt_hooks.py), `test_protected_edit_is_blocked`, `test_pre_tool_use_unusable_payload_blocks`, `test_session_start_injects_status`, `test_stop_red_checks_block` |
| Subagents with least tools: `reviewer` and `sec` have no edit tools | implemented (P0); Bash restraint and `arq` docs-only limit are prompt-only (TD-007) | [`.claude/agents/`](../../.claude/agents/reviewer.md), `test_agent_matches_context_roster` |
| CI token least privilege: `permissions: contents: read`, `persist-credentials: false`, no CI agents; only the `gates-report` job adds `checks: write` (with `actions: read` to download this run's `gates` artifact) and runs no PR code (no checkout, no install); `gates-report` is a report, not an attestation: its content and the `gates` result come from the PR's own `scripts/gates.py`, tests and dependencies, so the isolation only stops the token from creating check-runs of other names; `lane-policy` adds `pull-requests: read` | implemented (P0); `checks: write` and `lane-policy` added in P2 (INC-02-01), `gates-report` isolated in its own job (INC-02-09, PSC-07) | [`ci.yml`](../../.github/workflows/ci.yml), [`lane-policy.yml`](../../.github/workflows/lane-policy.yml), `test_gates_report_job_isolated`, `test_lane_policy_workflow_never_checks_out_pr_code` |
| `lane-policy` check: exactly one `lane:` label; `lane:A` needs the label `orchestrator:reviewed` and the **latest** `Orchestrator review:` comment from an `OWNER`, `MEMBER` or `COLLABORATOR` with the first line `Orchestrator review: <head SHA> ACCEPTED` for the current head | implemented (P2, INC-02-01), hardened by INC-02-09 (PSC-07): the workflow runs under `pull_request_target`, so the workflow file and `scripts/lane_policy.py` come from `main` and no PR code is checked out or run; a new push or a later `REWORK_REQUIRED`/`BLOCKED` verdict fails it; comments from other accounts are ignored. Required on `main` since 2026-12-15 (O-1); `edited` reruns it when a PR's base branch changes. Residual risk (accepted for a single-maintainer repo, PSC-07): (1) any job of a PR's own `ci.yml` can be named `lane-policy` and create a check-run of that name, with no special permission, from the same GitHub Actions app, so required-check source pinning to the app does not help; the Owner reads which run is green before merging. (2) A new comment does not rerun the check, so a later `REWORK_REQUIRED`/`BLOCKED` fails it only on the next run (label change, push or edit); the `cmt-phase-review` skill removes the label on any non-`ACCEPTED` verdict, which reruns it. (3) The `author_association` filter keeps out other accounts, not agents: the Orchestrator, the Executor and every subagent act through the Owner's `gh` credentials (`OWNER`), so any agent session, including one steered by injected external content, could post an `ACCEPTED` review and add the label. This control catches process mistakes; it is not a boundary against an agent session (see the agent-tooling residual risk; possible mitigation: a separate bot account or fine-grained token for agents). (4) A `REWORK_REQUIRED` with a mistyped prefix (e.g. `**Orchestrator review:**`) is not read as a review and leaves an earlier `ACCEPTED` standing; reviews are written with the skill | [`lane_policy.py`](../../scripts/lane_policy.py), [`test_lane_policy.py`](../../tests/tooling/test_lane_policy.py): `test_lane_policy_requires_head_sha_match`, `test_lane_policy_latest_verdict_wins`, `test_lane_policy_ignores_untrusted_author` |
| `main` protected: PR required, checks `gates` + `docker (linux/amd64)` + `docker (linux/arm64)` + `lane-policy` (since 2026-12-15, O-1), applies to admins, no force-push or deletion | implemented (P0) | `gh api repos/KastaTM/card-market-tracker/branches/main/protection` on 2026-12-07: `required_checks: gates, docker (linux/amd64), docker (linux/arm64)`, `strict: true`, `enforce_admins: true`, `allow_force_pushes: false`, `allow_deletions: false`; `gh api repos/KastaTM/card-market-tracker/branches/main` on 2026-12-15: the four checks above are required (the other settings were not re-read) |
| Fresh-context review of every increment | implemented (P0) as process | Increment Reports |

**Residual risk (medium):** the local Executor runs with the Owner's GitHub CLI credentials, which have admin rights. With the Owner's OK in chat, it changed branch protection in P0. Branch protection with `enforce_admins` limits what a compromised session can push, but the same credentials could also change the protection. Mitigation to consider (Owner): a fine-grained token without the Administration permission for agent sessions.
