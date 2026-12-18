---
name: cmt-increment-brief
description: Write one Card Market Tracker increment brief (ACs covered, files, tests, lane, out of scope) plus its executor prompt. Use it whenever someone asks to brief, plan, split or scope an increment, rework item or spike, to turn a request into an INC-NN-XX, or to prepare the prompt for the next Executor session.
---

# CMT increment brief

A brief is the fixed scope of one Executor session: whatever it leaves vague gets decided by someone without the authority to decide it.

## Read first

- `docs/STATUS.md`, the phase `contract.md` and `increments.md`.
- `docs/context.md` §13.3 (lanes), Appendix E (template), and the sections that cover the subject.
- The code and tests the change touches, enough to name real paths.

## Write

Use Appendix E:

```
INC-NN-XX — <title>          Lane: A | B | C
Covers: AC-..                Depends on: INC-..
Change: <2–4 lines: what and where>
Tests:  <which and at which level>
Out of scope: <explicit>
Done when: gates PASS · reviewer OK · STATUS updated (+ Owner approval if Lane A)
```

- **ID:** the next free number in the phase.
- **Lane:** ADRs, schema and migrations, identity and matching, breaking data contracts, security, CI, new dependencies and agent tooling are A. When in doubt use the higher lane.
- **ACs:** only ACs the contract already has. Work that needs a new AC is a contract change: say so and stop.
- **Tests:** name them, with the behaviour each proves. Tests are written first. If the increment includes a live run, the brief says that any bug found in it leaves a fixture and a case in `tests/regression/` in the same PR (missed in P01 and in P02).
- **Workflow triggers:** only if the increment adds or changes one, add a line under `Tests:` saying that the Owner confirms in the repo's Settings → Actions that the event is allowed before the merge, and which later run will prove it. `pull_request_target` merged in PR #51 and then ended in `startup_failure` on PR #52.
- **Size:** under about 400 changed lines excluding fixtures. If larger, split into several briefs and show the dependencies.
- **Dependencies:** name any new package explicitly; one not named in the brief cannot be added.

Then add the executor prompt:

```
Increment: INC-NN-XX — <title> · Lane <A|B|C>
Read: AGENTS.md, docs/STATUS.md, docs/phases/PNN-<name>/increments.md (#INC-NN-XX), contract.md
Model: <from the contract's model profile>
Notes: <only what the brief does not already say>
Finish with the Increment Report (context Appendix F), then follow Executor workflow step 7. Merge only after the Owner's OK for that PR, given in chat.
```

## Where it goes

Give the brief in the reply, marked `DRAFT — needs Owner approval`. Add it to `increments.md` only when the Owner has approved it and asks for that. An Executor in the middle of an increment may draft a follow-up brief as a proposal but must not start it.

Work that belongs to a later phase (context §12), or that depends on an open question (§15), gets no brief: say which phase or question, and propose a spike if one would unblock it.

If the request does not settle scope, lane or which AC it serves, ask (three questions at most) instead of guessing.
