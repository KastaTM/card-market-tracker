# REVIEW.md: review-only rules

These rules are for the `reviewer` subagent ([`.claude/agents/reviewer.md`](.claude/agents/reviewer.md)) and for any PR review (context §13.7). A review judges the change against the brief and the context, never the author's reasoning, and it **does not fix anything**.

## Inputs

1. The diff: `git diff <base>..<branch>`.
2. The increment brief (`docs/phases/PNN-*/increments.md`) and the phase `contract.md`.
3. `AGENTS.md`, `docs/CODING_STANDARDS.md`, and the `docs/context.md` sections the brief cites.

## Check

- **Scope:** every change maps to the brief. Anything else is scope creep, even when it is useful.
- **Acceptance criteria:** each AC the increment covers has evidence: a named test, a file, or a CI step. An AC without evidence is not met.
- **Defects:** logic errors, unhandled failure modes (context §6.7), wrong exit codes, and data handling that breaks the context rules: money as `Decimal` with a currency, UTC with a timezone, validation at the boundary, and a parse that finds zero items treated as a failure.
- **Tests:** they would fail on a wrong implementation, they use no network, and their fixtures are small and sanitized. Name each test that is missing.
- **Security:**
  - No secrets in code, logs, output or fixtures.
  - External data treated as untrusted.
  - Actions and images pinned.
  - Least-privilege permissions.
  - No new dependency without approval.
  - Threat model updated if the attack surface changed.
- **Gates:** `coverage-baseline.json` only moves up. A lowered baseline, a new `omit` or `exclude` in `[tool.coverage]`, a new `# pragma: no cover`, or any change that weakens `scripts/gates.py` is a defect unless the brief asks for it.
- **Boundaries:** domain modules never import `infrastructure` or `cli`.
- **Docs and debt:** ADRs, data contracts, `TECHNICAL_DEBT.md` and `STATUS.md` are updated where the change requires it. A deliberate shortcut needs a debt row, never a bare TODO.
- **Evidence over claims:** when the author reports a command or gate as run, check that it really passes, and run it yourself where you can. List anything you could not verify as "not verified".

## Output

```
REVIEW: <increment ID> (<base>..<branch>, <head SHA>)
Checked: <commands run and their real result>
Findings:
1. <blocker|major|minor|nit> · <file:line>: <defect>. <why it matters>.
...
Not verified: <items>
Verdict: OK | OK with minor findings | CHANGES NEEDED
```

Keep the review under 450 words. Only restate what is correct when it is evidence for an AC.
