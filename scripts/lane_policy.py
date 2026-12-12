"""lane-policy check (P02 AC-01): enforce the lane label and, for Lane A, the Orchestrator review.

Run in CI on every pull_request event (opened, synchronize, reopened, labeled, unlabeled):

    GITHUB_TOKEN=... GITHUB_REPOSITORY=owner/repo PR_NUMBER=42 python3 scripts/lane_policy.py

Rules:
- exactly one `lane:` label, one of lane:A, lane:B, lane:C;
- lane:A also needs the label `orchestrator:reviewed` and an issue comment whose body starts
  with `Orchestrator review:`, created after the head commit's committer date, so a new push
  invalidates an earlier review.

Standard library only: the job runs on the runner's own Python, with no install step.
Prints one line and exits 0 (pass) or 1 (fail, including any API error).
"""

from __future__ import annotations

import http.client
import json
import os
import sys
import urllib.request
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any

LANE_PREFIX = "lane:"
LANES = ("lane:A", "lane:B", "lane:C")
REVIEWED_LABEL = "orchestrator:reviewed"
REVIEW_PREFIX = "Orchestrator review:"
API_URL = "https://api.github.com"
PER_PAGE = 100
MAX_PAGES = 50
TIMEOUT_S = 20.0

GetJson = Callable[[str], Any]


@dataclass(frozen=True)
class Verdict:
    ok: bool
    reason: str


class ResponseError(ValueError):
    """The GitHub API answered with something this check does not understand."""


def _field(data: Any, *keys: str) -> Any:
    for key in keys:
        if not isinstance(data, dict) or key not in data:
            raise ResponseError("missing field " + ".".join(keys))
        data = data[key]
    return data


def _str(data: Any, *keys: str) -> str:
    value = _field(data, *keys)
    if not isinstance(value, str):
        raise ResponseError("field " + ".".join(keys) + " is not a string")
    return value


def _timestamp(data: Any, *keys: str) -> datetime:
    value = _str(data, *keys)
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError as exc:
        raise ResponseError(f"field {'.'.join(keys)} is not an ISO 8601 time: {value!r}") from exc
    if parsed.tzinfo is None:
        raise ResponseError(f"field {'.'.join(keys)} has no timezone: {value!r}")
    return parsed


def _list(data: Any, what: str) -> list[Any]:
    if not isinstance(data, list):
        raise ResponseError(f"{what} is not a list")
    return data


def evaluate(pull: Any, comments: list[Any], head_commit: Any) -> Verdict:
    labels = [_str(label, "name") for label in _list(_field(pull, "labels"), "labels")]
    lanes = sorted(label for label in labels if label.startswith(LANE_PREFIX))
    if not lanes:
        return Verdict(False, "no lane: label; add exactly one of " + ", ".join(LANES))
    if len(lanes) > 1:
        return Verdict(False, f"{len(lanes)} lane: labels ({', '.join(lanes)}); keep exactly one")
    lane = lanes[0]
    if lane not in LANES:
        return Verdict(False, f"unknown lane label {lane}; use one of " + ", ".join(LANES))
    if lane != "lane:A":
        return Verdict(True, f"{lane}: no Orchestrator review required")

    head_sha = _str(pull, "head", "sha")
    if _str(head_commit, "sha") != head_sha:
        raise ResponseError("head commit does not match the PR head SHA")
    head_date_text = _str(head_commit, "commit", "committer", "date")
    head_date = _timestamp(head_commit, "commit", "committer", "date")
    reviews = [
        c
        for c in comments
        if _str(c, "body").startswith(REVIEW_PREFIX) and _timestamp(c, "created_at") > head_date
    ]
    missing = []
    if REVIEWED_LABEL not in labels:
        missing.append(f"label {REVIEWED_LABEL}")
    if not reviews:
        missing.append(f"no '{REVIEW_PREFIX}' comment after head {head_sha[:7]} ({head_date_text})")
    if missing:
        return Verdict(False, "lane:A needs the Orchestrator review: " + "; ".join(missing))
    return Verdict(
        True, f"lane:A reviewed after head {head_sha[:7]} (comment {reviews[-1].get('id')})"
    )


def _comments(repo: str, number: int, get_json: GetJson) -> list[Any]:
    comments: list[Any] = []
    for page in range(1, MAX_PAGES + 1):
        path = f"/repos/{repo}/issues/{number}/comments?per_page={PER_PAGE}&page={page}"
        batch = _list(get_json(path), "comments")
        comments.extend(batch)
        if len(batch) < PER_PAGE:
            return comments
    raise ResponseError(f"more than {MAX_PAGES * PER_PAGE} comments")


def check(repo: str, number: int, get_json: GetJson) -> Verdict:
    try:
        pull = get_json(f"/repos/{repo}/pulls/{number}")
        comments = _comments(repo, number, get_json)
        head_commit = get_json(f"/repos/{repo}/commits/{_str(pull, 'head', 'sha')}")
        return evaluate(pull, comments, head_commit)
    except ResponseError as exc:
        return Verdict(False, f"unexpected GitHub API response: {exc}")
    except (OSError, http.client.HTTPException, ValueError) as exc:  # URLError, JSON, UTF-8
        return Verdict(False, f"GitHub API error: {exc}")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Never follow a redirect: urllib would resend the Authorization header to the new host."""

    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


def github_get_json(token: str, api_url: str = API_URL) -> GetJson:
    opener = urllib.request.build_opener(_NoRedirect)

    def get_json(path: str) -> Any:
        request = urllib.request.Request(
            api_url.rstrip("/") + path,
            headers={
                "Accept": "application/vnd.github+json",
                "Authorization": f"Bearer {token}",
                "X-GitHub-Api-Version": "2022-11-28",
                "User-Agent": "cmt-lane-policy",
            },
        )
        with opener.open(request, timeout=TIMEOUT_S) as response:
            return json.loads(response.read().decode("utf-8"))

    return get_json


def main(env: Mapping[str, str] | None = None, get_json: GetJson | None = None) -> int:
    env = os.environ if env is None else env
    missing = [k for k in ("GITHUB_TOKEN", "GITHUB_REPOSITORY", "PR_NUMBER") if not env.get(k)]
    if missing or not env.get("PR_NUMBER", "").isdigit():
        verdict = Verdict(False, "set GITHUB_TOKEN, GITHUB_REPOSITORY and a numeric PR_NUMBER")
    else:
        fetch = get_json or github_get_json(env["GITHUB_TOKEN"], env.get("GITHUB_API_URL", API_URL))
        verdict = check(env["GITHUB_REPOSITORY"], int(env["PR_NUMBER"]), fetch)
    print(f"lane-policy: {'PASS' if verdict.ok else 'FAIL'} — {verdict.reason}")
    return 0 if verdict.ok else 1


if __name__ == "__main__":
    sys.exit(main())
