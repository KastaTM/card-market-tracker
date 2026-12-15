# Card Market Tracker (CMT) — Project Context

| | |
|---|---|
| Version | 2.6 (2.5 + delegated reviews; the Executor merges after the Owner's OK on each PR, P02 retro 1) |
| Date | 2026-12-15 |
| Status | Baseline. The Orchestrator proposes changes; the Owner approves them. |
| Language | English for repo, code and docs. Conversations may be in Spanish. |

This file is the single source of truth for the project's purpose, scope, domain vocabulary, architecture principles and operating model. Detailed documents in `docs/` refine it. When they conflict, this file wins until an ADR or an Orchestrator decision updates it.

---

## 1. Identity

| Item | Value |
|---|---|
| Name / short name | Card Market Tracker / **CMT** |
| Initial domain | Pokémon TCG |
| Initial market | Europe, with **Spain** as the primary market |
| Currency | EUR |
| Production target | Raspberry Pi, ARM64, Docker, running 24/7 |
| Nature | Personal, single-user, non-commercial market-intelligence tool |

CMT discovers, collects, normalizes, stores and analyzes market data for trading cards and sealed products. The long-term aim is a personal "Bloomberg terminal for collectibles". The core is game-agnostic: Yu-Gi-Oh!, One Piece, Magic, Lorcana, Riftbound or sports cards must be addable later without redesigning it.

CMT does **not** buy, sell or trade automatically. Its job is reliable data, monitoring and opportunity discovery. Every score it computes is a prioritization aid, not financial advice.

## 2. Questions CMT must answer

1. What is this card or sealed product worth, and how has its price evolved?
2. Is the current price unusually low or high?
3. Has a product restocked, or has a retailer opened a preorder?
4. Has a new set, product or listing appeared that I didn't know about?
5. Is a shop selling materially below the market reference, all costs included?
6. Which monitored products show the strongest opportunities right now?
7. Later: what is my collection worth and how is it performing?

## 3. Product principles

1. **Watchlist + Discovery, both first-class.** The watchlist covers what we already know we care about. Discovery finds what we don't know yet. Discovery is part of the data model from Phase 1, even though its engine ships later.
2. **Historical-first.** CMT keeps its own observations. Accumulated history is the project's main strategic asset, and the goal is to stop depending on external providers for it.
3. **External data is untrusted.** Every external input is validated before it touches the domain. A broken adapter must fail loudly. It must never silently produce wrong data or "zero products".
4. **Never discard silently.** Anything that can't be matched or classified goes into a review queue.
5. **Legitimate sources only.** CMT respects robots.txt, terms of service and rate limits. It is never designed to get around anti-bot protection or access controls (see §10).
6. **Simplest architecture with clean boundaries.** No speculative infrastructure.
7. **Strict ordering:** Discovery → Reliable data → History → Analytics → Signals → Automation → ML. ML never comes before reliable data.

## 4. Scope

**In scope (MVP):** Pokémon TCG; EU/Spain; EUR; raw singles and sealed products; catalog, market prices, retail monitoring, discovery, history, watchlist, rule-based opportunities, Telegram alerts, observability.

**Out of scope unless the Orchestrator moves it in:** other TCGs or sports cards; automated buying or selling; marketplace features; native mobile apps; card recognition from photos; PSA/BGS/CGC graded valuation; forecasting and speculative ML; Kubernetes, Kafka, microservices or distributed infrastructure; cloud services without a demonstrated need; a native portfolio module (use an external tool such as Collectr for now, see Phase 11).

## 5. Domain model and vocabulary

### 5.1 Data pipeline (canonical terms)

```
Source ─► Raw payload ─► Ingestion record ─► Observation ─► Event ─► Signal ─► Opportunity ─► Alert
          (as fetched)   (validated,         (canonical     (state   (rule     (scored,       (delivered,
                          source-shaped)      or candidate   change)  output)   prioritized)   deduplicated)
                                              product)
```

| Term | Meaning |
|---|---|
| **Source** | An external provider: catalog API, market-price provider, retailer, marketplace, release-news source. |
| **Raw payload** | The response exactly as fetched. Kept briefly for debugging and regression fixtures. |
| **Ingestion record** | A validated record in the shape of one source, defined by that source's data contract. |
| **Observation** | A normalized fact: product (canonical or candidate) + source + `observed_at` + price/stock. |
| **Event** | A detected change between observations (price changed, restock, new listing…). |
| **Signal** | A rule that fired on events or history (PRICE_DROP, DISCOUNT…). |
| **Opportunity** | One or more signals, scored and prioritized. |
| **Alert** | A notification sent through a channel. Always deduplicated. |

External response shapes never leak past the ingestion record.

### 5.2 Canonical identity

- Every canonical entity has an internal surrogate ID. **External IDs never become domain identity.** They live in a mapping table: `(source, external_id) → canonical_id`, plus the match method, match confidence and timestamps.
- Natural keys help matching but are not the identity. For a single: `game, set, number, language, variant`. For sealed: `game, set, product_type, language, edition/region`.
- Language is part of identity for **both** singles and sealed products. A Spanish ETB and an English ETB are different products.
- A product that can't be matched becomes a **Candidate product** in the review queue. It is never silently dropped or force-matched.
- The identity scheme and the matching strategy are architecture-critical. Both need ADRs in Phase 1.

### 5.3 Product attributes

| Singles | Sealed |
|---|---|
| game, set, card number, name, rarity, language, variant (holo, reverse…), condition, release date, raw/graded flag (graded valued later) | game, set, product type, language, edition/region, exclusivity (retailer/regional/promo), MSRP if known, release date |

Initial sealed types: Booster Pack, Booster Bundle, Booster Box, Elite Trainer Box, Ultra Premium Collection, Collection Box, Tin, Blister, Special Collection, Promo, Retailer/Regional Exclusive.

### 5.4 States: two separate axes

The original draft mixed these together. They are distinct:

| Axis | Applies to | Values |
|---|---|---|
| **Product lifecycle** | Canonical product | `ANNOUNCED`, `RELEASED`, `DISCONTINUED`, `UNKNOWN` |
| **Listing state** | One store's listing | `COMING_SOON`, `PREORDER`, `IN_STOCK`, `OUT_OF_STOCK`, `DELISTED`, `UNKNOWN` |

First-seen data is kept for every product and every listing: `first_seen_at`, `first_seen_source`, `first_seen_store`, `first_seen_price`. Listings also carry `last_seen_at`.

### 5.5 Price types

Every price records its type, because a listed price is not the market value: `RETAIL_LISTING`, `MARKETPLACE_LOWEST`, `MARKETPLACE_TREND`, `MARKETPLACE_AVG_SOLD` (where available), `MSRP`. The list can grow through the data contracts.

### 5.6 Event, signal and alert types (single catalog)

| Type | Kind | Fires when | Introduced |
|---|---|---|---|
| `NEW_SET` | discovery | A set unknown to the catalog appears | P5 |
| `NEW_PRODUCT` | discovery | A canonical or candidate product appears for the first time | P5 |
| `NEW_LISTING` | discovery | A store lists a product for the first time | P5 |
| `PREORDER` / `COMING_SOON` / `LAUNCH` | lifecycle | A listing or product moves into that state | P5 |
| `RESTOCK` | retail | Listing goes `OUT_OF_STOCK → IN_STOCK` | P4 (event), P6 (alert) |
| `PRICE_DROP` | price | Price falls past a threshold against the previous observation | P4 / P6 |
| `DISCOUNT` | opportunity | Effective cost is below the market reference by a threshold | P8 |
| `WATCHLIST` | rule | A user-defined watch rule matches | P7 |
| `MARKET_ANOMALY` | quality | A market move is outside the expected range | P8+ |

System-health alerts are a separate channel and type family, for example `ADAPTER_FAILING` or `SOURCE_DEGRADED`. Market and system alerts are never mixed.

### 5.7 Conventions

- **Money:** `Decimal` with an explicit ISO-4217 currency. Never `float`. Spanish retail prices include VAT, and this is recorded per source.
- **Time:** stored in UTC and timezone-aware. Displayed in `Europe/Madrid`.
- **Effective acquisition cost** = price + shipping to Spain (+ marketplace fees, + FX, later). Opportunities compare effective cost, never the sticker price alone.

## 6. Architecture

### 6.1 Module map

```
Sources (catalog · market · retail · marketplaces · release news)
   │
   ▼
Adapters (one per source, isolated) ──► Validation ──► Normalization / Matching
                                                             │
                                          ┌──────────────────┴──────────────┐
                                          ▼                                 ▼
                                   Canonical catalog              Candidate review queue
                                          │
                                          ▼
                               Observations / History (persistence)
                                          │
              ┌──────────────┬────────────┼──────────────┬──────────────┐
              ▼              ▼            ▼              ▼              ▼
          Discovery      Watchlist    Analytics    Opportunity Eng.   Data quality
              └──────────────┴────────────┴──────┬───────┘
                                                 ▼
                                      Alerts (Telegram) + System alerts
```

### 6.2 Boundary rules

- Dependencies point inward: `adapters → normalization → domain`. Domain modules never import adapters, the HTTP layer or the database layer directly.
- Each source is an isolated adapter behind a shared interface. One broken adapter never affects the others.
- Every data boundary (external → ingestion → domain) has a versioned contract in `docs/data-contracts/`.
- Game-specific logic is isolated so other TCGs can be added (Phase 13).
- **Presentation is a client.** The dashboard (web, desktop or other, see Q6), the CLI and Telegram commands all read through a query/API layer. No UI touches the database or domain internals. The read API grows from P3 onwards, so the dashboard technology can change without touching the core.

### 6.3 Data quality and price confidence

- Observations are checked against recent history before they can produce signals. An outlier (a market around 80 EUR and an observation of 0.80 EUR) is flagged `ANOMALOUS_INPUT` and stored, but it never produces an opportunity.
- Enough metadata is kept to compute confidence later: number of sources, number of observations, freshness, dispersion, liquidity, source quality, price type, and sold vs. listed.
- Products with no history can still produce discovery and launch signals.

### 6.4 Storage and snapshot strategy (ADR in Phase 3)

The default proposal, designed for the Pi's storage:
- **Retail listings** are stored on change. A new row is written only when price or stock changes, and `last_seen_at` is updated otherwise. This keeps the full history without a row on every poll.
- **Market reference prices** are stored as at most one snapshot per product, source and price type per day, unless the value changes.
- Raw payloads are retained briefly (days), then pruned. Sanitized samples are promoted to fixtures when they matter.

### 6.5 Alerting rules

- Deduplication is mandatory. The dedup key is `(alert_type, product, store/listing, state fingerprint)`. An unchanged state never re-alerts, and repeated changes have a cooldown.
- Telegram is the first channel, behind a channel interface. The bot only talks to an allowlisted chat ID.
- If a channel fails, alerts are queued and retried, never lost or duplicated.

### 6.6 Observability (from Phase 0)

- Structured JSON logs carry a `run_id` per collector run and explicit error categories.
- Source health per adapter: `HEALTHY`, `DEGRADED`, `FAILED`, `DISABLED`, with consecutive-failure counters that trigger system alerts.
- Baseline metrics: `collector_runs_total`, `collector_failures_total`, `provider_requests_total`, `provider_errors_total`, `products_processed_total`, `new_products_detected_total`, `observations_created_total`, `anomalies_flagged_total`, `opportunities_detected_total`, `alerts_sent_total`, `adapter_duration_seconds`.
- `/health` and `/readiness` endpoints arrive when a service exists.
- An adapter that parses zero items where it usually finds items is a **failure**, not an empty result.

### 6.7 Failure-first checklist

Every component must state what happens on each of these: API down, rate limited, invalid JSON, HTML or selector change, currency or stock-semantics change, Telegram down, database locked, disk full, network loss, duplicate event, absurd price, process restart, power loss. External failures must never corrupt internal state. Ingestion is idempotent, so re-running it is always safe.

## 7. Technology stack

| Concern | Choice | Status |
|---|---|---|
| Language | Python 3.12+ | Decided |
| Validation / models | Pydantic v2 | Decided |
| ORM / migrations | SQLAlchemy 2.x + **Alembic** | Decided (Alembic added) |
| Database | SQLite, WAL mode | Decided for MVP. PostgreSQL only with an ADR and a real need |
| HTTP client | httpx | Proposed |
| Scheduling | APScheduler in-process, or cron | ADR in Phase 0/2 |
| API | FastAPI, once a service is useful | Deferred |
| Packaging | uv + `pyproject.toml` | Proposed (ADR in Phase 0) |
| Quality | Ruff (lint + format), mypy (strict on `src/`), pytest + coverage | Decided |
| Security tooling | pip-audit (or equivalent), secret scanning | Proposed |
| Containers | Docker, Docker Compose, multi-arch with buildx | Decided |
| CI | GitHub Actions with native ARM64 runners where available, otherwise QEMU | Decided |
| Alerts | Telegram Bot API | Decided |

Every dependency must ship ARM64 wheels or build reliably on ARM64. Significant changes to this table need an ADR.

## 8. Production target: Raspberry Pi

**Constraints:** limited CPU and RAM, local storage, a home network, possible power cuts, and 24/7 operation. Correctness, observability and maintainability come before optimization.

**Operating rules:**
- Store the database on an **SSD over USB, not the SD card**, to avoid SD-card wear and corruption.
- Use SQLite in WAL mode, with a single writer process or serialized writes.
- **Back up automatically:** a scheduled, consistent SQLite backup (online backup API) kept with rotation, plus a restore procedure tested in a runbook. History is the main asset, so losing it is the worst failure.
- Containers run with `restart: unless-stopped` and memory/CPU limits. Startup must recover cleanly after a power loss.
- **No public inbound exposure.** Any remote access goes through a VPN such as WireGuard or Tailscale. Services bind to localhost or the LAN only.
- Polling is polite: per-source intervals, jitter, backoff, and a global concurrency limit sized for the Pi.

## 9. Security baseline

Security is part of the MVP. The full model lives in `docs/threat-model/THREAT_MODEL.md`.

| Asset | Main threats | Baseline control |
|---|---|---|
| API keys, Telegram token | Leakage | `.env` outside git, `.env.example` only, secret scanning in CI |
| Database / history | Corruption, loss, data poisoning | WAL, backups, validation, anomaly flags |
| Raspberry Pi / endpoints | Unauthorized access, network exposure | No public ports, VPN, least privilege, non-root containers |
| External responses | Malicious input, resource exhaustion | Schema validation, size and time limits, no `eval`, no unsafe HTML parsing paths |
| Dependencies | Supply-chain compromise | Pinned lockfile, audit in CI, minimal dependencies |
| Telegram bot | Abuse / spoofing | Allowlisted chat ID, outbound-only by default |
| Agent tooling (skills, plugins, MCP, hooks, CI agents) | Prompt injection from fetched content, malicious scripts, secret exfiltration | Lane A to add, pinned or vendored, fully reviewed (§14.3); hooks block `.env` access; CI agents get least-privilege tokens |

## 10. Source policy

- Every source is registered in `docs/sources/` (or the adapter's README) with: type, access method (official API / public feed / HTML), terms-of-service notes, robots.txt status, rate limit, polling interval and owner module.
- Official APIs and feeds are preferred over scraping. Scraping is used only where it is permitted, at low frequency and with an honest User-Agent.
- No CAPTCHA solving, no login automation, no bypassing anti-bot or access controls. A source that blocks access is marked `DISABLED`, not worked around.

## 11. Repository structure

The layout may evolve through ADRs.

```
card-market-tracker/
├── AGENTS.md               # shared agent map: roles, read order, rules, commands
├── CLAUDE.md               # one line: @AGENTS.md (so Claude Code loads it)
├── REVIEW.md               # review-only rules (reviewer subagent + PR review)
├── README.md
├── Makefile                # make gates / test / lint / build
├── pyproject.toml
├── docker-compose.yml
├── .env.example
├── .claude/
│   ├── settings.json       # hooks + permissions (§13.6)
│   ├── agents/             # arq, qa, sec, reviewer, sre, fe (§13.1)
│   └── skills/             # cmt-* project skills + vendor/ (§14)
├── src/card_market_tracker/
│   ├── catalog/  discovery/  market/  retail/  normalization/
│   ├── observations/  watchlist/  opportunities/  alerts/
│   ├── analytics/  portfolio/  infrastructure/  cli/
├── tests/  (unit/ integration/ contract/ regression/ fixtures/)
├── docs/
│   ├── context.md  (this file)    STATUS.md  (live state, App. D)
│   ├── ARCHITECTURE.md  ROADMAP.md  CODING_STANDARDS.md  TESTING_STRATEGY.md
│   ├── TECHNICAL_DEBT.md  THIRD_PARTY_SKILLS.md
│   ├── adr/  data-contracts/  sources/  threat-model/  runbooks/
│   └── phases/PNN-name/  (contract · increments · report · decision · retro)
└── scripts/                # gates.py (single source for local + CI gates)
```

`AGENTS.md` is the single agent map, shared by the Orchestrator's Claude project and the local folder. It stays short (150 lines max): a map, not an instruction dump. `CLAUDE.md` only imports it.

## 12. Roadmap

| Phase | Name | Key deliverables | Depends on |
|---|---|---|---|
| **P0** | Foundation | Repo, uv/pyproject, Ruff/mypy/pytest, Docker multi-arch, CI with ARM64, config and secrets, structured logging, `AGENTS.md`, docs skeleton, ADR / data-contract / tech-debt processes, threat-model baseline, observability baseline, backup runbook draft | — |
| **P1** | Catalog & canonical identity | Sets, cards, sealed products, canonical IDs, external-ID mapping, matching strategy, **candidate review queue schema**, catalog contracts, first catalog source | P0 |
| **P2** | Ingestion framework + first market source | Adapter interface, validation, normalization, contract tests, fixtures, source health, scheduling ADR | P1 |
| **P3** | Observations & history | Observation store, snapshot strategy ADR, data-quality checks (`ANOMALOUS_INPUT`), historical queries, backups running on the Pi | P2 |
| **P4** | Retail monitoring v1 | 2–3 Spanish/EU stores, isolated adapters, listing states, first/last seen, change events (restock, price change), effective cost with shipping | P3 |
| **P5** | Discovery engine | New sets, new products/listings, unknown → candidate workflow, lifecycle (announced, coming soon, preorder, launch) | P1, P4 |
| **P6** | Alert engine | Telegram, formatting, deduplication, cooldowns, system-health alerts, retry queue | P4 (P5 for discovery alerts) |
| **P7** | Watchlist | Monitored products, target/max prices, minimum discount, restock/price-drop rules, priority | P6 |
| **P8** | Opportunity engine | Rule-based opportunities, effective cost vs. reference, initial confidence, anomaly protection | P3, P7 |
| **P9** | Market analytics | 7/30/90-day averages, changes, highs/lows, volatility, momentum | P3 (enough history) |
| **P10** | Dashboard | Market overview, discovery, opportunities, watchlist, source health, charts. Delivery form decided by ADR (Q6). A thin read-only version can be pulled forward after P6 | P8 (P6 for a thin version) |
| **P11** | Portfolio | Only if external tools (Collectr) fall short | — |
| **P12** | Advanced analytics | Anomaly detection, liquidity, market indexes, advanced scoring | P9 |
| **P13** | Multi-TCG | Add a second game without redesigning the core | Stable core |

**Release milestones**
- **First useful release = end of P6.** Catalog, history, 2–3 stores, discovery and deduplicated Telegram alerts running 24/7 on the Pi.
- **MVP complete = end of P8.** Adds the watchlist and rule-based opportunities with anomaly protection.

**Changes from the original roadmap (approved by the Owner, 2026-11-28):** retail monitoring and alerts move earlier, so the system is useful on the Pi sooner. The old "Launch & Preorder Detection" phase is merged into Discovery, since both share the lifecycle model. Discovery now comes after retail, because most new SKUs and preorders are detected in store listings.

## 13. Operating model (v2)

Design goals: **state lives in the repo, not in chats**; **small units of work** reviewed quickly; **ceremony proportional to risk**; **rules enforced by tooling, not by prose**.

### 13.1 Roles

| Role | Who | Owns | Never does |
|---|---|---|---|
| **Owner** | You | Vision; approval of scope and roadmap changes; Lane A approvals; the merge OK on every PR; commits this file and `decision.md` | — |
| **Orchestrator** | Claude, in the project's main chat, with read access to GitHub | This file, `ROADMAP.md`, `STATUS.md`, phase contracts, acceptance decisions; **checks the evidence itself** (diff, CI run) | Writes production code in a phase it reviews |
| **Executor** | A Claude Code session that works through a phase's increments one at a time, one PR each, continuing while the next increment is ready | Implementation, tests, gates, PRs, increment status rows; merges its PR after the Owner's OK on it | Edits this file, accepted ADRs or decisions; merges without that OK; expands scope; declares `PHASE CLOSED` |
| **Specialists** | Claude Code subagents in `.claude/agents/` | Narrow tasks delegated by the Executor | Review their own work |

**Specialist roster for the MVP (6 instead of 13).** Fewer roles means less overhead. Recurring know-how such as integrations and discovery becomes *skills*, not roles.

| Subagent | Covers (old roles) | Tools | Default model |
|---|---|---|---|
| `arq` | ARQ, DB-OWNER | read-only + docs | Opus |
| `qa` | QA (writes AC-critical tests independently of the author) | full | Sonnet |
| `sec` | SEC | read-only + scanners | Opus |
| `reviewer` | REVIEWER: fresh context, sees only the diff, the contract and `REVIEW.md` | read-only | Opus |
| `sre` | SRE (Docker, CI, Pi ops) | full | Sonnet |
| `fe` | FE, only from P10 | full | Sonnet |

PO work is done by the Orchestrator. BE/DATA/INTEGRATIONS/DISCOVERY work is done by the Executor using the project skills. DOCS work is part of every increment's Definition of Done.

### 13.2 Units of work

| Unit | Size | Defined by | Reviewed by | Closed by |
|---|---|---|---|---|
| **Phase** | A milestone of 3–8 increments | Phase Contract (App. A) | Orchestrator, over the whole phase | Orchestrator: `PHASE CLOSED` + tag `phase-NN` |
| **Increment** | 1 PR, ideally < ~400 changed lines excluding fixtures | Increment brief (App. E) | Gates + `reviewer` (+ Orchestrator for Lane A) | Merge |
| **Spike** | Timeboxed research, no production code | Question + timebox + expected output | Orchestrator | Finding doc or ADR |
| **Fix / chore** | Small | PR description | Gates + `reviewer` | Merge |

### 13.3 Risk lanes

| Lane | Applies to | Required before merge |
|---|---|---|
| **A — Decision** | ADRs; DB schema and migrations; canonical identity and matching; breaking data-contract changes; secrets, network exposure or auth; CI/workflow changes; new dependencies; new third-party skills, plugins or MCP servers | Gates + `reviewer` + `sec` when relevant + **Orchestrator review + Owner approval** |
| **B — Standard** | Features inside an approved contract | Gates + `reviewer` |
| **C — Fast** | Bug fixes, refactors with no behaviour change, docs, test-only changes, fixture updates | Gates + automated review |

The lane is declared in the brief and as a PR label (`lane:A/B/C`). When in doubt, use the higher lane.

### 13.4 Flow

```
Orchestrator: Phase Contract + increment plan ──► Owner OK ──► STATUS.md updated
  for each increment:
    Executor: branch → implement (test-first) → hooks keep format/lint clean
              → scripts/gates → reviewer subagent → PR with lane label
    CI:       same gates script (+ optional Claude review on the PR)
    Lane A:   Orchestrator review (§13.7) + Owner approval    Lane B/C: reviewer
    Merge:    by the Executor, when green + reviewed + Owner OK on that PR
    STATUS.md row updated · Executor posts an Increment Report (App. F), then starts the next ready increment or STOPS
  Executor:     Phase Completion Report, generated from evidence (App. B)
  Orchestrator: checks it on GitHub → ACCEPTED | REWORK_REQUIRED (RW-xx) | BLOCKED
  ACCEPTED →    decision.md committed by the Owner · tag phase-NN · retro · next contract
```

**Retro (5 bullets maximum) at every phase close:** what should change in skills, hooks, `AGENTS.md` or this file. The process improves itself phase by phase.

### 13.5 State lives in the repo

- **`docs/STATUS.md`** is the single page any new chat or session reads first (App. D): current phase, increments table, open RW items, blockers, next action. A SessionStart hook injects it automatically.
- **`docs/phases/PNN-name/`** holds `contract.md`, `increments.md`, `report.md`, `decision.md` and `retro.md`.
- Chats are disposable. Nothing important exists only in a conversation, and there is no copying prompts between tools: handoffs go through the repo and PRs.
- **Starting point:** the project starts with only `AGENTS.md` and `docs/context.md`. Everything else, starting with the P00 contract, `STATUS.md` and `CLAUDE.md`, is created inside P0 by the normal flow (see the "Starting point" section of `AGENTS.md`). A SessionStart hook only appears once INC-00-07 adds it.

### 13.6 Evidence over claims

- **One gates script** (`scripts/gates.py`, wrapped as `make gates`) runs every gate and writes `gates.json` plus a markdown table. CI runs the same script, so local and CI results are directly comparable.
- **Branch protection on `main`:** PRs required, required CI checks, no direct pushes.
- **Reports are generated, not written from memory.** The report skill fills the gates, tests and CI sections from `gates.json`, `gh pr view` and `gh run view`. The agent writes only the narrative sections.
- **Claude Code hooks** (`.claude/settings.json`):

| When | Hook |
|---|---|
| After a file edit | `ruff format` + `ruff check --fix` on the edited file |
| Before a file edit | Block the Executor from writing to `docs/context.md`, accepted ADRs, `docs/phases/*/decision.md`, `.env*` |
| Before a read or command | Block reading `.env` and secrets |
| When the session stops | Fast checks (lint + unit tests). A red result means the work can't be reported as done |
| Session start | Inject `docs/STATUS.md` |

Rules that matter live in hooks or CI. `AGENTS.md` explains them but does not enforce them.

### 13.7 Independent review (cheapest layer first)

1. **`reviewer` subagent:** fresh context, read-only tools. It reviews the diff against the contract, `REVIEW.md` and `CODING_STANDARDS.md`, never the author's reasoning.
2. **Review on GitHub (optional, watch the cost):** Claude's GitHub Code Review or the `anthropics/claude-code-action` workflow, reading `CLAUDE.md` (→ `AGENTS.md`) + `REVIEW.md`. Enable it for Lane A first.
3. **Orchestrator review:** checks the evidence (diff, CI run, AC evidence) for Lane A and at phase close. A fresh-context, read-only subagent that neither wrote nor directed the work does it with `cmt-phase-review`; the session that started it posts the verdict unchanged. A separate Orchestrator session may do it instead. Every verdict is posted from the Owner's account, so `lane-policy` proves that a review of the current head was recorded, not who did it. The Owner accepted this limit on 2026-12-15.

For AC-critical logic (normalization, matching, anomaly detection, alert dedup), tests are written or reviewed by `qa`, not by the author.

### 13.8 Model profile

The profile below is the **default**. A Phase Contract must include the MODEL PROFILE field, but it can say `Default (§13.8)` and list only deviations and escalation triggers. Availability is checked when each phase opens, and **unavailable models are never named**.

| Work | Default (Nov 2026, re-check per phase) |
|---|---|
| Orchestration, architecture, ADRs, acceptance reviews, `reviewer`, `sec`, hard debugging, big refactors | Claude Opus 5.5, high effort |
| Routine implementation, adapters, tests, `qa`, `sre` | Claude Sonnet 5.5, medium effort |
| Mechanical work (fixture sanitizing, docs sync, formatting) | Claude Haiku 5.5 |
| Escalation for the hardest cross-phase decisions | Claude Fable 5.2, if available on the plan |

Escalate when: a gate fails twice for the same reason; a design question touches identity, matching or storage; or a review finds a defect class instead of a single bug.

### 13.9 Definition of Ready and Done

- **Ready:** the Phase Contract fills every field in App. A, and every increment has a brief and a lane.
- **Increment done:** gates PASS; `reviewer` approved; docs, contracts and debt updated if touched; STATUS row updated.
- **Phase done:** every increment is merged, every AC has evidence, the report is generated, and the Orchestrator has decided ACCEPTED.

Each gate reports **PASS**, **FAIL**, or **N/A** with a reason. "Not verified" counts as FAIL.

| Gate | Pass condition (default) |
|---|---|
| Functional acceptance | Every AC is met, with evidence |
| Formatting / lint | `ruff format --check` clean; `ruff check` 0 errors |
| Types | `mypy --strict src/` 0 errors |
| Tests | Unit, integration, contract and regression suites pass |
| Coverage | ≥ 80 % overall, ≥ 90 % for `normalization/` and domain logic, never lower than `main` |
| Security | Dependency audit has no unresolved high/critical findings; secret scan clean; threat model updated if the attack surface changed |
| Architecture / DB | `reviewer` (+ `arq` for Lane A) sign-off; migrations are reversible |
| Docs | ADRs, contracts, tech-debt register and `AGENTS.md` updated as needed |
| Docker | Builds for `linux/amd64` + `linux/arm64`; ARM64 smoke test passes |
| CI | Green on the PR head commit, checked on GitHub |

### 13.10 Engineering artifacts

- **ADRs** (`docs/adr/NNNN-title.md`) are for significant decisions only. Fields: title, status, date, context, decision, alternatives, consequences, revisit conditions. Expected early ADRs: SQLite for the MVP, packaging/uv, scheduler, adapter architecture, canonical identity and matching, snapshot strategy, dashboard delivery (Q6).
- **Data contracts** (`docs/data-contracts/`) cover the external → ingestion → domain boundaries and are versioned when compatibility matters.
- **Contract tests** are required for every external integration. They catch missing fields, type changes, unexpected nulls, pagination, currency, selector and stock-semantics changes.
- **Fixtures** (`tests/fixtures/`) are small, deterministic, sanitized and versioned. They cover the normal case, missing fields, malformed responses, each stock state, pagination and errors. Every bug caused by external input leaves a regression fixture.
- **Technical debt** (`docs/TECHNICAL_DEBT.md`): ID, title, phase, reason, impact, module, exit condition, revisit horizon. A bare TODO is not enough.

### 13.11 Git and CI

- `main` is protected. Work happens on short-lived `feature/`, `fix/`, `refactor/`, `chore/`, `docs/` and `spike/` branches, always merged through a PR.
- Conventional Commits, for example `feat(discovery): detect unknown retail products`. Commits are small and reversible. PRs carry a `lane:` label and link their increment ID.

## 14. Skills and agent tooling

### 14.1 Project skills

Project skills live in `.claude/skills/` and are versioned in the repo. Each is built with Anthropic's `skill-creator`, checked against 2–3 test prompts before adoption, and revisited in each phase retro. The Orchestrator skills are also saved as the Owner's Claude skills, so the main chat can use them.

| Skill | Used by | Does | Needed from |
|---|---|---|---|
| `cmt-phase-contract` | Orchestrator | Drafts a Phase Contract and increment plan from this file + ROADMAP + STATUS | P0 |
| `cmt-increment-brief` | Orchestrator / Executor | Writes one increment brief (ACs covered, files, tests, lane) | P0 |
| `cmt-gates` | Executor / CI | Runs `scripts/gates` and reports PASS/FAIL/N/A in the fixed format | P0 |
| `cmt-phase-report` | Executor | Builds the Phase Completion Report from `gates.json`, `gh` and git history | P0 |
| `cmt-phase-review` | Orchestrator | Checks the PR, the CI run on GitHub and AC evidence; issues the decision; updates STATUS | P0 |
| `cmt-status` | Orchestrator | Resumes and reconciles `docs/STATUS.md` with git and GitHub; states the next action | P0 |
| `cmt-adr` | Any | Creates a numbered ADR from the template; handles supersede | P0 |
| `cmt-data-contract` | Executor | Creates or versions a contract + Pydantic model + contract-test stub | P1 |
| `cmt-source-assessment` | Spike | Evaluates a candidate source (ToS, robots.txt, API, rate limits, coverage) → `docs/sources/<id>.md` with verdict ALLOWED / RESTRICTED / REJECTED | P1–P2 |
| `cmt-new-source-adapter` | Executor | Scaffolds an adapter + contract + fixtures + contract tests + health + source-registry entry. **Highest leverage**: it repeats for every store | P2 |
| `cmt-regression-fixture` | Executor / `qa` | Turns a real bad payload into a minimal sanitized fixture + a failing test | P2 |
| `cmt-pi-ops` | `sre` | Deploy to the Pi, health check, backup and restore drill, following the runbooks | P3 |

### 14.2 Third-party tooling (evaluate in P0, adopt via Lane A)

| Tool | Licence | Use in CMT | Recommendation |
|---|---|---|---|
| **Superpowers** (`obra/superpowers`) | MIT | `test-driven-development`, `systematic-debugging`, `verification-before-completion`, `receiving-code-review`, `using-git-worktrees` | **Adopt selectively.** Don't use its brainstorm → plan → execute flow as the main process: it would compete with our contract → increment flow. |
| **Trail of Bits skills** (`trailofbits/skills`) | CC-BY-SA-4.0 | Static analysis (Semgrep/CodeQL), security review for `sec`; audit of AI-agent GitHub workflows if we adopt the Claude Action | Adopt the security plugins for Lane A and phase-close security gates. Evaluate the others case by case. |
| **Claude Code built-ins** | — | `/code-review` locally before opening a PR; `/security-review` for Lane A | Adopt |
| **GitHub Code Review / `anthropics/claude-code-action`** | — | Automatic PR review that reads `CLAUDE.md` (→ `AGENTS.md`) + `REVIEW.md` | Optional; enable for Lane A first and watch the cost |
| **`skill-creator`** (Anthropic) | — | Build and test the project skills | Adopt |

### 14.3 Rules for third-party skills, plugins and MCP servers

- They are instructions and scripts that run with the agent's tool access. That makes them a supply-chain and prompt-injection risk, so they are **added only through Lane A**.
- Pin them to a commit, or vendor them into `.claude/skills/vendor/<name>/` with `LICENSE` and `SOURCE` (repo, commit, date). Register each one in `docs/THIRD_PARTY_SKILLS.md`.
- Read the full `SKILL.md` and every script before adopting. Reject anything that fetches and loads remote instructions at runtime.
- Keep the set small. Overlapping process skills give the agent conflicting instructions. **Our process is the process; third-party skills are techniques used inside it.**

## 15. Open questions and risks

| # | Topic | Why it matters | Resolve by |
|---|---|---|---|
| Q1 | **EU market-price source**: which provider gives legitimate EUR reference prices for singles and sealed, with terms that allow this use | Everything downstream depends on it | P2 spike (`cmt-source-assessment`) |
| Q2 | **Sealed catalog coverage**: public catalog APIs cover singles far better than sealed, especially Spanish-language and regional products | A manually curated sealed catalog may be needed | P1 |
| Q3 | **Initial store list**: 2–3 Spanish/EU retailers whose terms allow monitoring | Defines the scope of P4 | Spike before P4 |
| Q4 | Language priority: ES only, or ES + EN (+ JP)? | Identity and matching | P1 |
| Q5 | Polling cadence per source vs. Pi capacity and politeness | Load, bans, storage | P2 / P4 |
| Q6 | **Dashboard delivery**: web app served from the Pi, desktop app, or another option | Defines P10; everything must eventually surface there | ADR before P10 (can be pulled forward) |
| R1 | Retailer HTML changes break adapters | Silent data corruption | Contract tests, zero-item = failure, health alerts |
| R2 | SD-card wear or power loss corrupts the database | Loss of the core asset | SSD, WAL, backups, tested restore |
| R3 | Process overhead outgrows a one-person project | Slow delivery | Lanes, small increments, generated reports, phase retros |

**Q6 — current leaning, not decided:** a web app served by the Pi and reached over the VPN. It works on desktop and phone with nothing to install, and it reuses the FastAPI query layer. A desktop app would still need that same API on the Pi, plus packaging for each OS. Whatever is chosen, the architecture keeps the dashboard a pure client of the query/API layer (§6.2), so the decision can wait without blocking anything.

## 16. Final rule

No phase is complete because an agent says so. Completion requires **implementation + independent review + automated evidence + documented decisions + reproducible tests + passing gates + Orchestrator acceptance**, with the Owner approving every Lane A change.

---

## Appendix A — Phase Contract template

```
PHASE CONTRACT
Phase ID / Name:
Objective:
In scope:
Out of scope:
Dependencies:
Architectural constraints:
Acceptance criteria:        AC-01, AC-02… (numbered, verifiable)
Increment plan:             INC-NN-01 … with lane (A/B/C) and the ACs each covers
Spikes (if any):            question · timebox · expected output
Required tests:             unit / integration / contract / regression
Observability expectations:
Security considerations:
Mandatory quality gates:    from §13.9; N/A needs a reason
Deliverables:               code, ADRs, contracts, docs, runbooks
Model profile:              "Default (§13.8)" + deviations + escalation triggers
```

## Appendix B — Phase Completion Report template

Sections marked ⚙ are generated from `gates.json`, `gh pr view`, `gh run view` and git history, not written by hand.

```
PHASE COMPLETION REPORT
Phase:            Proposed status:
PRs / increments: ⚙ (ID · lane · PR · merge commit)
MODEL PROFILE USED · SPECIALISTS USED
OBJECTIVES
IMPLEMENTED
ARCHITECTURE CHANGES · ADRs · DATA CONTRACTS · DATABASE CHANGES (reversibility)
THREAT MODEL CHANGES · TECHNICAL DEBT (new / closed IDs) · OBSERVABILITY
TESTS            ⚙ unit · integration · contract · regression (counts + result)
QUALITY GATES    ⚙ one line each: PASS | FAIL | N/A (+ reason) + CI run link
ACCEPTANCE CRITERIA  AC-xx: MET | NOT MET — evidence link
KNOWN LIMITATIONS · OPEN ISSUES · RECOMMENDATION

READY_FOR_ORCHESTRATOR_REVIEW
```

## Appendix C — Orchestrator decision (`decision.md`)

```
DECISION: ACCEPTED | REWORK_REQUIRED | BLOCKED
Evidence checked: PR diffs, CI run <link>, gates.json, AC evidence
Rework items: RW-01 …, RW-02 … (each verifiable, each mapped to an increment)
Blocker: reason + unblock condition
Retro: ≤ 5 bullets (process / skills / hooks changes)
→ PHASE CLOSED   (only when ACCEPTED; tag phase-NN)
```

## Appendix D — `docs/STATUS.md` template

```
# STATUS — updated <date> by <Orchestrator|Executor>
Current phase: PNN — <name> (contract: docs/phases/PNN-…/contract.md)
Next action: <one line, who does it>

| Increment | Lane | Status (planned/in progress/in review/merged) | PR | Notes |
|---|---|---|---|---|

Open rework: RW-xx …
Blockers / waiting on Owner: …
Recent decisions: <date> — <decision> — <link>
```

## Appendix E — Increment brief template

```
INC-NN-XX — <title>          Lane: A | B | C
Covers: AC-..                Depends on: INC-..
Change: <2–4 lines: what and where>
Tests:  <which and at which level>
Out of scope: <explicit>
Done when: gates PASS · reviewer OK · STATUS updated (+ Owner approval if Lane A)
```

## Appendix F — Increment Report (PR body + reply to the Owner)

```
INCREMENT REPORT — INC-NN-XX <title>
Lane: A | B | C          Branch:            PR:            Head SHA:
Model used: <model · effort>
Changed: <what and where, 3–6 lines>
ACs covered: AC-xx — evidence (test name / file / CI step)
Checks: <command → result>; gates.json summary once gates exist
Independent review: <who/how> — findings and how each was resolved
Deviations from brief: <none | what and why>
Open questions for Orchestrator/Owner:
STATUS.md: row updated (yes/no)

READY_FOR_ORCHESTRATOR_REVIEW   (Lane A)  |  READY_TO_MERGE (Lane B/C, gates + review OK)
```
