---
name: "cmt-phase-review"
description: "Revisa como Orchestrator un PR de carril A o un informe de fase de Card Market Tracker (CMT), verificando la CI real en GitHub, y emite ACCEPTED / REWORK_REQUIRED / BLOCKED."
---

# CMT Phase Review

Use this as the **Orchestrator** to review a Lane A increment PR or a Phase Completion Report, and to issue a formal decision.

The core rule: **verify, don't trust.** A claim in a report is not evidence. Talk to the Owner in the language they use; write `decision.md` in English.

## 0. Independence check

If this session wrote or directed the implementation under review, say so. Recommend running the review in a fresh session and stop, unless the Owner explicitly accepts the conflict.

## 1. Inputs

- `docs/phases/PNN-*/contract.md` and `increments.md`
- `report.md` (phase review only)
- The PR(s)
- `docs/STATUS.md`
- `docs/context.md` §13 (lanes, gates)

## 2. Verify (use `gh`)

If `gh` isn't available, ask the Owner for links. Any item you can't check is `NOT VERIFIED`, and `NOT VERIFIED` counts as `NOT MET`.

1. **PR facts.** Run `gh pr view <n> --json state,headRefOid,baseRefName,labels,files,additions,deletions,reviews`. Exactly one lane label, and it must match the brief.
2. **CI on the exact head commit.** Run `gh pr checks <n>` and `gh run list --commit <headSHA>`. Every required check must be green **on the head SHA**, except `lane-policy` on a Lane A PR, which stays red until this review is posted: confirm from its log that this is the only reason. A green run on an older commit doesn't count.
3. **Gates.** Read `gates.json` from the `gates-report` check-run on the head SHA, as the `cmt-gates` skill describes, and compare it, line by line, with what the report claims.
4. **Scope.** Compare the changed files against the brief or contract. Flag out-of-scope changes. Flag edits to protected files (`docs/context.md`, accepted ADRs, `decision.md`, workflows outside Lane A).
5. **Acceptance criteria.** For each AC, find its evidence: the test exists and ran in CI, the file exists, the CI step passed. Mark each one `MET`, `NOT MET` or `NOT VERIFIED`.
6. **Independent review.** The `reviewer` subagent's output is present. For Lane A, `sec` has reviewed where security is touched.
7. **Spot-check the diff.** Read the riskiest parts: identity and matching, migrations, normalization, anomaly logic, alert dedup, secrets, CI and Docker. Record each defect with `file:line`.
8. **Docs.** ADRs, data contracts, `TECHNICAL_DEBT.md` and STATUS are updated where touched.
9. **Phase-level checks.** Every increment is merged. The generated sections of the report match the `gh` evidence. A retro is proposed.

## 3. Decide (Appendix C format)

- **ACCEPTED** only if every AC is `MET`, every gate is `PASS` or a justified `N/A`, and CI is green on the head commit (except `lane-policy` on a Lane A PR, as in step 2 above).
- **REWORK_REQUIRED** with numbered items `RW-01…`. Each item gives the problem, the evidence (link or `file:line`), the required change, and how the fix will be verified.
- **BLOCKED** when the cause is external. Give the reason and the unblock condition.

Rank findings by severity. Keep the decision short.

## 4. After the decision

- **Phase review:** write the text of `docs/phases/PNN-*/decision.md`. The Owner commits it: a hook blocks agents.
- **Delegated review** (`AGENTS.md`, "Who reviews"): you are read-only. Return the verdict and the comment text (for a phase, also the `decision.md` text), and stop: no comment, label, STATUS edit or merge. The session that started you posts the text unchanged, with one line below the verdict line that names the delegation, and does the steps below; `AGENTS.md` is its permission to post. One verdict per head SHA, unless the Owner asks for another.
- **Review by this session:** draft the PR review. Posting it publishes on the Owner's behalf, so ask first unless this request already asked for it.
- **Lane A increment, once posting is approved:** check that the head SHA is still the one you reviewed (`gh pr view <n> --json headRefOid`). Post the review as a PR comment whose **first line** is exactly `Orchestrator review: <40-hex head SHA> <ACCEPTED|REWORK_REQUIRED|BLOCKED>` (`gh pr comment <n> --body-file <file>`), then, **only when the verdict is ACCEPTED**, add the label (`gh pr edit <n> --add-label orchestrator:reviewed`). `lane-policy` (PSC-07) reads only the latest such comment from an owner, member or collaborator: it must name the current head with `ACCEPTED`, so a `REWORK_REQUIRED` or `BLOCKED` review fails the check on its next run. A comment does not rerun the check, so on any non-`ACCEPTED` verdict you **must** remove the label if present (`gh pr edit <n> --remove-label orchestrator:reviewed`): the unlabel event reruns `lane-policy`, which then fails. Order matters: label events rerun `lane-policy`, which needs the comment to exist. Then confirm that the latest run of `gh run list --workflow lane-policy.yml --event pull_request_target --commit <head SHA>` is a success (`gh pr checks` cannot tell the real run from a forged one). A later push invalidates the review: review the new head, post a new comment with its SHA, and remove and re-add the label to rerun the check.
- **ACCEPTED phase:** propose a retro (5 bullets max: what changes in skills, hooks, `CLAUDE.md` or context) and the `phase-NN` tag. The session that opened the closing PR merges it after the Owner's OK for that PR, given in chat. The tag needs the Owner's OK too.
- Update STATUS with the `cmt-status` skill.
- Never declare `PHASE CLOSED` without `ACCEPTED`.