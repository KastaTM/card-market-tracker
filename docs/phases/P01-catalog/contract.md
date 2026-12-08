# P01 — Catalog & canonical identity · Phase Contract

| | |
|---|---|
| Status | APPROVED by Owner 2026-12-08 (incl. OD-06). OD-01, OD-02, OD-03 decided 2026-12-08; OD-04, OD-05 open |
| Drafted | 2026-12-08 by Orchestrator (skill `cmt-phase-contract`) |
| Source | `docs/context.md` v2.4 §4, §5, §6, §11, §12 (P1 row), §13, §14.1, §15, Appendices A and E; P00 `decision.md` and `retro.md`; `docs/TECHNICAL_DEBT.md`; ADR-0001, ADR-0002 |
| Baseline | `main` @ `d69a07ac2ec8f27c4e9067b3da88030be126ea5c` · `AGENTS.md` sha256 `f6bd736825e2563a8e3a8f96bd89d69a53832eae77fe0a946c86ed932b2af3a1` · `docs/context.md` sha256 `5b7f9d853e81a4dd24a9edf25e339f4e6085b07f72963e8ba148381760b8a86c` |
| Entry check | P00 `PHASE CLOSED` 2026-12-08, tag `phase-00` (`docs/phases/P00-foundation/decision.md`). Roadmap dependency "P0" met. |

```
PHASE CONTRACT
Phase ID / Name:  P01 — Catalog & canonical identity
```

## Objective
Give CMT a persistent, game-agnostic canonical catalog of Pokémon TCG sets, singles and sealed products — with internal surrogate IDs, an external-ID mapping, an ADR-backed matching strategy and a candidate review queue — populated from a first legitimate catalog source through a versioned catalog data contract, so that P2 ingestion can attach observations to stable canonical identities.

## In scope
The context §12 P1 row, exactly, plus what it needs to exist (persistence and migrations):
1. **Owner-decision inputs as work items:** a source-assessment spike that informs Q2 (sealed coverage), Q4 (language priority) and the choice of first catalog source (§15).
2. **ADRs** for the canonical identity scheme and the matching strategy (§5.2, §6 "need ADRs in Phase 1", §13.10).
3. **Persistence foundation:** SQLAlchemy 2.x + Alembic (§7), SQLite settings per ADR-0002, reversible migrations, a verified backup before migrating an existing database (threat model row "planned (P1)").
4. **Catalog schema and domain model:** games, sets, singles (cards), sealed products, with the §5.3 attributes, §5.4 product lifecycle and first-seen fields, natural keys per §5.2 (language part of identity for both singles and sealed).
5. **Canonical IDs and external-ID mapping** `(source, external_id) → canonical_id` with match method, confidence and timestamps (§5.2).
6. **Matching strategy implementation** (pure domain, per the accepted ADR).
7. **Candidate review queue schema** (§5.2, §3 principle 4): unmatched records are stored as candidates, never dropped or force-matched.
8. **Catalog data contracts** (`docs/data-contracts/`) with Pydantic ingestion models, fixtures and contract tests.
9. **First catalog source:** registered in `docs/sources/`, imported by a CLI command, idempotent, failing loudly on zero items or invalid payloads.
10. **Sealed catalog coverage** by the route the Owner picks for Q2 (OD-02).

## Out of scope
- The generic adapter interface/framework, source health states (`HEALTHY`/`DEGRADED`/…), scheduling and the scheduler ADR (P2). The P1 importer is a single, directly invoked command.
- Market prices, price types, observations, history, snapshot ADR, `ANOMALOUS_INPUT` (P2–P3). The schema may hold `MSRP` as a catalog attribute only.
- Retail stores and listings (P4). The listing-state axis (§5.4) is not modelled in P1.
- Discovery engine, `NEW_SET`/`NEW_PRODUCT` events, and the candidate **resolution** workflow (link / reject UI or CLI) (P5). P1 delivers the queue schema and inserts into it.
- Alerts, Telegram, FastAPI, `/health` endpoints, dashboard.
- Running on the Pi, scheduled backups, restore drill (P3). P1 only backs up before a migration.
- Games other than Pokémon TCG (the `game` column exists; only Pokémon data is loaded). Graded products. Card images.
- HTML scraping of any catalog source unless the spike rates it `ALLOWED` and the Owner picks it (OD-03).
- New project skills (`cmt-data-contract`, `cmt-source-assessment`), the per-package coverage gate (TD-002), and any retro-driven process change: see "Proposed scope changes".
- Any change to `docs/context.md` or `AGENTS.md`.

## Dependencies
- P00 closed (met). Branch protection and CI from P00 in force.
- **Owner decisions** (see table below): OD-01 and OD-03 before INC-01-01 / INC-01-06; OD-02 before INC-01-08; OD-04 / OD-05 accept the ADRs before INC-01-03; OD-06 approves the new dependencies before INC-01-02 / INC-01-07.
- Network access from the Executor machine for SPIKE-01-01 (reading ToS / robots.txt / API docs) and for the single live import run of AC-13.

## Owner decisions (required; the Orchestrator does not decide these)
| ID | Decision | Input | Needed before |
|---|---|---|---|
| OD-01 | **DECIDED by Owner 2026-12-08: ES + EN in P01; JP deferred to a later phase (needs its own sets and a JP-to-international set mapping).** **Q4 — language priority**: ES only, ES + EN, or ES + EN + JP for P1 data loading. (Schema treats language as identity for any language regardless.) | SPIKE-01-01 coverage matrix | INC-01-01 |
| OD-02 | **DECIDED by Owner 2026-12-08: (a) curated sealed catalog file in the repo, maintained by the Owner.** **Q2 — sealed catalog route**: (a) a curated sealed catalog file maintained in the repo, (b) a catalog source that covers sealed, or (c) a mix. A choice that defers sealed beyond P1 would be a roadmap change. | SPIKE-01-01 sealed coverage | INC-01-08 |
| OD-03 | **DECIDED by Owner 2026-12-08: TCGdex (`docs/sources/tcgdex.md`); the Owner accepts the robots.txt reading (the `Disallow: /` targets crawlers, API use allowed).** **First catalog source** for singles, from the sources rated `ALLOWED` by SPIKE-01-01. | SPIKE-01-01 verdicts | INC-01-06 |
| OD-04 | Accept **ADR-0003 canonical identity scheme** (surrogate ID form, natural keys, candidate identity). | INC-01-01 PR | INC-01-03 |
| OD-05 | Accept **ADR-0004 matching strategy** (match methods, confidence semantics, which outcomes auto-link vs. go to the queue). | INC-01-01 PR | INC-01-05 |
| OD-06 | **APPROVED by Owner 2026-12-08.** Approve new runtime dependencies: `sqlalchemy` 2.x and `alembic` (decided in context §7, listed for Lane A), `httpx` (§7 "Proposed"). Each must have ARM64 wheels. No other dependency without a new Owner OK. | This contract | INC-01-02 (sqlalchemy, alembic), INC-01-07 (httpx) |

## Architectural constraints
- Domain code lives in `catalog/` (entities, value objects, repository **protocols**) and `normalization/` (matching). Neither imports `infrastructure` or `cli`; the existing `test_domain_does_not_import_infrastructure` must keep passing and cover both packages.
- Persistence lives in `infrastructure/db/` (SQLAlchemy models, repository implementations, engine). Alembic lives under `migrations/` (or the path ADR-0003 / INC-01-02 names) and is the only way to change the schema.
- Every connection applies ADR-0002: `journal_mode=WAL`, `synchronous=FULL`, `foreign_keys=ON`, `busy_timeout` > 0. Single writer; an import runs in explicit transactions, so a failed run leaves no partial batch.
- Identity: internal surrogate IDs only. External IDs live **only** in the mapping table and the candidate queue, never as primary or foreign keys of catalog tables (§5.2).
- Natural keys: single = `game, set, number, language, variant`; sealed = `game, set, product_type, language, edition/region` (§5.2). Exact column shapes are fixed by ADR-0003.
- Money: `Decimal` + ISO-4217 currency, never `float`, also in the database (no binary floating-point column). Time: UTC, timezone-aware in code; the DB storage form is stated in ADR-0003.
- Game-agnostic core: `game` is data; Pokémon- or source-specific parsing lives only in the source module (§6.2).
- External data is untrusted: validated by the catalog data contract's Pydantic models before it reaches the domain; zero items where items are expected is a failure (`EMPTY_RESULT`), never an empty success.
- Ingestion is idempotent: re-running an import with the same input changes no row counts and creates no duplicate mappings or candidates.
- Network: tests never touch the network (mock transport + fixtures). The client sets timeouts, a maximum response size, TLS verification on, an honest User-Agent, the per-source rate limit from `docs/sources/<id>.md`, and does not follow redirects to private, loopback or link-local addresses (threat model, External responses).
- Every new dependency has ARM64 wheels, proven by the CI `docker (linux/arm64)` job.

## Acceptance criteria
| AC | Criterion | Evidence |
|---|---|---|
| AC-01 | SPIKE-01-01 output: one `docs/sources/<id>.md` per assessed catalog candidate, every TEMPLATE field filled (ToS and robots.txt with date checked) and a verdict `ALLOWED` / `RESTRICTED` / `REJECTED`; plus `docs/phases/P01-catalog/spike-01-01-findings.md` with a coverage matrix (singles / sealed × ES / EN / JP), the evidence behind each cell, and an option list (not a decision) for OD-01, OD-02 and OD-03. | Files; Orchestrator review on the PR |
| AC-02 | `docs/adr/0003-canonical-identity.md` has every §13.10 field and fixes: surrogate ID form, natural keys for singles and sealed (language included in both), the external-ID mapping shape, candidate identity, timestamp and money storage forms, and how a game is represented. Status `Accepted` after Owner approval (OD-04). | File; `test_adr_fields`; Owner approval recorded on the PR |
| AC-03 | `docs/adr/0004-matching-strategy.md` has every §13.10 field and fixes: the closed set of match methods, the meaning of `match_confidence`, which outcomes link automatically and which go to the candidate queue, the "never force-match" rule, idempotency and re-match rules. Status `Accepted` after Owner approval (OD-05). | File; `test_adr_fields`; Owner approval recorded on the PR |
| AC-04 | `sqlalchemy` and `alembic` are in `pyproject.toml` and `uv.lock`; every engine connection applies the ADR-0002 PRAGMAs. | `test_sqlite_pragmas_applied` (asserts `journal_mode=wal`, `synchronous=2`, `foreign_keys=1`, `busy_timeout>0`); `security` gate PASS (pip-audit) |
| AC-05 | Every migration is reversible and matches the models: upgrade head → downgrade base → upgrade head succeeds on a temp DB with an identical schema; Alembic autogenerate against head reports no diff. `uv run cmt db upgrade` exits 0 on a fresh data dir. | `test_migrations_roundtrip`, `test_models_match_migrations`, `test_cli_db_upgrade` (subprocess) |
| AC-06 | `cmt db upgrade` on an existing database first writes a backup with the SQLite online backup API and checks it with `PRAGMA integrity_check` = `ok`; if the backup fails, no migration runs, exit code ≠ 0 and the log has `error_category=STORAGE_ERROR`. | `test_upgrade_backs_up_existing_db`, `test_upgrade_aborts_when_backup_fails` |
| AC-07 | Catalog schema and domain model: games, sets, singles and sealed products with surrogate PKs, the §5.3 attributes, the §5.4 product lifecycle enum, first-seen fields (`first_seen_at`, `first_seen_source`), unique constraints on the ADR-0003 natural keys, and the §5.3 sealed product types as a closed enum. A Spanish and an English ETB of the same set coexist as two products; inserting the same natural key twice fails. MSRP round-trips as `Decimal` with currency. | `test_single_natural_key_unique`, `test_sealed_natural_key_includes_language`, `test_msrp_roundtrips_as_decimal`, `test_lifecycle_enum_matches_context` |
| AC-08 | External-ID mapping table: `(source, external_id)` unique → canonical ID, with `match_method` (ADR-0004 enum), `match_confidence`, `created_at`, `updated_at` (UTC). No catalog table has an external ID as PK or FK. | `test_external_id_mapping_unique_per_source`, `test_external_ids_not_domain_identity` (schema inspection) |
| AC-09 | Candidate review queue schema: source, external ID, the validated ingestion record (JSON), a closed `reason` enum, a closed `status` enum (at least `OPEN`, `LINKED`, `REJECTED`), `first_seen_at`, `last_seen_at`. The same `(source, external_id)` never produces two `OPEN` candidates. | `test_candidate_queue_schema`, `test_candidate_not_duplicated` |
| AC-10 | Matching engine in `normalization/` implements ADR-0004 as pure domain logic returning a closed outcome (link to existing canonical / create canonical / candidate). Cases covered: existing mapping is reused; exact natural-key match links; a language or variant mismatch never matches; ambiguous or incomplete input becomes a candidate; running twice gives the same result. Tests written by the `qa` subagent, not the author. Coverage ≥ 90 % for `catalog/` and `normalization/`. | `test_match_existing_mapping_is_stable`, `test_match_exact_natural_key`, `test_language_mismatch_never_matches`, `test_ambiguous_goes_to_candidate`, `test_matching_is_idempotent`; `qa` authorship stated in the report; per-package coverage output (gate if PSC-01 is approved, otherwise `coverage report --include` output in the report) |
| AC-11 | Catalog data contract v1 for the OD-03 source: `docs/data-contracts/catalog-<source>-v1.md` from TEMPLATE, registered in the README table; Pydantic ingestion models reject missing required fields, wrong types and unexpected nulls; fixtures in `tests/fixtures/catalog/<source>/` (normal, missing field, malformed, pagination, empty, each relevant language) are small and sanitized; contract tests in `tests/contract/`. | Files; `tests/contract/test_catalog_<source>_contract.py` |
| AC-12 | Source client for the OD-03 source: `docs/sources/<id>.md` verdict `ALLOWED`; timeout, maximum response size, TLS verification, honest User-Agent, per-source rate limit, and no redirect to private / loopback / link-local addresses. No test touches the network. | `test_client_enforces_timeout_and_size_limit`, `test_client_rejects_private_redirect`, `test_client_sends_user_agent`, `test_no_network_in_tests` (socket guard) |
| AC-13 | `uv run cmt catalog import --source <id> [--set <code>]` imports sets and singles for the OD-01 languages: unmatched records go to the candidate queue; zero items → exit ≠ 0, `error_category=EMPTY_RESULT`, nothing written; invalid payload → `INVALID_PAYLOAD`, transaction rolled back; a second run with the same input changes no row counts; logs carry `run_id` and per-run counts; `products_processed_total` and `new_products_detected_total` are incremented. One live import of one set is run once and its log summary (counts, duration) is in the report. | `test_import_is_idempotent`, `test_unmatched_record_becomes_candidate`, `test_empty_result_fails`, `test_invalid_payload_rolls_back`, `test_import_updates_metrics`; live-run excerpt in the INC-01-07 report |
| AC-14 | Sealed products for the OD-01 languages are loaded by the OD-02 route through a versioned data contract (`docs/data-contracts/catalog-sealed-<route>-v1.md`) and the same matching engine; invalid entries fail validation with the entry identified; re-running is idempotent. | `test_sealed_import_is_idempotent`, `test_sealed_invalid_entry_reported`; contract file |
| AC-15 | Docs and Docker updated: `docs/ARCHITECTURE.md` describes the catalog, persistence and CLI commands; threat-model rows "Reversible migrations", "Verified backup before every migration", "Validation at the boundary" and "Source registry" move to `implemented (P1)` with links; new deliberate debt registered in `TECHNICAL_DEBT.md`; the CI arm64 smoke test runs `cmt db upgrade` on a temp data dir → exit 0. | Files; threat-model tests; CI `docker (linux/arm64)` log on head SHA |

## Proposed scope changes (Owner decision)
Not part of P01 unless the Owner approves. Each is a Lane A change.
- **PSC-01 — Per-package coverage gate (closes TD-002).** `scripts/gates.py` enforces ≥ 90 % for `catalog/` and `normalization/` and "never lower than `main`". TD-002's revisit horizon is "before the first domain code (P1)". Without it, AC-10's coverage evidence is manual. *Orchestrator recommends approving it as an extra increment INC-01-00 (Lane A, CI) before INC-01-03.*
- **PSC-02 — `cmt-data-contract` skill** (§14.1, "needed from P1"): scaffolds a contract + Pydantic model + contract-test stub. Built with `skill-creator`, with evals. Useful for INC-01-06 and INC-01-08.
- **PSC-03 — `cmt-source-assessment` skill** (§14.1, "P1–P2"): would standardise SPIKE-01-01 and every P2/P4 source spike. If approved, build it before SPIKE-01-01 or run the spike first and derive the skill from it.
- **PSC-04 — P00 retro items 1, 2, 4 and 5 (process).** A Lane A diff to `AGENTS.md` and the `cmt-gates` / `cmt-phase-report` skills: Lane A PRs carry a recorded Orchestrator review before merge; `sec` runs on any diff under `scripts/hooks/`, `.claude/`, `.github/` or secrets handling; a report addendum when rework lands after `report.md`; STATUS phase fields kept current. Until approved, this contract already applies items 1 and 2 to P01 PRs (see Security considerations).
- **PSC-05 — P00 retro item 3 / TD-007.** Replace part of the regex shell guard with Claude Code permission deny rules in `.claude/settings.json`, and revisit TD-007.
- Carried Owner items from P00, not in this contract: PSC-S1, PSC-S2, PSC-S4 (P00 report), GitHub 2FA. (The agent token without Administration rights was set up on 2026-12-08.)

## Increment plan
Order = dependency order. Briefs in `increments.md`.

| ID | Title | Lane | Covers | Depends on |
|---|---|---|---|---|
| SPIKE-01-01 | Catalog source assessment (singles, sealed, languages) | C (docs only) | AC-01 | — |
| OD-01 / OD-03 | Owner: language priority (Q4), first catalog source | Owner decision | — | SPIKE-01-01 |
| INC-01-01 | ADR-0003 canonical identity + ADR-0004 matching strategy | A (ADRs, identity, matching) | AC-02, AC-03 | SPIKE-01-01, OD-01 |
| INC-01-02 | Persistence foundation: SQLAlchemy, Alembic, `cmt db upgrade`, backup before migrate | A (new deps, migrations, CI) | AC-04, AC-05, AC-06, AC-15 (Docker, threat model rows) | OD-06 |
| INC-01-03 | Catalog domain model and schema (games, sets, singles, sealed) | A (schema, identity) | AC-05, AC-07 | INC-01-01 (OD-04), INC-01-02 |
| INC-01-04 | External-ID mapping and candidate review queue schema | A (schema, identity) | AC-05, AC-08, AC-09 | INC-01-03 |
| INC-01-05 | Matching engine | A (matching) | AC-10 | INC-01-04 (OD-05) |
| INC-01-06 | Catalog data contract v1 for the first source (models, fixtures, contract tests) | A (new data contract) | AC-11 | INC-01-01, OD-03 |
| INC-01-07 | First catalog source: client and `cmt catalog import` | A (new dep, network) | AC-12, AC-13, AC-15 (threat model, ARCHITECTURE) | INC-01-05, INC-01-06, OD-06 |
| OD-02 | Owner: sealed catalog route (Q2) | Owner decision | — | SPIKE-01-01 |
| INC-01-08 | Sealed catalog via the OD-02 route | A (new data contract) | AC-14, AC-15 (docs) | INC-01-05, OD-02 |

INC-01-02 has no decision dependency other than OD-06 and can run in parallel with SPIKE-01-01. INC-01-06 can run in parallel with INC-01-03…05.

## Spikes
- **SPIKE-01-01** — *Which catalog sources can CMT legitimately use for Pokémon TCG sets, singles and sealed products in ES / EN / JP, and how complete is each?* · timebox 3 h · output: `docs/sources/<id>.md` per candidate + `spike-01-01-findings.md` (coverage matrix, verdicts, options for OD-01/02/03). No code, no adapter, no bulk downloads; at most a few manual API calls within the documented limits.

## Required tests
- **Unit:** domain entities and enums, natural-key rules, matching outcomes (by `qa`), Pydantic ingestion models, CLI argument handling, client limits (mock transport).
- **Integration:** temp-file SQLite: PRAGMAs, migration round-trip, model/migration drift, backup before migrate, repository round-trips, end-to-end import from fixtures through matching into the DB (idempotency, rollback, candidates); `cmt db upgrade` and `cmt catalog import` as subprocesses.
- **Contract:** `tests/contract/` for each catalog data contract (missing fields, type changes, unexpected nulls, pagination, empty page, language values).
- **Regression:** N/A at phase start (no external-input bug yet); every bug caused by source input during P01 leaves a fixture + failing test in `tests/regression/`.

## Observability expectations
Import runs log JSON with `run_id`, `source`, counts (`fetched`, `linked`, `created`, `candidates`, `rejected`) and duration; failures use the existing `ErrorCategory` values (`EMPTY_RESULT`, `INVALID_PAYLOAD`, `SCHEMA_CHANGED`, `NETWORK_ERROR`, `RATE_LIMITED`, `SOURCE_UNAVAILABLE`, `STORAGE_ERROR`). Metrics from the §6.6 catalog only: `provider_requests_total`, `provider_errors_total`, `products_processed_total`, `new_products_detected_total`, `adapter_duration_seconds`. No new metric names (AC-10 of P00 stays true). Source health states arrive in P2.

## Security considerations
Threat-model rows (`docs/threat-model/THREAT_MODEL.md`):
- **Database / history:** reversible migrations (AC-05), verified backup before migration (AC-06), validation at the boundary (AC-11, AC-14). Residual risk stays high until P3 backups run on the Pi.
- **External responses:** schema validation (AC-11), size and time limits, TLS, redirect policy (AC-12) are pulled forward from P2 for the catalog client only; source registry with ToS / robots.txt before any import (AC-01, AC-12).
- **Dependencies:** three new runtime dependencies (OD-06), pinned in `uv.lock`, audited by the security gate, ARM64 proven in CI.
- **Agent tooling:** none added. Process rules from the P00 retro applied to P01 PRs without changing `AGENTS.md`: (1) every Lane A PR gets a recorded Orchestrator review (PR comment) before merge; (2) `sec` reviews INC-01-02 (`.github/` change) and INC-01-07 (network client).
- Every increment is Lane A except SPIKE-01-01, so each needs gates + `reviewer` + `arq` (schema/identity/matching) + Orchestrator review + Owner approval.

## Mandatory quality gates (§13.9)
| Gate | P01 rule |
|---|---|
| Functional acceptance | Every AC met with evidence |
| Formatting / lint | Required, every increment |
| Types | `mypy --strict src/` 0 errors |
| Tests | Unit + integration every increment; contract suite from INC-01-06; regression suite N/A until a source-input bug exists (then required) |
| Coverage | ≥ 80 % overall; ≥ 90 % for `catalog/` and `normalization/` (enforced by the gate if PSC-01 is approved, otherwise shown in the INC-01-05 and phase reports); never lower than `main` |
| Security | pip-audit and secret scan PASS; threat model updated in INC-01-02 and INC-01-07 |
| Architecture / DB | `reviewer` + `arq` sign-off on every Lane A increment; migrations reversible (AC-05) |
| Docs | ADRs, data contracts, source registry, ARCHITECTURE, TECHNICAL_DEBT as touched |
| Docker | Required: amd64 + arm64 builds and arm64 smoke (incl. `cmt db upgrade` from INC-01-02) |
| CI | Green on the PR head SHA, checked on GitHub. SPIKE-01-01 runs the same gates (docs-layout) |

## Deliverables
- Code: `catalog/` domain model and repository protocols; `normalization/` matching engine; `infrastructure/db/` (engine, models, repositories, backup-before-migrate); `migrations/` (Alembic env + catalog migrations); source client + importer for the OD-03 source; sealed import per OD-02; CLI `cmt db upgrade`, `cmt db current`, `cmt catalog import`; `pyproject.toml` / `uv.lock` with OD-06 dependencies; CI arm64 smoke extended.
- Tests: `tests/unit`, `tests/integration`, `tests/contract`, `tests/fixtures/catalog/`, `tests/regression/` (if needed).
- Docs: ADR-0003, ADR-0004; `docs/sources/<id>.md` per assessed candidate; `docs/data-contracts/catalog-*-v1.md` + README rows; `docs/ARCHITECTURE.md`; `docs/threat-model/THREAT_MODEL.md`; `docs/TECHNICAL_DEBT.md`; `docs/phases/P01-catalog/{contract,increments,spike-01-01-findings,report,decision,retro}.md`; `docs/STATUS.md` rows.

## Model profile
`Default (§13.8)`. Per increment (Claude Code model · effort):

| Increment | Model · effort | Why |
|---|---|---|
| SPIKE-01-01 | Claude Opus 5.5 · high | ToS / licence reading; untrusted web content |
| INC-01-01 | Claude Opus 5.5 · high | Identity and matching ADRs (`arq`) |
| INC-01-02 | Claude Sonnet 5.5 · medium | Routine persistence and CI (`sre`-type work) |
| INC-01-03 | Claude Sonnet 5.5 · medium | Schema per an accepted ADR; `arq` review on Opus |
| INC-01-04 | Claude Sonnet 5.5 · medium | Schema per an accepted ADR; `arq` review on Opus |
| INC-01-05 | Claude Opus 5.5 · high | AC-critical matching logic; tests by `qa` (Claude Sonnet 5.5 · medium) |
| INC-01-06 | Claude Sonnet 5.5 · medium | Contract, models, fixtures |
| INC-01-07 | Claude Sonnet 5.5 · medium | Client and importer; `sec` review on Opus |
| INC-01-08 | Claude Sonnet 5.5 · medium | Second import path on the same engine |
| Fixture sanitising, docs sync | Claude Haiku 5.5 | Mechanical work |
| `reviewer`, `arq`, `sec` (all) | Claude Opus 5.5 · high | §13.8 |

The §13.8 cross-phase escalation row is not used: its model is not confirmed available. Escalation triggers (switch to Claude Opus 5.5 · high and report the switch): a gate fails twice for the same reason; any schema or matching question not answered by ADR-0003/0004 (stop and ask the Orchestrator instead of deciding); a migration that cannot be made reversible; an ARM64-only failure; the source behaves differently from its contract (new fields, language values, pagination) in the live run.
