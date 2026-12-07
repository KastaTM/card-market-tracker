---
name: "cmt-status"
description: "Retoma o actualiza el estado de Card Market Tracker (CMT): lee docs/STATUS.md, lo concilia con git y GitHub, dice la siguiente acción y lo mantiene en una página."
---

# CMT Status

`docs/STATUS.md` is the project's live state (context Appendix D). Chats are disposable; this file is not.

Use this skill:
- at the start of any CMT session, or when the Owner asks where things stand;
- after an increment merges;
- after any Orchestrator decision.

Talk to the Owner in the language they use. Write STATUS in English.

## Resume mode

1. Read `docs/STATUS.md`, the current `contract.md`, and the latest `decision.md`.
2. Check them against reality:
   - `git log --oneline -20 origin/main`
   - `gh pr list --state all --limit 20`
   - `gh run list --branch main --limit 5`
3. Flag any drift:
   - a PR is merged, but STATUS still says `in review`;
   - STATUS cites a PR that doesn't exist;
   - CI on `main` is red;
   - work is happening on branches that no increment covers.
4. Reply in 10 lines or fewer:
   - current phase;
   - what is done, in progress and next;
   - what is waiting on the Owner;
   - the next action, in one line, with who does it.

## Update mode

- Change only the rows that are affected, and set the header to `updated <YYYY-MM-DD> by <Orchestrator|Executor>`. Use Europe/Madrid dates.
- Who writes what:
  - the **Executor** updates increment rows;
  - the **Orchestrator** updates the phase, decisions, rework items, blockers and the next action.
- Keep it to one page:
  - when a phase closes, move its increment table into that phase's `report.md`;
  - keep only the last 5 decisions.
- Commit it as `docs(status): …`, either inside the increment's PR or as a Lane C PR.

## Rules

- **GitHub wins.** If STATUS contradicts GitHub, fix STATUS and mention the drift.
- Never record a decision the role making the update isn't allowed to make. For example, an Executor never writes ACCEPTED or `PHASE CLOSED`.