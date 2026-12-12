# P01 — Catalog & canonical identity · Retro

From the Orchestrator decision of 2026-12-12 ([decision.md](decision.md)). Each item is a proposal; changes to `AGENTS.md`, `context.md`, hooks, CI or skills go through their own Lane A change with Owner approval.

1. **Enforce the Lane A Orchestrator review by tooling.** The P00 retro rule was written into the P01 contract and still missed on every Lane A PR. Add a required check that fails a `lane:A` PR without an `Orchestrator review:` comment (PSC-04), and a check that fails any PR without a `lane:` label.
2. **Out-of-plan work gets a PSC line first.** Owner-requested work outside the increment plan (here #32, #33) gets a one-line "Proposed scope change" entry in STATUS, approved by the Owner, before its PR opens.
3. **Hash git blobs, not working copies.** Baseline hashes in contracts use `git show HEAD:<path> | sha256sum`, so Windows CRLF checkouts don't produce false mismatches.
4. **Give the Orchestrator evidence access up front.** Check at contract time that the Orchestrator session can reach the GitHub API and download the `gates` artifact. Otherwise the phase review stalls, as it did on 2026-12-12.
5. **Rework after the report gets an addendum in the same PR** (P00 retro item 4, missed again), and the Orchestrator updates the STATUS phase fields at every Owner decision.
