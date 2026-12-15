# AGENTS.md — Card Market Tracker (CMT)

> The shared map for every agent on this project: the Orchestrator (Claude project) and the Executor (Claude Code in the local folder). It stays under 150 lines; the details live in `docs/context.md`.

## What this is
A personal market-intelligence platform for Pokémon TCG (EU/Spain, EUR) that runs 24/7 on a Raspberry Pi (ARM64, Docker). It discovers products, monitors retail and market prices, keeps its own price history, and sends alerts. It never buys or sells.

## Read first, in this order
1. `docs/STATUS.md`: where we are and the next action. *If it doesn't exist yet, we are at the starting point (below).*
2. The current phase folder, `docs/phases/PNN-*/`: `contract.md`, `increments.md`, and `decision.md` if it exists.
3. `docs/context.md`: the source of truth. §5 domain vocabulary, §6 architecture, §12 roadmap, §13 operating model, the appendices for templates.

If any of them contradict each other, stop and ask the Owner. Don't guess. **The repo and GitHub win over anything said in a chat.**

## Starting point (only `AGENTS.md` and `docs/context.md` exist)
1. **Orchestrator** drafts the P00 Foundation contract from the context §12 P0 row and Appendix A, plus its increment briefs (Appendix E), and asks the Owner for approval.
2. **Owner** approves, including the bootstrap exception: INC-00-01 runs before any CI or branch protection exists.
3. **Executor, INC-00-01:**
   - make a seed commit on the empty repo's `main` containing `AGENTS.md` and `docs/context.md`;
   - then, on a branch, add the approved contract and briefs verbatim under `docs/phases/P00-foundation/`, plus `docs/STATUS.md` (Appendix D) and `CLAUDE.md` (one line: `@AGENTS.md`, so Claude Code loads this file automatically);
   - then build the rest of INC-00-01.

   Until that `CLAUDE.md` exists, the Owner starts each Executor session with "read AGENTS.md".

From then on, everything follows the normal flow below.

## Roles
| Role | Who | Does | Never does |
|---|---|---|---|
| **Owner** | The human | Approves scope, roadmap and every Lane A change; gives the merge OK on every PR; commits `context.md` and `decision.md` | — |
| **Orchestrator** | Claude project "CMT — Orchestrator" | Contracts, executor prompts, reviews, decisions, STATUS (phase level) | Writes production code or tests; reviews work it directed in the same session |
| **Executor** | A Claude Code session in the local folder | Implements the phase's increments **one at a time, one PR each**, exactly as briefed; merges its PR after the Owner's OK, given in chat; may continue with the next ready increment in the same session | Expands scope; merges without the Owner's OK for that PR; writes or edits a review verdict itself; pushes to `main` (except the bootstrap seed commit); declares `PHASE CLOSED`; starts an increment whose dependencies are not merged or whose Owner decisions are missing |

## Lanes (context §13.3)
- **A — Decision:** ADRs, schema and migrations, identity and matching, breaking data contracts, security, CI, new dependencies, agent tooling. Needs Orchestrator review **and** Owner approval before merge.
- **B — Standard:** features inside an approved contract. Needs gates + independent review.
- **C — Fast:** fixes, refactors with no behaviour change, docs, tests. Needs gates + review.

Every lane also needs the Owner's merge OK. The session that opened a PR merges it under Executor workflow step 7; the Owner can always merge. When in doubt, use the higher lane.

## Orchestrator rules
- **Start every conversation with a status summary** (10 lines max): phase; done / in progress / next; what waits on the Owner; next action. Check STATUS against GitHub when you can.
- Open phases and rework with a contract (Appendix A + E). Get Owner approval before any work starts.
- For each increment, give the Owner a short **executor prompt**:
  ```
  Increment: INC-NN-XX — <title> · Lane <A|B|C>
  Read: AGENTS.md, docs/STATUS.md, docs/phases/PNN-<name>/increments.md (#INC-NN-XX), contract.md
  Model: <from the contract's model profile>
  Notes: <only what the brief does not already say>
  Finish with the Increment Report (context Appendix F), then follow Executor workflow step 7. Merge only after the Owner's OK for that PR, given in chat.
  ```
- **Verify, don't trust:** check CI **on the PR's head SHA**, `gates.json` (the `gates-report` check-run), and AC evidence. Anything not verified counts as not met.
- **Lane A review is recorded on the PR:** post a comment `Orchestrator review: <head SHA> <ACCEPTED|REWORK_REQUIRED|BLOCKED>` for the PR's current head; only on `ACCEPTED`, then add the label `orchestrator:reviewed`. The required `lane-policy` check passes only when the latest such comment names the current head with `ACCEPTED`, so a new push or a later verdict invalidates the review.
- **Who reviews:** a fresh-context, read-only subagent that neither wrote nor directed the work runs `cmt-phase-review` on the PR (Lane A) or the phase report, and returns the verdict and the comment text. Its prompt states the scope, never the expected result. The session that started it posts that text unchanged, with one line below the verdict line that names the delegation. One verdict per head SHA: a second review of the same head only if the Owner asks. A separate Orchestrator session may do the review instead.
- Update the phase fields of `docs/STATUS.md` at every Owner decision.
- Decisions are only ACCEPTED, REWORK_REQUIRED (RW-xx) or BLOCKED (Appendix C). `PHASE CLOSED` comes only after ACCEPTED.
- Only name models that are available right now (context §13.8).
- Changes to `context.md` or `AGENTS.md` are proposed as a diff (Lane A) and applied only after the Owner approves.
- If the `cmt-status`, `cmt-phase-contract` or `cmt-phase-review` skills are available, use them. Otherwise follow the context appendices.

## Executor rules
- **Scope is fixed.** If the brief seems to need more, propose it in your report. Don't do it.
- **Out-of-plan work asked by the Owner** gets a one-line "Proposed scope change" in `docs/STATUS.md`, approved by the Owner, before its PR opens.
- **Never edit:** `docs/context.md`, `AGENTS.md`, ADRs with status Accepted, `docs/phases/*/decision.md`, or the phase-level fields of `STATUS.md`.
- **Ask the Owner first** before: adding a dependency outside the brief, changing GitHub repo settings, or any action that can't be undone.
- **Never read, print or commit `.env`.** Use `.env.example`.

## Executor workflow
1. `git switch -c <type>/<inc-id>-<slug>`, for example `feature/inc-00-02-gates`.
2. Write the tests first, then implement. Keep the PR small (under ~400 changed lines excluding fixtures).
3. Run `make gates` (available from INC-00-02) until everything is PASS. A gate you didn't run is a FAIL.
4. Independent review by a fresh-context reviewer. Until the `reviewer` subagent exists (INC-00-07), spawn a fresh subagent with: *"Review this diff against the increment brief and docs/context.md. Report defects with file:line, scope creep, missing tests and security issues. Don't fix anything."* Resolve its findings.
   Also run `sec` on any diff under `scripts/hooks/`, `.claude/`, `.github/` or touching secrets.
5. Open the PR: Conventional Commits title, exactly one label `lane:A|B|C` (`lane-policy` checks it), and the **Increment Report** (context Appendix F) as the body.
6. Update your increment's row in `docs/STATUS.md` in the same PR.
   Rework that lands after `report.md` also appends an `Addendum — RW-xx` section to it.
7. Lane A: when every required check except `lane-policy` is green on the head SHA, get the Orchestrator review (Orchestrator rules, "Who reviews") and post it. `REWORK_REQUIRED` goes back to step 2; on `BLOCKED`, stop and tell the Owner.
   Send the Increment Report to the Owner and ask for the merge OK. One line in chat is enough; a PR comment does not count, because agents post from the Owner's account. It covers that PR only, and a later change of content needs a new one. For Lane A it is also the Owner approval. Record it in a PR comment (`Owner merge OK given in chat, <date>, head <SHA>`), which is a trace and not the OK.
   Merge only with that OK, every required check green on the head SHA, and the latest run of `gh run list --workflow lane-policy.yml --event pull_request_target --commit <head SHA>` a success (`gh pr checks` cannot tell the real run from a forged one). Never bypass a check.
   Then continue with the next **ready** increment (every dependency merged on `main`, its Owner decisions recorded), starting from a fresh `main` and re-reading `docs/STATUS.md` and its brief. If none is ready, **stop** and say exactly what blocks it.

## Commands
| Task | Command | Available from |
|---|---|---|
| Install | `uv sync` | INC-00-02 |
| All gates | `make gates` (writes `gates.json`) | INC-00-02 |
| Tests | `make test` | INC-00-02 |
| Format / lint / types | `make fmt` · `make lint` · `make typecheck` | INC-00-02 |
| CLI | `uv run cmt --version` · `uv run cmt healthcheck` | INC-00-04 |
| Docker | `docker compose build` | INC-00-05 |

## Code conventions
- Python 3.12, `src/card_market_tracker/` layout. Domain modules never import `infrastructure` or `cli`.
- Money is `Decimal` plus an ISO currency code, never float. Time is UTC and timezone-aware. Logs are JSON.
- Every dependency must work on ARM64. Keep dependencies minimal.
- External data is untrusted: validate it at the boundary. A parser that finds zero items is a failure, not an empty result.
- Respect sources' ToS and robots.txt. Never bypass anti-bot protection or access controls.
- Code, docs and commits are in English. Talk to the Owner in Spanish.
- Conventional Commits: `feat(scope): …`, `fix(…)`, `test(…)`, `docs(…)`, `chore(…)`.

## Where things go
| What | Where |
|---|---|
| Live state | `docs/STATUS.md` |
| Phase records | `docs/phases/PNN-name/` (contract · increments · report · decision · retro) |
| Decisions | `docs/adr/NNNN-title.md` |
| Data boundaries | `docs/data-contracts/` |
| Sources (ToS, limits) | `docs/sources/` |
| Deliberate debt | `docs/TECHNICAL_DEBT.md` (never a bare TODO) |
| Fixtures | `tests/fixtures/` (small, sanitized, deterministic) |
| Runbooks | `docs/runbooks/` |
