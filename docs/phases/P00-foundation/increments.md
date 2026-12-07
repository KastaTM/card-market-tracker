# P00 — Foundation · Increment briefs

Contract: `docs/phases/P00-foundation/contract.md`. Template: context Appendix E.
Every increment: test-first where code exists; fresh-context review before the PR; PR labelled `lane:A|B|C`; Increment Report (Appendix F) as PR body; STATUS row updated in the same PR; stop, do not merge.

---

## INC-00-01

```
INC-00-01 — Bootstrap: seed, phase docs, STATUS, docs skeleton, PSC-01     Lane: A (bootstrap exception)
Covers: AC-01, AC-02 (files)      Depends on: —
```
**Change:**
0. Legacy history (Owner confirms both paths in-session before anything moves): `git bundle create <outside>/cmt-legacy-<YYYYMMDD>.bundle --all`; `git bundle verify`; move `.git` to `<outside>/cmt-legacy-git/` (move, never delete); `git init -b main`; `git remote add origin https://github.com/KastaTM/card-market-tracker.git`. Confirm the working tree then holds only `AGENTS.md` and `docs/context.md`.
1. Verify both files against the contract's Baseline sha256. Mismatch → stop and ask the Owner.
2. Seed commit on `main`: `chore: seed AGENTS.md and project context` (those two files only). Push `main`. This is the only direct push to `main` in the project.
3. Branch `docs/inc-00-01-bootstrap`: add `CLAUDE.md` (`@AGENTS.md`), `docs/phases/P00-foundation/contract.md` + `increments.md` **verbatim** from the Owner's approved files (record sha256), `docs/STATUS.md` (Appendix D; P00 increments `planned`, INC-00-01 `in review`).
4. Docs skeleton: `README.md` (what CMT is, links to AGENTS.md/context), `docs/ARCHITECTURE.md` (pointer to context §6 + error-category section placeholder), `docs/ROADMAP.md` (links context §12; no copy), `docs/CODING_STANDARDS.md`, `docs/TESTING_STRATEGY.md`, `docs/TECHNICAL_DEBT.md` (empty table, §13.10 columns), `docs/THIRD_PARTY_SKILLS.md` (empty register), `docs/adr/0000-template.md`, `docs/data-contracts/{README,TEMPLATE}.md`, `docs/sources/{README,TEMPLATE}.md`. Short; each points to the context section it refines instead of restating it.
5. Apply PSC-01 (Owner-approved 2026-11-28) to `docs/context.md` §14.1 exactly as written in `contract.md`, as its own commit `docs(context): align §14.1 Orchestrator skill names (PSC-01)`. No other change to `docs/context.md`.
6. Create GitHub labels `lane:A`, `lane:B`, `lane:C` (ask the Owner before running `gh label create`).

**Tests:** none (no code). Evidence = `git show --stat` of the root commit + sha256 listing in the report.
**Out of scope:** any code, `pyproject`, CI, hooks, ADR content beyond the template; any `docs/context.md` or `AGENTS.md` change other than PSC-01; pushing any legacy branch or tag.
**Done when:** fresh-context review OK · STATUS updated · Orchestrator review + Owner approval (gates N/A per bootstrap exception).

---

## INC-00-02

```
INC-00-02 — Python project, gates script, CI     Lane: A (CI, new dependencies)
Covers: AC-02 (test), AC-03, AC-04, AC-05      Depends on: INC-00-01
```
**Change:** `pyproject.toml` (Python 3.12, package `card_market_tracker`, version `0.0.1`), `.python-version`, `uv.lock`; dev deps `ruff`, `mypy`, `pytest`, `pytest-cov` (Owner-approved via this contract). `src/card_market_tracker/` with the §11 packages as empty `__init__.py`. `scripts/gates.py` (gates: format, lint, types, tests, coverage ≥ 80 %, docs-layout; security and docker reported `N/A` with reason until their increments) → `gates.json` + `gates.md`; `Makefile` targets `gates test fmt lint typecheck` calling it. `.gitignore`, `.gitattributes` (LF). `.github/workflows/ci.yml`: `pull_request` + `push: main`, `uv sync --locked`, `scripts/gates.py`, upload `gates.json`/`gates.md`; actions pinned by full SHA (comment with tag); `permissions: contents: read`.
**Tests:** `tests/unit/test_gates.py` (PASS/FAIL/N/A, JSON schema, `test_failing_gate_sets_nonzero_exit`), `tests/unit/test_repo_layout.py` (AC-02 files), `tests/unit/test_import_boundaries.py::test_domain_does_not_import_infrastructure` (AST scan).
**Out of scope:** security tools (INC-00-03), runtime deps, CLI, Docker.
**Done when:** gates PASS locally and in CI on head SHA · reviewer OK · STATUS updated · Owner approval.

---

## INC-00-03

```
INC-00-03 — Security gates and secrets hygiene     Lane: A (security, new dependencies)
Covers: AC-06      Depends on: INC-00-02
```
**Change:** add dev deps `pip-audit` and `detect-secrets`. `scripts/gates.py` security gate = `pip-audit` (fail on high/critical, explicit ignore list file with reason + expiry if ever needed) + `detect-secrets scan` against committed `.secrets.baseline`. `.env.example` with placeholder values only; `.gitignore` covers `.env*` except `.env.example`. After merge, ask the Owner to run O-1.
**Tests:** `test_secret_gate_detects_planted_token` (temp dir, fake token → FAIL), `test_audit_gate_reports_fail_on_high` (stubbed tool output).
**Out of scope:** config loading code (INC-00-04), Trail of Bits / Semgrep (SPIKE-00-01 decides).
**Done when:** gates PASS incl. security in CI on head SHA · reviewer OK · STATUS updated · Owner approval.

---

## O-1 (Owner action, not an Executor increment)

After INC-00-03 merges, the Owner enables branch protection on `main` (PR required, required check = CI gates job, block force-push and deletion, include administrators; 0 required approvals — single maintainer). The next Executor pastes `gh api repos/KastaTM/card-market-tracker/branches/main/protection` output into its report as AC-07 evidence.

---

## INC-00-04

```
INC-00-04 — Config, logging, metric catalog, CLI     Lane: A (secrets handling, new dependencies)
Covers: AC-08, AC-09, AC-10, AC-11      Depends on: INC-00-03
```
**Change:** runtime deps `pydantic`, `pydantic-settings`. `infrastructure/config.py` (settings from env/`.env`, prefix `CMT_`, `SecretStr` for secrets, data dir setting), `infrastructure/logging.py` (stdlib JSON formatter, UTC `ts`, `run_id` contextvar, closed `ErrorCategory` enum), `infrastructure/metrics.py` (§6.6 catalog, in-process counters/histogram, no exporter), `cli/` entry point `cmt` (`--version`, `healthcheck` → JSON status, exit 0/1; config error → exit 2). Document the error categories in `docs/ARCHITECTURE.md`; update `.env.example`. Record the missing exporter in `TECHNICAL_DEBT.md`. CLI built with stdlib `argparse` (no CLI library).
**Tests:** `test_secrets_never_logged`, `test_invalid_config_exit_code`, `test_log_format`, `test_run_id_propagates`, `test_metric_catalog_matches_context`, `test_cli_version`, `test_healthcheck_ok`, `test_healthcheck_unwritable_data_dir` (subprocess).
**Out of scope:** Telegram, HTTP, DB, scheduler, `/health` endpoints, source health states.
**Done when:** gates PASS in CI on head SHA · reviewer OK · AC-07 evidence attached · STATUS updated · Owner approval.

---

## INC-00-05

```
INC-00-05 — Docker multi-arch + ARM64 smoke test     Lane: A (CI change, network exposure)
Covers: AC-12, AC-07 (part 2)      Depends on: INC-00-04
```
**Change:** `Dockerfile` (multi-stage, `python:3.12-slim` pinned by digest, uv install from lockfile, non-root user, `HEALTHCHECK CMD cmt healthcheck`), `.dockerignore` (excludes `.env*`, `.git`), `docker-compose.yml` (`restart: unless-stopped`, `mem_limit`/`cpus`, no `ports:`, data volume). CI job `docker`: buildx for `linux/amd64,linux/arm64`; smoke test `cmt healthcheck` + non-root check (`id -u` ≠ 0) in the arm64 image — native `ubuntu-24.04-arm` runner if available to the repo, otherwise QEMU (the report says which). No image push. `gates.py` docker gate: `N/A` locally with reason, reads CI result in CI. After merge, ask the Owner to add the `docker` job to required checks.
**Tests:** `tests/unit/test_compose_policy.py` (restart policy, limits, no ports, non-root); CI smoke steps.
**Out of scope:** registry publishing, Pi deployment, volumes on SSD (P3).
**Done when:** both arch builds + arm64 smoke green on head SHA · reviewer OK · STATUS updated · Owner approval.

---

## INC-00-06

```
INC-00-06 — Threat model, backup runbook, ADR-0001/0002     Lane: A (ADRs, security)
Covers: AC-13, AC-14, AC-15      Depends on: INC-00-02
```
**Change:** `docs/threat-model/THREAT_MODEL.md` (every §9 row: threats, controls, status, residual risk, link to implementing file/test). `docs/runbooks/backup-restore.md` (`DRAFT — drill in P3`; content per AC-14). `docs/adr/0001-packaging-with-uv.md`, `docs/adr/0002-sqlite-wal-for-mvp.md` with every §13.10 field, status `Proposed` in the PR → `Accepted` only after Owner approval (Executor flips status in the same PR once the Owner says so in the PR).
**Tests:** extend `test_repo_layout.py` with the new files; ADR field check (`test_adr_fields`).
**Out of scope:** scheduler ADR (P2), identity ADRs (P1), any SQLite code.
**Done when:** gates PASS in CI · fresh-context security review recorded · STATUS updated · Owner approval.

---

## SPIKE-00-01

```
SPIKE-00-01 — Third-party tooling evaluation     Lane: C (docs only)
Covers: AC-18      Depends on: INC-00-01      Timebox: 2 h
```
**Question:** for each §14.2 tool (Superpowers, Trail of Bits skills, Claude Code built-ins, GitHub Code Review / `anthropics/claude-code-action`, `skill-creator`): is it safe and useful inside our process, and at which pinned commit?
**Change:** evaluation table in `docs/THIRD_PARTY_SKILLS.md` (licence, commit evaluated, `SKILL.md` + scripts read yes/no, remote-instruction loading at runtime yes/no, overlap with our process, verdict `ADOPT-LATER` / `REJECT` / `DEFER`, reason). Each `ADOPT-LATER` becomes a "Proposed scope change" in the report for the Owner.
**Tests:** none (docs). Gates still run (docs-layout).
**Out of scope:** installing, vendoring, or enabling anything; GitHub App installation.
**Done when:** gates PASS in CI · Orchestrator review · STATUS updated.

---

## INC-00-07

```
INC-00-07 — Agent tooling: hooks, subagents, REVIEW.md     Lane: A (agent tooling)
Covers: AC-16      Depends on: INC-00-02
```
**Change:** `.claude/settings.json` wiring the §13.6 hooks to Python scripts in `scripts/hooks/` (post-edit ruff format + fix on the edited file; pre-edit block for `docs/context.md`, ADRs whose status is `Accepted`, `docs/phases/*/decision.md`, `.env*`; pre-read/command block for `.env` and secrets; stop hook = lint + unit tests, red → report blocked; SessionStart = inject `docs/STATUS.md`). `.claude/agents/{arq,qa,sec,reviewer,sre}.md` per §13.1 (tools; models as Claude Code aliases `opus` / `sonnet`). `REVIEW.md` (review-only rules: diff vs brief + context, defects with file:line, scope creep, missing tests, security). `AGENTS.md` is Executor-read-only: if it needs updating (e.g. "Executor workflow" step 4), propose the diff in the report.
**Tests:** `tests/tooling/test_hooks.py` — each block case and an allowed-edit case, using sample hook JSON payloads; SessionStart output contains STATUS content.
**Out of scope:** `fe` subagent; third-party hooks/plugins; GitHub-side Claude review.
**Done when:** gates PASS in CI · reviewer = new `reviewer` subagent **and** one fresh generic subagent (both recorded) · STATUS updated · Owner approval.

---

## INC-00-08

```
INC-00-08 — Project skills     Lane: A (agent tooling)
Covers: AC-17      Depends on: INC-00-07, SPIKE-00-01
```
**Change:** `.claude/skills/` with `cmt-status`, `cmt-phase-contract`, `cmt-phase-review`, `cmt-increment-brief`, `cmt-gates`, `cmt-phase-report`, `cmt-adr`. The Orchestrator-side skills (`cmt-status`, `cmt-phase-contract`, `cmt-phase-review`) are committed from the files the Owner attaches (the Owner's saved skills), unmodified; the rest are built with Anthropic `skill-creator`. Each skill gets `evals/` with 2–3 test prompts and the recorded result. `cmt-gates` and `cmt-phase-report` read `gates.json` / `gh` and never invent results. Register them in `docs/THIRD_PARTY_SKILLS.md` as first-party.
**Tests:** `test_skills_have_frontmatter_and_evals` (structure check); eval results in the report. Markdown skill files are exempt from the ~400-line guideline.
**Out of scope:** P1+ skills; vendoring third-party skills.
**Done when:** gates PASS in CI · reviewer OK · STATUS updated · Owner approval → Executor prepares the Phase Completion Report (Appendix B) as `report.md`.
