# P02 — Ingestion framework + first market source · Retro

From the phase re-review of 2026-12-15 ([decision.md](decision.md)). Each item is a proposal; changes to `AGENTS.md`, `context.md`, hooks, CI or skills go through their own Lane A change with Owner approval.

1. **Settle who reviews and who merges.** From PR #46 on, delegated subagents did the Orchestrator reviews and the Executor merged with the Owner's OK per PR, while `AGENTS.md` says the Executor never merges. Every verdict is posted from the Owner's account, so `lane-policy` cannot prove independence. Either write the practice into `AGENTS.md` and context §13, or stop it.
2. **A bug found in a live run gets its `tests/regression/` case in the same PR.** Missed in P01 (RW-01) and again in P02 (RW-01). Add it to `cmt-increment-brief` and to the `reviewer` checklist.
3. **`cmt-phase-report` checks Owner actions and review comments before it drafts,** and derives its counts from its own tables. The P02 report started as INCOMPLETE for O-1 and the missing review on PR #43, and has two wrong counts.
4. **Revisit the model profile.** Eight of eleven increments ran on Opus instead of the profile's Sonnet, each by the Owner's choice.
5. **Test a workflow trigger change against the repo's Actions policy before merging it.** `pull_request_target` merged in PR #51 and then ended in `startup_failure` on PR #52, because GitHub blocks that event by default on public repositories.
