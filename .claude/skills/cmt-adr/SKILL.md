---
name: cmt-adr
description: Create a numbered Card Market Tracker architecture decision record from the template, or supersede an existing one. Use it whenever someone asks for an ADR, wants to record or change an architecture, storage, tooling, identity or dependency decision, or says an accepted decision no longer holds, even without the word "ADR".
---

# CMT ADR

## New ADR

1. List `docs/adr/`. The number is the highest existing one plus one, four digits. Check open PRs (`gh pr list --json number,title,files`) so two branches do not take the same number.
2. If an existing ADR already covers the question, this is a supersede (below), not a second ADR.
3. Copy `docs/adr/0000-template.md` to `docs/adr/NNNN-<kebab-title>.md` and keep every section.
4. Fill it from the repo and `docs/context.md`. Alternatives are options that were really weighed, each with its reason. Revisit conditions are measurable (a number, an event), not "if needs change". Facts you could not check are written as assumptions.
5. Status is `Proposed` and the date is today. Only the Owner turns it into `Accepted`, and ADRs are Lane A.

Keep it short: one decision per ADR. If the request holds two, write two.

## Supersede

An ADR with status `Accepted` is never edited: it is the record of what was decided then, and a hook blocks the write.

1. If the request does not say what changed since the old decision, ask before writing: a supersede without a reason records nothing.
2. Create a new ADR as above. In its Context, state `Supersedes NNNN` with a link, and what changed since.
3. Do not touch the old file. The old decision stays in force while the new ADR is `Proposed`. In your reply, give the Owner the exact status line, `Superseded by MMMM`, to apply to the old file **only once the new ADR is Accepted**.

An ADR still `Proposed` is not binding yet, so edit it directly instead of superseding it.
