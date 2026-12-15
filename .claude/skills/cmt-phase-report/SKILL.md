---
name: cmt-phase-report
description: Build the Card Market Tracker Phase Completion Report (context Appendix B) from gates.json, gh and git history. Use it whenever the last increment of a phase is merged, someone asks for the phase report, report.md, a phase summary or whether the phase is ready for acceptance, even if they do not name the template.
---

# CMT phase report

The Orchestrator accepts or rejects a phase from this report, so every ⚙ field must come from a command run now. Memory, chat history and increment reports are claims, not evidence. What cannot be verified is written as `NOT VERIFIED`, and an AC that depends on it is `NOT MET`.

If only one section or one AC is asked for, collect what it needs and answer in the reply: no file, branch or PR.

## Collect

1. Template: `docs/context.md` Appendix B. Phase: `docs/STATUS.md`, then `docs/phases/PNN-*/contract.md` and `increments.md`.
2. `git fetch`, then report against `origin/main` and record its SHA.
3. Increments and PRs:
   ```
   gh pr list --state merged --limit 500 --json number,title,labels,headRefOid,mergeCommit,mergedAt,url
   gh pr view <N> --json body,statusCheckRollup
   ```
   A body supplies the model used, specialists, review findings, deviations and open questions. Every increment and spike in the contract appears, with `not merged` where there is no PR.
4. Gates: the CI run on the `origin/main` SHA, read as the `cmt-gates` skill describes (the `gates-report` check-run). Test totals and coverage come from that `gates.json`.
5. Test counts by level: `uv run pytest <dir> --collect-only -q` for each directory under `tests/`. Say the counts were collected from the local checkout, and its SHA. A level with no tests is `0` with the reason, not omitted.
6. Changes: `git log --oneline <phase start>..origin/main`, `docs/adr/`, `docs/data-contracts/`, `docs/threat-model/`, `docs/TECHNICAL_DEBT.md`.

## Check before drafting a whole report

The P02 report started as `INCOMPLETE` for two things that a look at GitHub would have caught first.

- **Owner actions and decisions:** list every `O-n`, `OD-nn` and condition in the contract. Confirm each with a read-only command or a link, or mark it open.
- **Reviews:** every Lane A PR, and every spike whose AC asks for one, has an `Orchestrator review:` comment that names its merged head SHA with `ACCEPTED`.

Tell the Owner about whatever is missing before you write the report: it is cheaper to fix first.

## Acceptance criteria

One line per AC in the contract, none skipped: `AC-xx: MET | NOT MET — evidence`. Evidence is something the reader can open: a test name that exists (check with `Grep`), a file, a CI run URL, or command output. Run the check the contract names for the AC when it can be run here. Owner-only actions (repo settings and the like) are confirmed with read-only `gh api` calls or marked `NOT VERIFIED`.

## Write

Save to `docs/phases/PNN-name/report.md`, in English, with the Appendix B section order, ending in `READY_FOR_ORCHESTRATOR_REVIEW`.

- `Proposed status` is a proposal such as `READY_FOR_ACCEPTANCE` or `INCOMPLETE (AC-xx)`. Never write `PHASE CLOSED`: only the Orchestrator declares it.
- **Counts in prose come from the report's own tables.** Once the tables are final, recount every number the text states (increments, deviations, documents added) from their rows.
- Do not edit `decision.md` or the phase-level fields of `STATUS.md`.
- Ship it on its own `docs/` branch and PR. Do not merge without the Owner's OK for that PR, given in chat.

## Addendum — RW-xx mode

When a rework item lands after `report.md` exists, do not rewrite the report: the Orchestrator's decision refers to it as it was.

1. Collect the evidence for that rework only: its PR, merge commit, CI on its head SHA and the gates on the new `origin/main` SHA, as above.
2. Append one section at the end of `report.md`: `## Addendum — RW-xx (YYYY-MM-DD)`, with the rework's PR and merge commit, its head SHA and CI, the gates line, every AC the rework touches (`MET | NOT MET — evidence`), and what it changes in the sections above. Earlier sections stay untouched.
3. If the addendum for that RW-xx already exists, say so and change nothing unless its evidence is now wrong.
4. End the addendum with `READY_FOR_ORCHESTRATOR_REVIEW` and ship it as above.
