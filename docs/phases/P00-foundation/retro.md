# P00 — Foundation · Retro

From the Orchestrator decision of 2026-12-08 ([decision.md](decision.md)). Each item is a proposal; changes to `AGENTS.md`, `context.md`, hooks or skills go through their own Lane A change with Owner approval.

1. Lane A merges need a recorded Orchestrator review before merge (a PR comment or a decision-style note), not only an in-chat approval.
2. Run `sec` for every diff under `scripts/hooks/`, `.claude/`, `.github/` or secrets handling, not only "when relevant".
3. Shell-guard hooks are regex heuristics: prefer Claude Code permission deny rules or sandboxing over more regex, and revisit TD-007 at each retro.
4. When rework lands after `report.md`, regenerate the report or add an addendum in the same PR.
5. Keep the phase-level STATUS fields current: the SessionStart hook injects them into every session.
