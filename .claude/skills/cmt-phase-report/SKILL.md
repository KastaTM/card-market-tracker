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
   gh pr list --state merged --limit 50 --json number,title,labels,headRefOid,mergeCommit,mergedAt,url
   gh pr view <N> --json body,statusCheckRollup
   ```
   A body supplies the model used, specialists, review findings, deviations and open questions. Every increment and spike in the contract appears, with `not merged` where there is no PR.
4. Gates: the CI run on the `origin/main` SHA, read as the `cmt-gates` skill describes (download the `gates` artifact into a new temp directory). Test totals and coverage come from that `gates.json`.
5. Test counts by level: `uv run pytest <dir> --collect-only -q` for each directory under `tests/`. Say the counts were collected from the local checkout, and its SHA. A level with no tests is `0` with the reason, not omitted.
6. Changes: `git log --oneline <phase start>..origin/main`, `docs/adr/`, `docs/data-contracts/`, `docs/threat-model/`, `docs/TECHNICAL_DEBT.md`.

## Acceptance criteria

One line per AC in the contract, none skipped: `AC-xx: MET | NOT MET — evidence`. Evidence is something the reader can open: a test name that exists (check with `Grep`), a file, a CI run URL, or command output. Run the check the contract names for the AC when it can be run here. Owner-only actions (repo settings and the like) are confirmed with read-only `gh api` calls or marked `NOT VERIFIED`.

## Write

Save to `docs/phases/PNN-name/report.md`, in English, with the Appendix B section order, ending in `READY_FOR_ORCHESTRATOR_REVIEW`.

- `Proposed status` is a proposal such as `READY_FOR_ACCEPTANCE` or `INCOMPLETE (AC-xx)`. Never write `PHASE CLOSED`: only the Orchestrator declares it.
- Do not edit `decision.md` or the phase-level fields of `STATUS.md`.
- Ship it on its own `docs/` branch and PR. Do not merge without the Owner's OK.
