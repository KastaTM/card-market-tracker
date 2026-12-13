# Third-party skills and tooling register

Rules: [context §14.2](context.md#142-third-party-tooling-evaluate-in-p0-adopt-via-lane-a) and [§14.3](context.md#143-rules-for-third-party-skills-plugins-and-mcp-servers). Evaluating is not adopting: each adoption is a separate Lane A change. Evaluations are filled by SPIKE-00-01; first-party skills are registered by INC-00-08.

## Evaluations

| Tool | Licence | Commit evaluated | `SKILL.md` + scripts read (yes / partial / no) | Remote instructions loaded at runtime | Overlap with our process | Verdict (`ADOPT-LATER` / `REJECT` / `DEFER`) | Reason |
|---|---|---|---|---|---|---|---|
| Superpowers plugin as a whole (hooks) | MIT | `obra/superpowers@22f0b463e7a5e579904dd6211a520321035526f7` | partial: hooks and plugin files read (summary-level); the injected `using-superpowers` skill not read | no download seen; the `SessionStart` hook injects a local skill into every session (startup, clear, compact) | High: its brainstorm → plan → execute flow competes with contract → increment | `REJECT` | Installing the plugin imposes a second process and a permanent context cost on every session (context §14.2: "our process is the process") |
| Superpowers `test-driven-development` | MIT | `obra/superpowers@22f0b463e7a5e579904dd6211a520321035526f7` | partial: `SKILL.md`, `writing-good-tests.md` (summary-level) | no (summary-level) | High: same rule as ours (tests first) | `ADOPT-LATER` | Useful technique; vendor `SKILL.md` only, without the plugin or its hook |
| Superpowers `verification-before-completion` | MIT | `obra/superpowers@22f0b463e7a5e579904dd6211a520321035526f7` | partial: `SKILL.md` (summary-level) | no (summary-level) | High: matches "evidence over claims" and the gates | `ADOPT-LATER` | Reinforces our gates rule; vendor `SKILL.md` only |
| Superpowers `systematic-debugging` | MIT | `obra/superpowers@22f0b463e7a5e579904dd6211a520321035526f7` | partial: `SKILL.md`, `find-polluter.sh` (summary-level); other `*.md` not read | no (summary-level) | Medium | `ADOPT-LATER` | The method is useful; `find-polluter.sh` is npm-specific with unquoted variables, so it is not vendored |
| Superpowers `receiving-code-review` | MIT | `obra/superpowers@22f0b463e7a5e579904dd6211a520321035526f7` | partial: `SKILL.md` (summary-level) | no (summary-level) | Medium: overlaps our review step | `DEFER` | Its templates post PR replies via `gh api`; revisit after `REVIEW.md` (INC-00-07) |
| Superpowers `using-git-worktrees` | MIT | `obra/superpowers@22f0b463e7a5e579904dd6211a520321035526f7` | partial: `SKILL.md` (summary-level) | no instructions loaded; it may run package installs (summary-level) | Conflicts with our flow: one increment at a time, one PR each, in the local folder | `REJECT` | Not our workflow |
| Trail of Bits `static-analysis` (Semgrep) | CC-BY-SA-4.0 | `trailofbits/skills@149d7b21f4067765b82e67029730b42d228ef4b4` | partial: Semgrep `SKILL.md`, `run-scans.sh`, `merge_sarif.py` (summary-level) | **yes**: `git clone --depth 1` of third-party rule repos and registry rulesets at runtime | Medium: would add a SAST gate | `DEFER` | Runtime rule downloads break §14.3; revisit with vendored, pinned rules as a Lane A gate change |
| Trail of Bits `static-analysis` (CodeQL) | CC-BY-SA-4.0 | `trailofbits/skills@149d7b21f4067765b82e67029730b42d228ef4b4` | no: `SKILL.md` only | not verified | Low | `DEFER` | Needs the CodeQL CLI; ARM64 support and cost not checked; low value at our size |
| Trail of Bits `supply-chain-risk-auditor` | CC-BY-SA-4.0 | `trailofbits/skills@149d7b21f4067765b82e67029730b42d228ef4b4` | no: `SKILL.md` only; `scripts/`, `agents/` not read | not verified (`SKILL.md` describes registry/GitHub lookups) | High when adding dependencies (Lane A) | `DEFER` | Potentially useful for new dependencies; scripts unread |
| Trail of Bits `agentic-actions-auditor` | CC-BY-SA-4.0 | `trailofbits/skills@149d7b21f4067765b82e67029730b42d228ef4b4` | partial: `SKILL.md`, `README.md`; references not read | not verified (uses `gh api` to read workflows) | Only relevant with a Claude GitHub Action | `DEFER` | Becomes relevant only together with `claude-code-action` |
| Trail of Bits `differential-review` | CC-BY-SA-4.0 | `trailofbits/skills@149d7b21f4067765b82e67029730b42d228ef4b4` | no: `SKILL.md` + file listing; agents, commands and other `*.md` not read | not verified | High: duplicates our fresh-context reviewer | `DEFER` | Revisit after the `reviewer` subagent exists (INC-00-07) |
| Trail of Bits `insecure-defaults` | CC-BY-SA-4.0 | `trailofbits/skills@149d7b21f4067765b82e67029730b42d228ef4b4` | partial: `workflows/audit.js`, `tests/harness.js` (summary-level); references not read | no downloads seen (summary-level) | Medium | `REJECT` | `audit.js` sends the scanned source to model calls with undeclared tool permissions |
| `anthropics/claude-code-action` (self-hosted PR review in Actions) | MIT | `anthropics/claude-code-action@d305b0f28abc435c6c13fb5a49abec683fbfc74f` | partial: `README.md`, `action.yml`, `docs/security.md` (summary-level) | installs Bun, npm and apt packages in the runner at runtime; instruction loading not verified | Low: we review locally with a fresh-context subagent | `DEFER` | Needs an API key billed apart from the Pro plan, write permissions by default, and a prompt-injection surface from PR content. Revisit if the Owner wants automatic PR review and accepts the cost (Lane A, with `agentic-actions-auditor`) |
| GitHub Code Review (Anthropic-managed PR review) | Anthropic commercial terms (hosted service) | n/a (hosted) | no: not evaluated beyond §14.2 | not verified | Low: same role as the action | `DEFER` | Same decision as `claude-code-action`: only if the Owner wants automatic PR review and accepts the cost; evaluate then |
| Anthropic `skill-creator` | Apache-2.0 (`LICENSE.txt`) | `anthropics/skills@c82f95bc9d46711013adb11f692bcd915f559ce0` | partial: `SKILL.md`, `LICENSE.txt`, `scripts/run_loop.py`, `run_eval.py`, `package_skill.py`, `eval-viewer/generate_review.py` (summary-level); `agents/*.md` not read | no downloads seen; `run_eval.py` spawns `claude -p` per test prompt | Low: context §14.1 names it as the tool for building our skills | `ADOPT-LATER` | Needed by INC-00-08. That increment must either use this pinned commit or check that the copy shipped with Claude Code matches it, and read `agents/*.md`. Keep eval loops small (each run costs tokens) |
| Claude Code built-in `/code-review` | Anthropic commercial terms (part of Claude Code) | n/a (bundled; version = installed Claude Code) | no: public docs only | not verified (bundled, nothing installed) | High: complements the fresh-context reviewer | `ADOPT-LATER` | Cheap extra check before a PR; never `--fix` without review |
| Claude Code built-in `/security-review` | Anthropic commercial terms (part of Claude Code) | n/a (bundled; version = installed Claude Code) | no: public docs only | not verified (bundled, nothing installed) | High for Lane A | `ADOPT-LATER` | Extra security pass on Lane A PRs |

**How this was evaluated (SPIKE-00-01, 2026-12-07):** commits pinned with `gh api`. Files were read through web fetches at those commits by a research subagent, **at summary level, not byte by byte**. That is why no row says "yes", and claims marked "(summary-level)" or "not verified" are unconfirmed. Before any `ADOPT-LATER` item is adopted, the Lane A increment that adopts it must:

- read every file it vendors in full;
- vendor them under `.claude/skills/vendor/<name>/` with `LICENSE` and `SOURCE` (repo, full commit, date);
- update this register (context §14.3).

**Licence note:** Trail of Bits skills are CC-BY-SA-4.0. Vendoring them, or adapting them into our files, requires attribution, and the adapted material must keep the same licence. Decide on that before any adoption.

## First-party skills

| Skill | Path | Used by | Evals |
|---|---|---|---|
| `cmt-phase-contract` | `.claude/skills/cmt-phase-contract/` | Orchestrator | `evals/evals.json` |
| `cmt-phase-review` | `.claude/skills/cmt-phase-review/` | Orchestrator | `evals/evals.json` |
| `cmt-status` | `.claude/skills/cmt-status/` | Orchestrator | `evals/evals.json` |
| `cmt-increment-brief` | `.claude/skills/cmt-increment-brief/` | Orchestrator / Executor | `evals/evals.json` |
| `cmt-gates` | `.claude/skills/cmt-gates/` | Executor | `evals/evals.json` |
| `cmt-phase-report` | `.claude/skills/cmt-phase-report/` | Executor | `evals/evals.json` |
| `cmt-adr` | `.claude/skills/cmt-adr/` | Any | `evals/evals.json` |

The first three are the Owner's saved skills, committed unmodified. The other four were written with Anthropic `skill-creator` at `anthropics/skills@c82f95bc9d46711013adb11f692bcd915f559ce0` (`SKILL.md` and `agents/*.md` read; no `skill-creator` script run and nothing vendored). The copy shipped with Claude Code on 2026-12-07 did not match that commit, so it was not used. Evals are a single pass per prompt, without baseline runs.
