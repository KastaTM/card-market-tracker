"""P02 AC-01: the lane-policy check, driven by recorded GitHub REST responses (no network)."""

from __future__ import annotations

import copy
import http.client
import io
import json
import re
import urllib.error
import urllib.request
from email.message import Message
from pathlib import Path
from typing import Any

import lane_policy
import pytest

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests" / "fixtures" / "github"
REPO = "KastaTM/card-market-tracker"


def _load(name: str) -> Any:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


HEAD = _load("pr-35-pull.json")["head"]["sha"]  # sanitized; built at run time, never a literal
OTHER = HEAD.replace("0", "1", 1)  # another 40-hex SHA


def _pull(*labels: str) -> dict[str, Any]:
    pull: dict[str, Any] = _load("pr-35-pull.json")
    pull["labels"] = [{"name": name} for name in labels]
    return pull


def _review(
    verdict: str = "ACCEPTED",
    sha: str = HEAD,
    association: str = "OWNER",
    body: str | None = None,
) -> dict[str, Any]:
    comment: dict[str, Any] = _load("issue-comment.json")
    comment["body"] = (
        body if body is not None else f"Orchestrator review: {sha} {verdict}\n\nNotes."
    )
    comment["author_association"] = association
    return comment


class FakeGitHub:
    """Serves the recorded responses by API path, like the real `get_json`."""

    def __init__(self, pull: dict[str, Any], comments: list[dict[str, Any]]) -> None:
        self.pull = pull
        self.comments = comments
        self.paths: list[str] = []

    def __call__(self, path: str) -> Any:
        self.paths.append(path)
        number = self.pull["number"]
        if path == f"/repos/{REPO}/pulls/{number}":
            return copy.deepcopy(self.pull)
        match = re.fullmatch(
            rf"/repos/{REPO}/issues/{number}/comments\?per_page=100&page=(\d+)", path
        )
        if match:
            page = int(match.group(1))
            return copy.deepcopy(self.comments[(page - 1) * 100 : page * 100])
        raise AssertionError(f"unexpected API path {path}")


def _check(
    pull: dict[str, Any], comments: list[dict[str, Any]] | None = None
) -> lane_policy.Verdict:
    return lane_policy.check(REPO, pull["number"], FakeGitHub(pull, comments or []))


def _reviewed() -> dict[str, Any]:
    return _pull("lane:A", lane_policy.REVIEWED_LABEL)


def test_recorded_fixtures_have_the_fields_the_policy_reads() -> None:
    pull = _load("pr-35-pull.json")
    assert [label["name"] for label in pull["labels"]] == ["lane:A"]
    assert _load("pr-35-comments.json") == []
    comment = _load("issue-comment.json")
    assert comment["author_association"] == "OWNER"
    assert comment["body"].splitlines()[0] == f"Orchestrator review: {HEAD} ACCEPTED"


def test_lane_policy_fails_without_lane_label() -> None:
    verdict = _check(_pull("documentation"))
    assert not verdict.ok
    assert "no lane: label" in verdict.reason


def test_lane_policy_requires_one_lane_label() -> None:
    verdict = _check(_pull("lane:B", "lane:C"))
    assert not verdict.ok
    assert "2 lane: labels" in verdict.reason


def test_lane_policy_rejects_unknown_lane() -> None:
    verdict = _check(_pull("lane:D"))
    assert not verdict.ok
    assert "unknown lane" in verdict.reason


@pytest.mark.parametrize("lane", ["lane:B", "lane:C"])
def test_lane_policy_lane_bc_need_no_review(lane: str) -> None:
    verdict = _check(_pull(lane))
    assert verdict.ok, verdict.reason
    assert lane in verdict.reason


def test_lane_policy_recorded_lane_a_pr_without_review_fails() -> None:
    pull = _load("pr-35-pull.json")
    verdict = lane_policy.check(REPO, 35, FakeGitHub(pull, _load("pr-35-comments.json")))
    assert not verdict.ok
    assert lane_policy.REVIEWED_LABEL in verdict.reason


def test_lane_policy_recorded_review_passes() -> None:
    verdict = _check(_reviewed(), [_load("issue-comment.json")])
    assert verdict.ok, verdict.reason
    assert HEAD[:7] in verdict.reason


def test_lane_policy_lane_a_requires_reviewed_label() -> None:
    verdict = _check(_pull("lane:A"), [_review()])
    assert not verdict.ok
    assert lane_policy.REVIEWED_LABEL in verdict.reason


def test_lane_policy_lane_a_requires_a_review_comment() -> None:
    verdict = _check(_reviewed())
    assert not verdict.ok
    assert "no 'Orchestrator review:' comment" in verdict.reason


def test_lane_policy_requires_head_sha_match() -> None:
    """A review of an earlier head does not cover a new push."""
    verdict = _check(_reviewed(), [_review(sha=OTHER)])
    assert not verdict.ok
    assert OTHER[:7] in verdict.reason and HEAD[:7] in verdict.reason
    assert _check(_reviewed(), [_review(sha=OTHER), _review()]).ok


@pytest.mark.parametrize("later", ["REWORK_REQUIRED", "BLOCKED"])
def test_lane_policy_latest_verdict_wins(later: str) -> None:
    verdict = _check(_reviewed(), [_review("ACCEPTED"), _review(later)])
    assert not verdict.ok
    assert later in verdict.reason
    assert _check(_reviewed(), [_review(later), _review("ACCEPTED")]).ok


@pytest.mark.parametrize("association", ["NONE", "CONTRIBUTOR", "FIRST_TIME_CONTRIBUTOR", ""])
def test_lane_policy_ignores_untrusted_author(association: str) -> None:
    untrusted = _review(association=association)
    assert not _check(_reviewed(), [untrusted]).ok
    # An untrusted later REWORK_REQUIRED cannot block a trusted ACCEPTED either.
    trusted_then_untrusted = [_review(), _review("REWORK_REQUIRED", association=association)]
    assert _check(_reviewed(), trusted_then_untrusted).ok


@pytest.mark.parametrize("association", ["OWNER", "MEMBER", "COLLABORATOR"])
def test_lane_policy_accepts_trusted_authors(association: str) -> None:
    assert _check(_reviewed(), [_review(association=association)]).ok


@pytest.mark.parametrize(
    "first_line",
    [
        "Orchestrator review: ACCEPTED",  # the pre-PSC-07 format
        "Orchestrator review: {head} accepted",
        "Orchestrator review: {head} ACCEPTED and more",
        "Orchestrator review: {short} ACCEPTED",
        "Orchestrator review:  {head} ACCEPTED",
    ],
)
def test_lane_policy_latest_review_must_be_well_formed(first_line: str) -> None:
    body = first_line.format(head=HEAD, short=HEAD[:7]) + "\n\nNotes."
    verdict = _check(_reviewed(), [_review(), _review(body=body)])
    assert not verdict.ok
    assert "first line" in verdict.reason


def test_lane_policy_verdict_is_read_from_the_first_line_only() -> None:
    body = f"Orchestrator review: {HEAD} REWORK_REQUIRED\n\nOnce fixed: {HEAD} ACCEPTED"
    assert not _check(_reviewed(), [_review(body=body)]).ok


def test_lane_policy_review_comment_must_start_with_prefix() -> None:
    bodies = (
        f"LGTM. Orchestrator review: {HEAD} ACCEPTED",
        f" Orchestrator review: {HEAD} ACCEPTED",
        f"orchestrator review: {HEAD} ACCEPTED",
    )
    verdict = _check(_reviewed(), [_review(body=body) for body in bodies])
    assert not verdict.ok
    assert "no 'Orchestrator review:' comment" in verdict.reason


def test_lane_policy_reads_every_comment_page() -> None:
    comments = [_review(body="noise") for _ in range(100)]
    comments.append(_review())
    fake = FakeGitHub(_reviewed(), comments)
    verdict = lane_policy.check(REPO, 35, fake)
    assert verdict.ok, verdict.reason
    assert sum("/comments?" in path for path in fake.paths) == 2


def test_lane_policy_fails_on_malformed_response() -> None:
    verdict = _check(_reviewed(), [{"body": f"Orchestrator review: {HEAD} ACCEPTED"}])
    assert not verdict.ok
    assert "unexpected GitHub API response" in verdict.reason


@pytest.mark.parametrize(
    "error",
    [
        urllib.error.HTTPError("https://api.github.com/x", 403, "Forbidden", Message(), None),
        urllib.error.URLError("timed out"),
        http.client.RemoteDisconnected("closed"),
        UnicodeDecodeError("utf-8", b"\xff", 0, 1, "bad byte"),
    ],
)
def test_lane_policy_fails_on_api_error(
    error: Exception, capsys: pytest.CaptureFixture[str]
) -> None:
    def get_json(path: str) -> Any:
        raise error

    env = {"GITHUB_TOKEN": "test-token", "GITHUB_REPOSITORY": REPO, "PR_NUMBER": "35"}
    assert lane_policy.main(env=env, get_json=get_json) == 1
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 1
    assert lines[0].startswith("lane-policy: FAIL — GitHub API error")


def test_github_get_json_never_follows_redirects() -> None:
    handler = lane_policy._NoRedirect()
    request = urllib.request.Request("https://api.github.com/x")
    assert (
        handler.redirect_request(request, None, 301, "Moved", Message(), "https://evil.test/")
        is None
    )


def test_main_prints_one_line_and_exit_code(capsys: pytest.CaptureFixture[str]) -> None:
    env = {"GITHUB_TOKEN": "test-token", "GITHUB_REPOSITORY": REPO, "PR_NUMBER": "35"}
    fail = lane_policy.main(env=env, get_json=FakeGitHub(_pull("lane:A"), []))
    ok = lane_policy.main(env=env, get_json=FakeGitHub(_pull("lane:C"), []))
    lines = capsys.readouterr().out.splitlines()
    assert (fail, ok) == (1, 0)
    assert len(lines) == 2
    assert lines[0].startswith("lane-policy: FAIL")
    assert lines[1].startswith("lane-policy: PASS")


def test_main_fails_without_environment(capsys: pytest.CaptureFixture[str]) -> None:
    assert lane_policy.main(env={}) == 1
    assert "GITHUB_TOKEN" in capsys.readouterr().out


def test_github_get_json_sends_token_and_parses(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, Any] = {}

    def fake_open(opener: Any, request: Any, timeout: float) -> io.BytesIO:
        seen["url"] = request.full_url
        seen["auth"] = request.get_header("Authorization")
        seen["timeout"] = timeout
        return io.BytesIO(b'{"ok": true}')

    monkeypatch.setattr(urllib.request.OpenerDirector, "open", fake_open)
    get_json = lane_policy.github_get_json("test-token", "https://api.github.com")
    assert get_json("/repos/x/y/pulls/1") == {"ok": True}
    assert seen == {
        "url": "https://api.github.com/repos/x/y/pulls/1",
        "auth": "Bearer test-token",
        "timeout": lane_policy.TIMEOUT_S,
    }


def _workflow(name: str) -> str:
    return (ROOT / ".github" / "workflows" / name).read_text(encoding="utf-8")


def _job(text: str, name: str) -> str:
    """The text of one top-level job of a workflow (up to the next job)."""
    body = text.split(f"\n  {name}:\n", 1)[1]
    return re.split(r"\n  [\w-]+:\n", body, maxsplit=1)[0]


def test_lane_policy_workflow_never_checks_out_pr_code() -> None:
    text = _workflow("lane-policy.yml")
    assert re.search(
        r"on:\n  pull_request_target:\n"
        r"    types: \[opened, synchronize, reopened, labeled, unlabeled, edited\]",
        text,
    )
    assert re.search(r"\n  pull_request:", text) is None  # the PR's own copy never runs
    assert "ref:" not in text and "head.sha" not in text and "head.ref" not in text
    for installer in (r"\buv\b", r"\bpip\b", r"setup-python", r"setup-uv", r"\bnpm\b"):
        assert re.search(installer, text) is None, installer
    assert "persist-credentials: false" in text
    assert re.search(r"permissions:\n  contents: read\n  pull-requests: read\n\n", text)
    assert "write" not in text
    uses = re.findall(r"uses: (\S+)", text)
    assert uses and all(re.fullmatch(r"actions/checkout@[0-9a-f]{40}", u) for u in uses)
    assert "python3 scripts/lane_policy.py" in text


def test_gates_report_job_isolated() -> None:
    text = _workflow("ci.yml")
    assert text.count("checks: write") == 1
    report = _job(text, "gates-report")
    assert "checks: write" in report
    assert "needs: gates" in report and "if: ${{ always() }}" in report
    for pr_code in (r"actions/checkout", r"\buv\b", r"setup-uv", r"\bpip\b", r"scripts/"):
        assert re.search(pr_code, report) is None, pr_code
    assert '"gates-report"' in report and "--rawfile text gates.json" in report
    assert re.search(
        r"permissions:\n      actions: read[^\n]*\n      checks: write\n    steps:", report
    )  # nothing else
    assert "no gates report" in report  # a missing artifact still posts a failing report
    gates = _job(text, "gates")
    assert re.search(r"permissions:\n      contents: read\n", gates)
    uses = re.findall(r"uses: (\S+)", text)
    assert all(re.fullmatch(r"[\w-]+/[\w-]+@[0-9a-f]{40}", u) for u in uses), uses
