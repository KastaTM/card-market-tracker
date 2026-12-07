# P00 — Foundation · Phase Contract

| | |
|---|---|
| Status | APPROVED by Owner 2026-11-28 (incl. bootstrap exception, legacy-history step 0, dependency list, PSC-01) |
| Drafted | 2026-11-28 by Orchestrator |
| Source | `docs/context.md` v2.4 §12 (P0 row), §13, §14, Appendix A |
| Baseline | `AGENTS.md` sha256 `f6bd736825e2563a8e3a8f96bd89d69a53832eae77fe0a946c86ed932b2af3a1` · `docs/context.md` sha256 `f6d6e4053b3a22edfd8144179033c1666151fdb9be0a7c7283dbef32dfb4b48b` |

```
PHASE CONTRACT
Phase ID / Name:  P00 — Foundation
```

## Objective
Deliver a reproducible, gated, CI-verified repository skeleton for CMT — Python project, single gates script, CI with ARM64 Docker build, config/secrets, structured logging, observability baseline, agent tooling and process docs — so that every later phase runs on the context §13 operating model with evidence instead of claims.

## In scope
The context §12 P0 row, exactly:
1. Repo bootstrap: seed commit, `CLAUDE.md`, `docs/STATUS.md`, phase folder (AGENTS.md starting point).
2. `uv` + `pyproject.toml`, `src/card_market_tracker/` layout (§11), Ruff / mypy strict / pytest + coverage.
3. `scripts/gates.py` (+ `make gates`) writing `gates.json` and `gates.md`; CI (GitHub Actions) running the same script.
4. Security gates: dependency audit and secret scanning; `.env.example`; `.gitignore` for secrets.
5. Docker image + Compose, multi-arch build (`linux/amd64`, `linux/arm64`) in CI with an ARM64 smoke test.
6. Config and secrets loading; structured JSON logging with `run_id` and error categories; observability baseline (§6.6 metric catalog, in-process); CLI `cmt --version` and `cmt healthcheck`.
7. Docs skeleton (§11 `docs/` files) and the ADR, data-contract, source-registry and technical-debt processes (templates).
8. Threat-model baseline (§9) and backup/restore runbook **draft** (§8).
9. Agent tooling: `.claude/settings.json` hooks (§13.6), subagents `arq`, `qa`, `sec`, `reviewer`, `sre` (§13.1), `REVIEW.md`.
10. Project skills needed from P0 (§14.1) and the evaluation (not adoption) of third-party tooling (§14.2).
11. Branch protection on `main` (Owner action, §13.6).

## Out of scope
- Any domain logic: catalog, identity, matching, adapters, persistence, DB schema or migrations (P1+). No SQLite file is created in P0.
- Scheduler choice and ADR (P2). FastAPI, `/health` and `/readiness` endpoints (when a service exists).
- Metrics exporter / Prometheus / dashboards; only the in-process metric catalog ships in P0.
- Deploying to the Pi, running backups, the restore drill (P3). The runbook is a draft.
- Subagent `fe` (P10). Skills needed from P1+ (`cmt-data-contract`, `cmt-source-assessment`, `cmt-new-source-adapter`, `cmt-regression-fixture`, `cmt-pi-ops`).
- **Adopting** any third-party skill, plugin, MCP server or the Claude GitHub Action. P0 only evaluates (SPIKE-00-01); each adoption is a later Lane A change.
- Any change to `docs/context.md` or `AGENTS.md` other than PSC-01 (further changes: Lane A diff to the Owner).
- Pushing the legacy local Git history (pre-v2 work) to GitHub.

## Dependencies
- None (first phase). Starting point per `AGENTS.md`: GitHub repo `KastaTM/card-market-tracker` is empty (verified 2026-11-28).
- Owner prerequisites: legacy local `.git` handled per Bootstrap exception step 0 (approved); GitHub CLI authenticated on the Executor's machine.

## Bootstrap exception (approved by Owner 2026-11-28)
Applies to **INC-00-01 only**:
- **Step 0 — legacy history.** The local folder holds a pre-v2 `.git` (branches P0–P8d, remote = this repo). Before the seed commit the Executor preserves it outside the repo folder — `git bundle create <outside>/cmt-legacy-<YYYYMMDD>.bundle --all` + `git bundle verify` — then **moves** (never deletes) `.git` outside the folder and runs `git init -b main`. Destination paths are confirmed by the Owner in the session.
- The Executor makes **one direct commit to `main`** (`AGENTS.md` + `docs/context.md`, byte-identical to the baseline hashes above) and pushes it.
- The INC-00-01 PR is merged by the Owner with the Tests/Coverage/Types/Lint/CI/Docker gates **N/A (no code, no CI yet)**. Evidence = sha256 checksums + Orchestrator review of the diff.
- No exception from INC-00-02 onward: INC-00-02 adds CI in the same PR, so its own head SHA must be green. Until branch protection exists (after INC-00-03), "no direct pushes" is a rule the Owner follows manually.

## Architectural constraints
- Python 3.12; `src/card_market_tracker/` with the §11 module packages (empty `__init__.py` only). Domain modules never import `infrastructure` or `cli` — enforced by a test.
- One gates script: `scripts/gates.py` is the only gate logic; `Makefile` and CI only call it. It must run identically via `uv run python scripts/gates.py` (Windows without `make`), `make gates`, and CI.
- Logging: stdlib `logging` with a JSON formatter (no logging library).
- Config: `pydantic-settings`; secrets as `SecretStr`; `.env` never read by agents, never committed.
- Every dependency has ARM64 wheels. Lockfile (`uv.lock`) committed; CI uses `uv sync --locked`.
- CI: third-party actions pinned to full commit SHA; workflow `permissions: contents: read` by default.
- Containers: non-root, no published ports, `restart: unless-stopped`, memory/CPU limits.
- Line endings normalized to LF via `.gitattributes` (Owner works on Windows).

## Acceptance criteria
| AC | Criterion | Evidence |
|---|---|---|
| AC-01 | Root commit on `main` contains exactly `AGENTS.md` and `docs/context.md`, sha256 equal to the Baseline row. `CLAUDE.md` is the single line `@AGENTS.md`. `docs/STATUS.md` follows Appendix D. `docs/phases/P00-foundation/contract.md` and `increments.md` are byte-identical to the Owner-approved drafts (sha256 in the INC-00-01 report). | `git show --stat <root>`; `sha256sum` output in report |
| AC-02 | Docs skeleton exists: `README.md`, `docs/{ARCHITECTURE,ROADMAP,CODING_STANDARDS,TESTING_STRATEGY,TECHNICAL_DEBT,THIRD_PARTY_SKILLS}.md`, `docs/adr/0000-template.md` (fields of §13.10), `docs/data-contracts/{README,TEMPLATE}.md`, `docs/sources/{README,TEMPLATE}.md` (fields of §10), `TECHNICAL_DEBT.md` table with the §13.10 columns. `ROADMAP.md` links to context §12 instead of copying it. | `tests/unit/test_repo_layout.py` (added in INC-00-02) |
| AC-03 | `uv sync --locked` succeeds on a clean clone with Python 3.12; `uv.lock` committed; all §11 module packages import; `test_domain_does_not_import_infrastructure` passes. | CI log; named test |
| AC-04 | `scripts/gates.py` runs format, lint, types, tests, coverage, docs-layout (and security from INC-00-03; docker reported N/A locally with reason) and writes `gates.json` (per gate: `name`, `status` PASS/FAIL/N/A, `reason`, `duration_s`, `tool_version`; top-level `git_sha`, `timestamp_utc`) and `gates.md`. Exit code ≠ 0 if any gate is FAIL. | `tests/unit/test_gates.py` incl. `test_failing_gate_sets_nonzero_exit` |
| AC-05 | `.github/workflows/ci.yml` runs on `pull_request` and `push` to `main`, executes `scripts/gates.py`, uploads `gates.json` + `gates.md` as an artifact; all actions SHA-pinned; default `permissions: contents: read`. | Green CI run on the PR head SHA; workflow file |
| AC-06 | Security gate: `pip-audit` with no unresolved high/critical; `detect-secrets` scan clean against a committed baseline; a planted fake token makes the secret gate FAIL. `.env*` ignored except `.env.example`, which holds placeholders only. | `test_secret_gate_detects_planted_token`; `gates.json` security = PASS in CI |
| AC-07 | Branch protection on `main`: PR required, required status checks = the gates job (+ the Docker job after INC-00-05), force pushes and deletions blocked, applies to admins. | `gh api repos/KastaTM/card-market-tracker/branches/main/protection` output |
| AC-08 | Settings load from environment / `.env` via `pydantic-settings`; secret fields are `SecretStr` and never appear in logs, `repr` or CLI output; invalid or missing required config → exit code 2 and `error_category=CONFIG_ERROR`. | `test_secrets_never_logged`, `test_invalid_config_exit_code` |
| AC-09 | Logs are JSON lines with `ts` (UTC, ISO-8601, tz-aware), `level`, `logger`, `event`, `run_id`; errors add `error_category` from a closed enum documented in `docs/ARCHITECTURE.md`. One `run_id` per CLI invocation, propagated to every record. | `test_log_format`, `test_run_id_propagates` |
| AC-10 | An in-process metric catalog defines exactly the §6.6 baseline metric names, no more, no less. | `test_metric_catalog_matches_context` |
| AC-11 | `uv run cmt --version` prints the `pyproject` version; `uv run cmt healthcheck` prints a JSON status and exits 0 when healthy, 1 when unhealthy (e.g. data dir not writable). | `test_cli_version`, `test_healthcheck_ok`, `test_healthcheck_unwritable_data_dir` |
| AC-12 | Docker image builds for `linux/amd64` and `linux/arm64` in CI; runs as a non-root UID; ARM64 smoke test runs `cmt healthcheck` in the arm64 image → exit 0; `HEALTHCHECK` uses `cmt healthcheck`; `docker-compose.yml` has `restart: unless-stopped`, memory/CPU limits and no `ports:`. | CI Docker job log on head SHA; `tests/unit/test_compose_policy.py` |
| AC-13 | `docs/threat-model/THREAT_MODEL.md` covers every §9 asset row with threats, controls, status (implemented in P0 / planned + phase) and residual risk; P0 controls link to the file or test that implements them. | File; fresh-context security review recorded in the INC-00-06 report |
| AC-14 | `docs/runbooks/backup-restore.md` marked `DRAFT — drill in P3`: SQLite online-backup procedure, WAL handling, SSD location, rotation policy, restore steps, verification (`PRAGMA integrity_check`), drill checklist. | File |
| AC-15 | ADR-0001 (packaging with uv) and ADR-0002 (SQLite in WAL mode for the MVP) exist with every §13.10 field and status `Accepted` after Owner approval. | Files; Lane A approval on their PRs |
| AC-16 | `.claude/settings.json` implements every §13.6 hook; hook logic lives in testable scripts under `scripts/hooks/`. Tests prove: edit of `docs/context.md`, an `Accepted` ADR, `docs/phases/*/decision.md` or `.env*` is blocked; reading `.env` is blocked; SessionStart injects `docs/STATUS.md`. `.claude/agents/{arq,qa,sec,reviewer,sre}.md` match the §13.1 table (tools, default model). `REVIEW.md` exists. | `tests/tooling/test_hooks.py`; files |
| AC-17 | `.claude/skills/` holds `cmt-status`, `cmt-phase-contract`, `cmt-phase-review`, `cmt-increment-brief`, `cmt-gates`, `cmt-phase-report`, `cmt-adr`, each with `SKILL.md` and an `evals/` file of 2–3 test prompts with a recorded result. | Files; eval results in the INC-00-08 report |
| AC-18 | `docs/THIRD_PARTY_SKILLS.md` holds an evaluation for each §14.2 tool: licence, evaluated commit, scripts reviewed (yes/no), runtime remote-loading check, verdict `ADOPT-LATER` / `REJECT` / `DEFER` with reason. Nothing is installed or vendored. | File (SPIKE-00-01 output) |

## Proposed scope changes (Owner decision)
- **PSC-01 — APPROVED by Owner 2026-11-28 (Lane A diff to `docs/context.md` §14.1):** rename `cmt-review` → `cmt-phase-review` and add `cmt-status` (Orchestrator, P0), matching the Owner's saved skills and `AGENTS.md`. Applied in INC-00-01 as a separate commit after the seed commit (the seed stays byte-identical to the Baseline). AC-17 already reflects it. Exact diff:
  ```diff
  -| `cmt-review` | Orchestrator | Checks the PR, the CI run on GitHub and AC evidence; issues the decision; updates STATUS | P0 |
  +| `cmt-phase-review` | Orchestrator | Checks the PR, the CI run on GitHub and AC evidence; issues the decision; updates STATUS | P0 |
  +| `cmt-status` | Orchestrator | Resumes and reconciles `docs/STATUS.md` with git and GitHub; states the next action | P0 |
  ```

## Increment plan
Order = dependency order. Briefs in `increments.md`.

| ID | Title | Lane | Covers | Depends on |
|---|---|---|---|---|
| INC-00-01 | Bootstrap: seed, phase docs, STATUS, docs skeleton, PSC-01 | A (bootstrap exception) | AC-01, AC-02 | — |
| INC-00-02 | Python project, gates script, CI | A (CI, new deps) | AC-03, AC-04, AC-05, AC-02 (test) | 01 |
| INC-00-03 | Security gates and secrets hygiene | A (security, deps) | AC-06 | 02 |
| O-1 | Owner: enable branch protection | Owner action | AC-07 (part 1) | 03 |
| INC-00-04 | Config, logging, metric catalog, CLI | A (secrets, deps) | AC-08, AC-09, AC-10, AC-11 | 03 |
| INC-00-05 | Docker multi-arch + ARM64 smoke test | A (CI, exposure) | AC-12, AC-07 (part 2) | 04 |
| INC-00-06 | Threat model, backup runbook, ADR-0001/0002 | A (ADRs, security) | AC-13, AC-14, AC-15 | 02 |
| SPIKE-00-01 | Third-party tooling evaluation | C (docs only) | AC-18 | 01 |
| INC-00-07 | Agent tooling: hooks, subagents, REVIEW.md | A (agent tooling) | AC-16 | 02 |
| INC-00-08 | Project skills | A (agent tooling) | AC-17 | 07, SPIKE-00-01 |

## Spikes
- **SPIKE-00-01** — *Which §14.2 tools are safe and useful enough to propose for adoption, and under what pinning?* · timebox 2 h · output: evaluation section in `docs/THIRD_PARTY_SKILLS.md` + at most one "Proposed scope change" per tool for the Owner. No code, nothing installed.

## Required tests
- **Unit:** gates script (statuses, exit code, JSON schema), config/secrets, log format and `run_id`, metric catalog, CLI, repo layout, import boundaries, compose policy.
- **Tooling:** hook scripts fed with sample Claude Code hook payloads (block / allow cases).
- **Integration:** `cmt healthcheck` run as a subprocess; container smoke test in CI (amd64 + arm64).
- **Contract / regression:** N/A in P0 — no external integration exists yet.

## Observability expectations
JSON logs with `run_id` and closed `error_category` enum (AC-09); §6.6 metric catalog in-process (AC-10); `cmt healthcheck` as the container health probe (AC-11, AC-12). Source health states arrive with adapters (P2).

## Security considerations
Threat-model rows (§9): API keys/Telegram token → AC-06, AC-08, AC-16 (`.env` hooks); Pi/endpoints → AC-12 (non-root, no ports); dependencies → AC-03 (lockfile), AC-06 (audit); agent tooling → AC-05 (SHA-pinned actions, read-only token), AC-16, AC-18 (evaluate only). Every increment is Lane A except SPIKE-00-01, so each gets Orchestrator review + Owner approval.

## Mandatory quality gates (§13.9)
| Gate | P0 rule |
|---|---|
| Functional acceptance | Every AC met with evidence |
| Formatting / lint | Required from INC-00-02 |
| Types | `mypy --strict src/` from INC-00-02 |
| Tests | Required from INC-00-02 (contract/regression suites N/A: no external integration) |
| Coverage | ≥ 80 % overall from INC-00-02; the ≥ 90 % domain rule is N/A (no domain code in P0) |
| Security | Audit + secret scan from INC-00-03; threat model at INC-00-06 |
| Architecture / DB | Fresh-context reviewer every increment; migrations N/A (no DB in P0) |
| Docs | Every increment |
| Docker | N/A until INC-00-05 (no image yet), required after |
| CI | N/A for INC-00-01 only (bootstrap exception); green on head SHA from INC-00-02 |

## Deliverables
Code: `pyproject.toml`, `uv.lock`, `src/card_market_tracker/` skeleton + `infrastructure/{config,logging,metrics}` + `cli/`, `scripts/gates.py`, `scripts/hooks/`, `Makefile`, `Dockerfile`, `docker-compose.yml`, `.github/workflows/ci.yml`, `.gitignore`, `.gitattributes`, `.dockerignore`, `.env.example`, `.python-version`, `.secrets.baseline`.
Agent tooling: `CLAUDE.md`, `.claude/settings.json`, `.claude/agents/*`, `.claude/skills/*`, `REVIEW.md`.
Docs: `README.md`, `docs/STATUS.md`, §11 docs skeleton, `docs/adr/0000-template.md`, ADR-0001, ADR-0002, data-contract and source templates, `docs/threat-model/THREAT_MODEL.md`, `docs/runbooks/backup-restore.md`, `docs/phases/P00-foundation/{contract,increments,report,decision,retro}.md`.

## Model profile
`Default (§13.8)`. Per increment (Claude Code model · effort):

| Increment | Model · effort | Why |
|---|---|---|
| INC-00-01 | Claude Sonnet 5.5 · medium | Git surgery + verbatim docs |
| INC-00-02 | Claude Sonnet 5.5 · medium | Routine tooling (`sre`-type work) |
| INC-00-03 | Claude Sonnet 5.5 · medium | Tooling; security review by Opus subagent |
| INC-00-04 | Claude Sonnet 5.5 · medium | Routine implementation |
| INC-00-05 | Claude Sonnet 5.5 · medium | Docker/CI (`sre`) |
| INC-00-06 | Claude Opus 5.5 · high | Threat model and ADRs |
| SPIKE-00-01 | Claude Opus 5.5 · high | Supply-chain / prompt-injection reading |
| INC-00-07 | Claude Opus 5.5 · high | Security-relevant hooks |
| INC-00-08 | Claude Sonnet 5.5 · medium | Skill authoring with `skill-creator` |
| Fresh-context reviewer (all) | Claude Opus 5.5 · high | §13.8 |

Escalation triggers (switch to Claude Opus 5.5 · high, report the switch): a gate fails twice for the same reason; CI differs from local `gates.json`; any ARM64-only failure; any hook that could block the Executor from its own allowed work.
