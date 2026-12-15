"""lane-policy check (P02 AC-01, AC-14; P03 AC-01): lane label, Lane A review, coverage floor.

Run in CI under `pull_request_target` (opened, synchronize, reopened, labeled, unlabeled), from
the base branch, so a PR can never change the check that judges it:

    GITHUB_TOKEN=... GITHUB_REPOSITORY=owner/repo PR_NUMBER=42 python3 scripts/lane_policy.py

Rules:
- exactly one `lane:` label, one of lane:A, lane:B, lane:C;
- lane:A also needs the label `orchestrator:reviewed`, and the latest issue comment starting
  with `Orchestrator review:` from an OWNER, MEMBER or COLLABORATOR must have the first line
  `Orchestrator review: <40-hex head SHA> <ACCEPTED|REWORK_REQUIRED|BLOCKED>` naming the PR's
  current head with ACCEPTED. A new push or a later verdict therefore invalidates a review;
  comments from anyone else are ignored;
- in every lane, `overall_percent` in coverage-baseline.json is not lower at the PR's head than
  on its base branch (TD-012);
- `[tool.coverage]` in pyproject.toml is the same as on the base branch, unless lane:A.
  Both files are read through the API and parsed as data; one that is missing, unreadable or
  malformed fails the check. Other ways to weaken the gate (another coverage config file,
  scripts/gates.py itself) are left to the reviewers (REVIEW.md "Gates").

Standard library only: the job runs on the runner's own Python, with no install step.
Prints one line and exits 0 (pass) or 1 (fail, including any API error).
"""

from __future__ import annotations

import base64
import http.client
import json
import os
import re
import sys
import tomllib
import urllib.error
import urllib.parse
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
BASELINE_FILE = "coverage-baseline.json"
PYPROJECT_FILE = "pyproject.toml"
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


def _text(repo: str, name: str, ref: str, get_json: GetJson) -> str:
    """One file of the repo root at `ref`, as text. Over 1 MB the API sends no content."""
    data = get_json(f"/repos/{repo}/contents/{name}?ref={urllib.parse.quote(ref, safe='')}")
    if _str(data, "encoding") != "base64":
        raise ResponseError("no base64 content")
    return base64.b64decode(_str(data, "content")).decode("utf-8")


def _baseline_percent(text: str) -> float:
    value = _field(json.loads(text), "overall_percent")
    # The range also rejects NaN, which json accepts and which no comparison would catch.
    if isinstance(value, bool) or not isinstance(value, int | float) or not 0 <= value <= 100:
        raise ResponseError("overall_percent is not a number from 0 to 100")
    return float(value)


def _coverage_config(text: str) -> str:
    """`[tool.coverage]` in a form where equal means the same keys, values and types."""
    tool = tomllib.loads(text).get("tool", {})
    config = tool.get("coverage", {}) if isinstance(tool, dict) else None
    if not isinstance(config, dict):
        raise ResponseError("[tool.coverage] is not a table")
    return json.dumps(config, sort_keys=True, default=repr)


def coverage_problems(repo: str, pull: Any, get_json: GetJson) -> list[str]:
    """TD-012: what the PR does to the coverage floor, against the tip of its base branch."""
    # refs/heads/: a tag with the name of the base branch must never be read instead of it.
    refs = (_str(pull, "head", "sha"), "refs/heads/" + _str(pull, "base", "ref"))
    labels = [_str(label, "name") for label in _list(_field(pull, "labels"), "labels")]

    def read(name: str, parse: Callable[[str], Any]) -> tuple[Any, Any]:
        try:
            head, base = (parse(_text(repo, name, ref, get_json)) for ref in refs)
        except urllib.error.HTTPError as exc:
            if exc.code != http.client.NOT_FOUND:
                raise
            raise ResponseError(f"{name} is missing") from exc
        except (ValueError, RecursionError) as exc:  # base64, UTF-8, JSON, TOML, ResponseError
            # The class only: the message of a parser may quote the PR's own text.
            raise ResponseError(f"{name} is malformed ({type(exc).__name__})") from exc
        return head, base

    problems = []
    head, base = read(BASELINE_FILE, _baseline_percent)
    if head < base:
        problems.append(
            f"{BASELINE_FILE} is {head}, below {base} on the base branch;"
            " it only moves up (update the branch if the PR does not touch it)"
        )
    head, base = read(PYPROJECT_FILE, _coverage_config)
    if head != base and "lane:A" not in labels:
        problems.append(
            f"[tool.coverage] in {PYPROJECT_FILE} differs from the base branch;"
            " update the branch, or use lane:A if the PR changes it"
        )
    return problems


def check(repo: str, number: int, get_json: GetJson) -> Verdict:
    try:
        pull = get_json(f"/repos/{repo}/pulls/{number}")
        lane = evaluate(pull, _comments(repo, number, get_json))
        problems = coverage_problems(repo, pull, get_json)
        if problems:
            return Verdict(False, "; ".join([*([] if lane.ok else [lane.reason]), *problems]))
        return lane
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
