# PHASE COMPLETION REPORT — P01 Catalog & canonical identity

| | |
|---|---|
| Phase | P01 — Catalog & canonical identity ([contract](contract.md), [increments](increments.md)) |
| Proposed status | **INCOMPLETE (AC-01)**. Every AC except AC-01 is MET. AC-01 lacks only its evidence "Orchestrator review on the PR" (PR #16), which the Orchestrator can record during this review. Once recorded: READY_FOR_ACCEPTANCE. |
| Reported against | `origin/main` at `0817541` (2026-12-12), CI run [48907476894](https://github.com/KastaTM/card-market-tracker/actions/runs/48907476894) |
| Prepared by | Executor (Claude Opus 5.5), from `gh`, git and the CI `gates` artifact |

## PRs / increments ⚙

| ID | Lane | PR | Head | Merge commit | Merged |
|---|---|---|---|---|---|
| Contract (draft) | A | [#14](https://github.com/KastaTM/card-market-tracker/pull/14) | a3ae423 | b54c589 | 2026-12-07 |
| INC-01-02 — Persistence foundation | A | [#15](https://github.com/KastaTM/card-market-tracker/pull/15) | 2fb43b2 | 86900db | 2026-12-08 |
| SPIKE-01-01 — Catalog source assessment | C | [#16](https://github.com/KastaTM/card-market-tracker/pull/16) | 3ef3870 | b2b7ede | 2026-12-08 |
| OD-01…OD-03 recorded | C | [#17](https://github.com/KastaTM/card-market-tracker/pull/17) | beaf485 | 28d8156 | 2026-12-08 |
| INC-01-01 — ADR-0003, ADR-0004 | A | [#18](https://github.com/KastaTM/card-market-tracker/pull/18) | 435da95 | 692dcd2 | 2026-12-08 |
| INC-01-03 — Catalog domain model and schema | A | [#20](https://github.com/KastaTM/card-market-tracker/pull/20) | 5823e0d | 1608c89 | 2026-12-08 |
| INC-01-04 — External-ID mapping and review queue schema | A | [#22](https://github.com/KastaTM/card-market-tracker/pull/22) | 737c31d | 591a1ac | 2026-12-08 |
| ADR-0004 clarifications (Owner) | C | [#24](https://github.com/KastaTM/card-market-tracker/pull/24) | af4e841 | 12e4ddc | 2026-12-08 |
| INC-01-05 — Matching engine | A | [#25](https://github.com/KastaTM/card-market-tracker/pull/25) | 2cf3f8d | 6db923c | 2026-12-08 |
| INC-01-06 — Catalog data contract v1 (TCGdex) | A | [#27](https://github.com/KastaTM/card-market-tracker/pull/27) | ac86dfc | cef0512 | 2026-12-08 |
| INC-01-07 Owner decisions | C | [#29](https://github.com/KastaTM/card-market-tracker/pull/29) | 23a80e6 | 2513bb2 | 2026-12-08 |
| INC-01-07 — TCGdex client and `cmt catalog import` | A | [#30](https://github.com/KastaTM/card-market-tracker/pull/30) | 96f49af | f0f1ad8 | 2026-12-08 |
| Full-import script (Owner request) | C | [#32](https://github.com/KastaTM/card-market-tracker/pull/32) | 0125acf | 650de8f | 2026-12-09 |
| INC-01-07 follow-up — full-run fixes, TCG Pocket exclusion | A | [#33](https://github.com/KastaTM/card-market-tracker/pull/33) | 6ac0ca3 | 95da8df | 2026-12-11 |
| TD-009 deferral recorded | C | [#34](https://github.com/KastaTM/card-market-tracker/pull/34) | 4b0e1f2 | ea444a6 | 2026-12-11 |
| INC-01-08 — Sealed catalog (curated file) | A | [#35](https://github.com/KastaTM/card-market-tracker/pull/35) | f1f24a2 | 0817541 | 2026-12-12 |

STATUS-only PRs: #19, #21, #23, #26, #28, #31 (Lane C). Every increment and the spike in the contract plan is merged. 62 commits from `13c9f53` (tag `phase-00`) to `0817541`.

## Model profile used · specialists used

Model used, from each PR body:
- **Claude Opus 5.5:** INC-01-01, 01-02, 01-05, 01-06, 01-07, 01-08 and SPIKE-01-01.
- **Claude Sonnet 5.5 · medium:** INC-01-03 and 01-04, which ran in side sessions.
- **Deviation from the contract profile:** it lists Sonnet 5.5 · medium for several increments. The Owner asked to keep INC-01-05 to 01-08 in one Opus session.

Specialist subagents:
- `reviewer`: every Lane A PR.
- `arq`: #15, #18, #20, #22, #25.
- `sec`: #15 (`.github/` change) and #30 (network client).
- `qa`: wrote the AC-10 matching tests, on Sonnet 5.5; authorship stated in #25.
- `investigador`: research for SPIKE-01-01 and the INC-01-08 seed list.

## Objectives

The contract objective was a persistent, game-agnostic canonical catalog of Pokémon TCG sets, singles and sealed products, with:
- surrogate IDs;
- an external-ID mapping;
- ADR-backed matching;
- a candidate review queue;
- data loaded from a legitimate source through a versioned data contract.

All of it is delivered.

## Implemented

- **Persistence:** SQLite in WAL mode (ADR-0002) with SQLAlchemy 2 and Alembic. `cmt db upgrade` takes a verified online backup first; `cmt db current` reports the revision.
- **Domain (`catalog/`):** games, sets, singles and sealed products, closed enums, natural-key normalization, repository protocols and a `UnitOfWork`. It imports nothing outside the domain.
- **Matching (`normalization/`):** the ADR-0004 engine, which is pure and read-only, and `CatalogService`, which applies its outcomes in the caller's transaction.
- **Sources:**
  - **TCGdex** (`ALLOWED`, OD-03): data contract v1 and a shared hardened HTTP client (`infrastructure/http.py`). Its importer works per set, validates everything first and runs one `BEGIN IMMEDIATE` transaction per set.
  - **Curated sealed file** (OD-02): data contract v1, strict validation and an all-or-nothing import.
- **CLI:**
  - `cmt catalog import --source tcgdex [--set <id>]`;
  - `cmt catalog import --source curated-sealed`.
- **Full catalog loaded (Owner run, 2026-12-11/12, local DB):**
  - 217 of 221 TCGdex sets done, plus 2 reserved `misc` sets. TCG Pocket sets are excluded (Owner); `wp`, `jumbo`, `sp` and `rc` have no cards in TCGdex, so they fail with `EMPTY_RESULT` by design.
  - Products: 32,329 `en` and 23,483 `es` singles, 56,014 mappings, 0 candidates, `integrity_check` ok.
  - The curated seed list gives 12 sealed products (checked on a copy of that DB: 12 created, then 12 linked on the re-run).

## Architecture changes · ADRs · data contracts · database changes

- **ADRs:** [ADR-0003 canonical identity](../../adr/0003-canonical-identity.md) and [ADR-0004 matching strategy](../../adr/0004-matching-strategy.md), both `Accepted`. Owner approval OD-04 and OD-05 is recorded in a PR #18 comment.
- **Data contracts:**
  - [catalog-tcgdex-v1](../../data-contracts/catalog-tcgdex-v1.md), revised in #30 and #33, still V1;
  - [catalog-sealed-curated-v1](../../data-contracts/catalog-sealed-curated-v1.md).
- **Architecture:** [`ARCHITECTURE.md`](../../ARCHITECTURE.md) gains Catalog, Persistence and CLI sections. `infrastructure/sources/catalog_import.py` is shared by both importers.
- **Database:**
  - Alembic migrations for `game`, `card_set`, `product` (single-table, partial unique natural keys), the `variant` and `product_type` lookups, `external_id_mapping`, `candidate_product`, and a data migration for the `misc` sets.
  - Reversibility: every migration has a downgrade, proven by `test_migrations_roundtrip` (upgrade → downgrade base → upgrade), and `test_models_match_migrations` shows no autogenerate diff.
- **New dependencies (OD-06):** `sqlalchemy`, `alembic`, `httpx`. All are ARM64-safe; CI `docker (linux/arm64)` is green.

## Threat model changes · technical debt · observability

- **Threat model** ([`THREAT_MODEL.md`](../../threat-model/THREAT_MODEL.md)):
  - Now `implemented (P1)`: "Reversible migrations", "Verified backup before every migration" (only through `cmt db upgrade`), "Validation at the boundary" (TCGdex and the curated sealed files) and "Source registry".
  - Updated: the limits, TLS and redirect rows, and the residual risks.
- **Technical debt:** four new P01 items, none closed in P01.
  - TD-008: no full index on the catalog foreign-key columns.
  - TD-009: authorities never update non-key attributes. Deferred to P2 by the Owner, 2026-12-11.
  - TD-010: no source health, backoff or request budget (P2).
  - TD-011: the curated sealed files are not in the Docker image (P3).
- **Observability:** JSON logs with `run_id` and per-set and per-run counts, also logged when a run stops early. Metrics: `provider_requests_total`, `provider_errors_total`, `products_processed_total`, `new_products_detected_total`, `adapter_duration_seconds`. `httpx` and `httpcore` loggers are set to WARNING.

## Tests ⚙

Counts come from `uv run pytest <dir> --collect-only -q` on the local checkout at `0817541`. The result is from CI `gates.json` on `0817541`: **853 passed**, plus 2 skipped locally on Windows.

| Level | Tests | Note |
|---|---|---|
| unit | 466 | `tests/unit/` |
| integration | 64 | `tests/integration/`: SQLite on a temp dir, CLI subprocesses, mock HTTP transport |
| contract | 83 | `tests/contract/`: TCGdex and curated sealed contracts, fixtures in `tests/fixtures/catalog/tcgdex/` |
| tooling | 240 | `tests/tooling/`: gates, hooks, full-import script |
| regression | 0 as a separate level | Regressions from the live runs are pinned in the contract and integration suites. Examples: the `exu-%3F` ID encoding, TCG Pocket exclusion, and sets that are empty in one language. |

## Quality gates ⚙

From the `gates` artifact of CI run [48907476894](https://github.com/KastaTM/card-market-tracker/actions/runs/48907476894) on `08175415`:

| Gate | Result | Detail |
|---|---|---|
| format | PASS | ruff 0.17.6 |
| lint | PASS | ruff 0.17.6 |
| types | PASS | mypy 2.4.1 |
| tests | PASS | 853 passed in 27.57 s |
| coverage | PASS | 93.9 % overall (minimum 80 %) |
| docs-layout | PASS | |
| security | PASS | pip-audit: 57 packages, 0 vulnerabilities; detect-secrets: 169 files clean |
| docker | PASS | [amd64](https://github.com/KastaTM/card-market-tracker/actions/runs/48907476894/job/150414024158), [arm64](https://github.com/KastaTM/card-market-tracker/actions/runs/48907476894/job/150414023804) |

Per-package coverage for AC-10, from `coverage report --include` on the local checkout: `catalog/` + `normalization/` total **97 %**, with `matching.py` 98 % and `catalog_service.py` 91 %. PSC-01 was not approved, so this is manual evidence.

## Acceptance criteria

- **AC-01: NOT MET**
  - Present: `docs/sources/` has one file per assessed candidate (tcgdex, pokemontcg-io, pokemon-com-card-database, cardmarket-catalog, tcgcsv), each with a verdict; [`spike-01-01-findings.md`](spike-01-01-findings.md) has the coverage matrix and the OD options. Merged in #16.
  - Missing: the required evidence "Orchestrator review on the PR". PR #16 has no Orchestrator review comment (`gh pr view 16 --json comments,reviews`), so it is **NOT VERIFIED**.
- **AC-02: MET.** [ADR-0003](../../adr/0003-canonical-identity.md) has Status `Accepted`. `test_adr_fields` is in `tests/unit/test_repo_layout.py`. Owner approval OD-04 is in a PR #18 comment.
- **AC-03: MET.** [ADR-0004](../../adr/0004-matching-strategy.md) has Status `Accepted`. `test_adr_fields` covers it. Owner approval OD-05 is in a PR #18 comment.
- **AC-04: MET.** `sqlalchemy` and `alembic` are in `pyproject.toml` and `uv.lock`. `test_sqlite_pragmas_applied` is in `tests/unit/test_db.py`, and the security gate passes.
- **AC-05: MET.** `test_migrations_roundtrip` and `test_models_match_migrations` are in `tests/unit/test_db.py`; `test_cli_db_upgrade` is in `tests/integration/test_cli_subprocess.py`. The CI arm64 smoke runs `cmt db upgrade`.
- **AC-06: MET.** `test_upgrade_backs_up_existing_db` and `test_upgrade_aborts_when_backup_fails` are in `tests/unit/test_db.py`.
- **AC-07: MET.** `test_single_natural_key_unique`, `test_sealed_natural_key_includes_language` and `test_msrp_roundtrips_as_decimal` are in `tests/unit/test_catalog_schema.py`; `test_lifecycle_enum_matches_context` is in `tests/unit/test_catalog_domain.py`. The language rule also holds with real entries: `test_sealed_natural_key_includes_language_with_real_entries`.
- **AC-08: MET.** `test_external_id_mapping_unique_per_source` and `test_external_ids_not_domain_identity` are in `tests/unit/test_mapping_candidate_schema.py`.
- **AC-09: MET.** `test_candidate_queue_schema` and `test_candidate_not_duplicated` are in `tests/unit/test_mapping_candidate_schema.py`.
- **AC-10: MET.**
  - Tests in `tests/unit/test_matching.py`: `test_match_existing_mapping_is_stable`, `test_match_exact_natural_key`, `test_language_mismatch_never_matches`, `test_ambiguous_goes_to_candidate`, `test_matching_is_idempotent`.
  - `qa` authorship is stated in the PR #25 body.
  - Per-package coverage is 97 % (above).
- **AC-11: MET.** [catalog-tcgdex-v1](../../data-contracts/catalog-tcgdex-v1.md) is in the README table. Fixtures are in `tests/fixtures/catalog/tcgdex/`; tests are in `tests/contract/test_catalog_tcgdex_contract.py`.
- **AC-12: MET.**
  - [`docs/sources/tcgdex.md`](../../sources/tcgdex.md) has verdict `ALLOWED`.
  - `test_client_enforces_timeout_and_size_limit`, `test_client_rejects_private_redirect`, `test_client_sends_user_agent` and `test_no_network_in_tests` are in `tests/unit/test_http_client.py`.
  - A socket guard in `tests/conftest.py` blocks network access in tests.
- **AC-13: MET.**
  - `test_import_is_idempotent`, `test_unmatched_record_becomes_candidate`, `test_empty_result_fails`, `test_invalid_payload_rolls_back` and `test_import_updates_metrics` are in `tests/integration/test_tcgdex_import.py`.
  - The live run of set `det1` is in the PR #30 body: 36 created, then 36 linked, 37 s.
  - The full-catalog run is in "Implemented".
- **AC-14: MET.**
  - Contract: [catalog-sealed-curated-v1](../../data-contracts/catalog-sealed-curated-v1.md).
  - `test_sealed_import_is_idempotent` and `test_sealed_invalid_entry_reported` are in `tests/integration/test_sealed_import.py`; the contract suite is `tests/contract/test_catalog_sealed_curated_contract.py`.
  - Run on a copy of the real DB: 12 created, then 12 linked (PR #35).
- **AC-15: MET.**
  - [`ARCHITECTURE.md`](../../ARCHITECTURE.md) has the catalog, persistence and CLI sections.
  - The threat-model rows listed above are `implemented (P1)` with links.
  - TD-008…TD-011 are registered.
  - The CI `docker (linux/arm64)` job, which runs `cmt db upgrade` on a volume, is green on `0817541`.

## Known limitations

- Non-key attributes such as a name or date that the source corrects are not updated (TD-009, P2).
- There is no source health, backoff or request budget. A full TCGdex import takes about 43,000 requests and 11.4 h (TD-010, P2).
- The Docker image does not ship the curated sealed files (TD-011, P3).
- TCGdex has no cards for `wp`, `jumbo`, `sp` and `rc`, so those sets are not in the catalog.
- The sealed catalog is a 12-entry seed (Mega Evolution, Phantasmal Flames). Spanish names for later sets could not be verified, because `www.pokemon.com` serves an anti-bot page, which was not bypassed.
- Every seed entry has `region: GLOBAL`. The Owner has not yet chosen whether English sealed should be `EU`.

## Open issues

1. **Process: no Orchestrator review comment on any P01 Lane A PR** (#15, #18, #20, #22, #25, #27, #30, #33, #35) or on spike PR #16, although the contract's Security considerations require one before merge. The Owner merged each PR with an explicit per-PR OK. This is the cause of AC-01 NOT MET and is the main point for the Orchestrator's review and the retro (see PSC-04).
2. **STATUS phase-level fields are stale:**
   - "Next action" still points at INC-01-01.
   - The blockers line lists OD-04 and OD-05, which are decided.
   - The ADR-0002 foreign-keys exception is still needed before the first table rebuild, not "before INC-01-04".
   These are Orchestrator fields; the Executor did not edit them.
3. **Owner items still open:**
   - PSC-01 to PSC-05;
   - PSC-S1, PSC-S2, PSC-S4;
   - GitHub 2FA;
   - the region choice for English sealed products.

## Recommendation

Accept P01 once the Orchestrator has recorded its review of the SPIKE-01-01 output (AC-01) and of the Lane A PRs listed above. All technical evidence is in place: gates pass on `main`, every other AC is MET, and the catalog is loaded. Before P2:
- decide PSC-04, so the review step is enforced rather than skipped;
- refresh the STATUS phase fields.

READY_FOR_ORCHESTRATOR_REVIEW

---

## Addendum — RW-01 (2026-12-12)

Added after the REWORK_REQUIRED decision (P00 retro item 4). The sections above are unchanged.

- **RW-01 — regression suite:** PR #37, `lane:C`, merged; CI green on head `a1c6ead` (`gates`, `docker (linux/amd64)`, `docker (linux/arm64)`).
- 4 tests moved, not duplicated, into `tests/regression/test_tcgdex_live_run_bugs.py`: the `exu-%3F` / `exu-!` ID encoding (2 cases), TCG Pocket exclusion and a language with no cards. 5 sanitized fixtures in `tests/fixtures/regression/tcgdex/`. No change to `src/`.
- `gates.json` of `a1c6ead`: 8/8 PASS; 853 tests (unchanged, because the tests were moved); coverage 93.9 %; pip-audit 57 packages, 0 vulnerabilities; detect-secrets 176 files clean.
- This supersedes the "regression: 0 as a separate level" row of the Tests table above: `tests/regression/` now holds 4 tests.
- Outcome: P01 ACCEPTED, PHASE CLOSED 2026-12-12 (see [decision.md](decision.md)).
