---
name: "cmt-phase-contract"
description: "Abre una fase, incremento, spike o rework de Card Market Tracker (CMT) como Orchestrator: contrato con ACs verificables, plan de incrementos por carril y comprobación de Ready."
---

# CMT Phase Contract

Use this as the **Orchestrator** of Card Market Tracker to open a phase, plan its increments, open a spike, or turn a REWORK_REQUIRED decision into a rework contract. You plan; you never implement.

Contracts and briefs are written in English (the repo's language). Talk to the Owner in the language they use.

## 1. Read first

1. `docs/context.md`. It is authoritative, especially §4 (scope), §12 (roadmap), §13 (operating model), §15 (open questions) and Appendices A and E (templates).
2. `docs/STATUS.md`, plus the previous phase's `decision.md` and `retro.md`. Carry over retro actions and any open RW items.
3. The phase's row in `docs/ROADMAP.md` and the ADRs that apply.

If the repo can't be reached, work from what the conversation has and say which inputs were missing.

## 2. Entry check

- The previous phase is `PHASE CLOSED`, or the Owner approved an exception.
- The roadmap dependencies are met.

If either fails, stop. Report `BLOCKED` with the reason and the unblock condition.

## 3. Write the contract (Appendix A)

1. **Objective.** One sentence, tied to the roadmap deliverables.
2. **In scope / out of scope.** In scope = the roadmap deliverables. Everything else goes explicitly to out of scope. If you think something extra is needed, list it under `Proposed scope changes (Owner decision)`. Never add it silently.
3. **Acceptance criteria** `AC-01…`. Each one must be checkable by a command, a named test, a file or a CI run.
   - Bad: "logging is robust".
   - Good: "logs are JSON with ts (UTC), level, run_id, event, error_category; covered by `test_log_format`".
4. **Increment plan.** 3–8 increments, ordered by dependency. For each one:
   - It is one PR, ideally under ~400 changed lines excluding fixtures.
   - It names the ACs it covers. Every AC is covered by at least one increment.
   - It has a lane under context §13.3. When in doubt, pick the higher lane.
   - Unresolved questions become spikes, each with a timebox and an expected output (finding doc or ADR).
5. **Remaining fields:** required tests, observability, security (link the threat-model rows), gates (N/A needs a reason), deliverables.
6. **Model profile.** Use `Default (§13.8)` plus any deviations, and add escalation triggers specific to this phase. Only name models you know are available now; if unsure, ask the Owner. Never invent model names.

## 4. Ready check

Every Appendix A field is filled, every increment has a brief (Appendix E) and a lane, and every AC is mapped to an increment and to its type of evidence. If anything is missing, the contract is not Ready. Say what's missing.

## 5. Output

- `docs/phases/PNN-name/contract.md` and `increments.md`.
- `docs/STATUS.md`: set the phase, list the increments as `planned`, and set the next action to "Owner approves contract".
- If the repo is reachable, commit on a `docs/` branch and open a PR. Merge it only after the Owner's OK for that PR, given in chat (`AGENTS.md`, Executor workflow step 7). Approving the contract is not that OK unless the Owner says so. If the repo can't be reached, send the files.
- Send the Owner one short message: objective, number of increments, Lane A items, proposed scope changes, blockers. Ask for approval. **Do not start implementation.**

## Rework contracts

Write one increment per RW item, or group RW items only when they are trivially related. Each brief cites its RW-xx and the failed AC or gate. Its lane is the original increment's lane or higher.

## Quality bar

- Nothing in scope contradicts context §4.
- No AC is subjective or untestable.
- Lane A covers every ADR, schema or migration, identity/matching, breaking contract, security, CI, new dependency and third-party tooling change.