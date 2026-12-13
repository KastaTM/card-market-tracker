"""lane-policy check (P02 AC-01, hardened by PSC-07 / AC-14): the lane label and the Lane A review.

Run in CI under `pull_request_target` (opened, synchronize, reopened, labeled, unlabeled), from
the base branch, so a PR can never change the check that judges it:

    GITHUB_TOKEN=... GITHUB_REPOSITORY=owner/repo PR_NUMBER=42 python3 scripts/lane_policy.py

Rules:
- exactly one `lane:` label, one of lane:A, lane:B, lane:C;
- lane:A also needs the label `orchestrator:reviewed`, and the latest issue comment starting
  with `Orchestrator review:` from an OWNER, MEMBER or COLLABORATOR must have the first line
  `Orchestrator review: <40-hex head SHA> <ACCEPTED|REWORK_REQUIRED|BLOCKED>` naming the PR's
  current head with ACCEPTED. A new push or a later verdict therefore invalidates a review;
  comments from anyone else are ignored.

Standard library only: the job runs on the runner's own Python, with no install step.
Prints one line and exits 0 (pass) or 1 (fail, including any API error).
"""

from __future__ import annotations

import http.client
import json
import os
import re
import sys
import urllib.request
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

LANE_PREFIX = "lane:"
LANES = ("lane:A", "lane:B", "lane:C")
REVIEWED_LABEL = "orchestrator:reviewed"
REVIEW_PREFIX = "Orchestrator review:"
REVIEW_LINE = re.compile(
    r"Orchestrator review: (?P<sha>[0-9a-f]{40}) (?P<verdict>ACCEPTED|REWORK_REQUIRED|BLOCKED)"
)
TRUSTED_AUTHORS = frozenset({"OWNER", "MEMBER", "COLLABORATOR"})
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


def _list(data: Any, what: str) -> list[Any]:
    if not isinstance(data, list):
        raise ResponseError(f"{what} is not a list")
    return data


def evaluate(pull: Any, comments: list[Any]) -> Verdict:
    """`comments` in the API's order (ascending id), so the last review is the latest."""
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
    reviews = [
        c
        for c in comments
        if _str(c, "body").startswith(REVIEW_PREFIX)
        and _str(c, "author_association") in TRUSTED_AUTHORS
    ]
    problems = []
    if REVIEWED_LABEL not in labels:
        problems.append(f"label {REVIEWED_LABEL}")
    if not reviews:
        problems.append(f"no '{REVIEW_PREFIX}' comment from an owner, member or collaborator")
    else:
        latest = reviews[-1]
        first_line = _str(latest, "body").splitlines()[0]
        match = REVIEW_LINE.fullmatch(first_line)
        if match is None:
            problems.append(
                f"the latest review (comment {latest.get('id')}) needs the first line "
                f"'{REVIEW_PREFIX} <head SHA> <ACCEPTED|REWORK_REQUIRED|BLOCKED>'"
            )
        elif match["sha"] != head_sha:
            problems.append(
                f"the latest review is for {match['sha'][:7]}, not the head {head_sha[:7]}"
            )
        elif match["verdict"] != "ACCEPTED":
            problems.append(f"the latest review of head {head_sha[:7]} is {match['verdict']}")
    if problems:
        return Verdict(False, "lane:A needs the Orchestrator review: " + "; ".join(problems))
    return Verdict(
        True, f"lane:A ACCEPTED for head {head_sha[:7]} (comment {reviews[-1].get('id')})"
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
        return evaluate(pull, _comments(repo, number, get_json))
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
