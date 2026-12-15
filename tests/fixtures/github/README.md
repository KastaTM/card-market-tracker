# GitHub REST fixtures (lane-policy)

Recorded 2026-12-12 with `gh api` from `KastaTM/card-market-tracker` PR #35 (merged, `lane:A`),
trimmed to the fields `scripts/lane_policy.py` reads:

| File | Endpoint | `--jq` trim |
|---|---|---|
| `pr-35-pull.json` | `GET /repos/{repo}/pulls/35` | `{number, state, labels: [.labels[] \| {name}], head: {sha: .head.sha}, base: {ref: .base.ref}}` (`base.ref` added 2026-12-15) |
| `pr-35-comments.json` | `GET /repos/{repo}/issues/35/comments?per_page=100` | none (the PR has no comments) |
| `contents-coverage-baseline.json` | `GET /repos/{repo}/contents/coverage-baseline.json?ref=main` (2026-12-15) | `{type, encoding, size, name, path, content}` |

Sanitized: the head SHA (`f1f24a2…`) is replaced by `0000…00f1f24a`, because the secret scan
flags any 40-character hex string. The base64 `content` of the contents response is emptied for the
same reason; the tests build it. No PR had an issue comment yet, so `issue-comment.json` is one item of the
"List issue comments" response, written from the documented schema and trimmed to
`id`, `created_at`, `body`, `user.login` and `author_association`; its body uses the PSC-07 format
`Orchestrator review: <head SHA> <verdict>` (INC-02-09). The head-commit fixture went with the
committer-date rule it served.
Tests derive the label and comment variants from these files.
