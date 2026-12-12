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
HEAD_DATE = "2026-12-11T23:46:10Z"  # committer date of the recorded head commit


def _load(name: str) -> Any:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def _pull(*labels: str) -> dict[str, Any]:
    pull: dict[str, Any] = _load("pr-35-pull.json")
    pull["labels"] = [{"name": name} for name in labels]
    return pull


def _comment(created_at: str, body: str | None = None) -> dict[str, Any]:
    comment: dict[str, Any] = _load("issue-comment.json")
    comment["created_at"] = created_at
    if body is not None:
        comment["body"] = body
    return comment


class FakeGitHub:
    """Serves the recorded responses by API path, like the real `get_json`."""

    def __init__(self, pull: dict[str, Any], comments: list[dict[str, Any]]) -> None:
        self.pull = pull
        self.comments = comments
        self.head = _load("pr-35-head-commit.json")
        self.paths: list[str] = []

    def __call__(self, path: str) -> Any:
        self.paths.append(path)
        number = self.pull["number"]
        if path == f"/repos/{REPO}/pulls/{number}":
            return copy.deepcopy(self.pull)
        if path == f"/repos/{REPO}/commits/{self.head['sha']}":
            return copy.deepcopy(self.head)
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


def test_recorded_fixtures_have_the_fields_the_policy_reads() -> None:
    pull = _load("pr-35-pull.json")
    assert [label["name"] for label in pull["labels"]] == ["lane:A"]
    assert _load("pr-35-head-commit.json")["sha"] == pull["head"]["sha"]
    assert _load("pr-35-head-commit.json")["commit"]["committer"]["date"] == HEAD_DATE
    assert _load("pr-35-comments.json") == []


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


def test_lane_policy_lane_a_requires_reviewed_label() -> None:
    verdict = _check(_pull("lane:A"), [_comment("2026-12-12T09:30:00Z")])
    assert not verdict.ok
    assert lane_policy.REVIEWED_LABEL in verdict.reason


def test_lane_policy_lane_a_requires_review_after_head() -> None:
    pull = _pull("lane:A", lane_policy.REVIEWED_LABEL)
    missing = _check(pull)
    assert not missing.ok
    assert "no 'Orchestrator review:' comment after" in missing.reason

    reviewed = _check(pull, [_comment("2026-12-12T09:30:00Z")])
    assert reviewed.ok, reviewed.reason


def test_lane_policy_ignores_review_before_head() -> None:
    pull = _pull("lane:A", lane_policy.REVIEWED_LABEL)
    for created_at in ("2026-12-11T20:00:00Z", HEAD_DATE):  # before, and same second as, the head
        verdict = _check(pull, [_comment(created_at)])
        assert not verdict.ok, created_at
        assert HEAD_DATE in verdict.reason


def test_lane_policy_review_comment_must_start_with_prefix() -> None:
    pull = _pull("lane:A", lane_policy.REVIEWED_LABEL)
    bodies = (
        "LGTM. Orchestrator review: ACCEPTED",
        " Orchestrator review: ACCEPTED",
        "orchestrator review: ok",
    )
    verdict = _check(pull, [_comment("2026-12-12T09:30:00Z", body) for body in bodies])
    assert not verdict.ok


def test_lane_policy_reads_every_comment_page() -> None:
    pull = _pull("lane:A", lane_policy.REVIEWED_LABEL)
    comments = [_comment("2026-12-12T08:00:00Z", "noise") for _ in range(100)]
    comments.append(_comment("2026-12-12T09:30:00Z"))
    fake = FakeGitHub(pull, comments)
    verdict = lane_policy.check(REPO, 35, fake)
    assert verdict.ok, verdict.reason
    assert sum("/comments?" in path for path in fake.paths) == 2


def test_lane_policy_fails_on_malformed_response() -> None:
    pull = _pull("lane:A", lane_policy.REVIEWED_LABEL)
    verdict = _check(pull, [{"body": "Orchestrator review: ok", "created_at": "yesterday"}])
    assert not verdict.ok
    assert "unexpected GitHub API response" in verdict.reason


def test_lane_policy_fails_on_head_sha_mismatch() -> None:
    pull = _pull("lane:A", lane_policy.REVIEWED_LABEL)
    fake = FakeGitHub(pull, [_comment("2026-12-12T09:30:00Z")])
    pull["head"]["sha"] = "1" * 40
    fake.head = {**fake.head, "sha": "2" * 40}

    def get_json(path: str) -> Any:
        return fake.head if "/commits/" in path else fake(path)

    verdict = lane_policy.check(REPO, 35, get_json)
    assert not verdict.ok
    assert "head commit does not match" in verdict.reason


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


def test_lane_policy_workflow_is_least_privilege() -> None:
    text = (ROOT / ".github" / "workflows" / "lane-policy.yml").read_text(encoding="utf-8")
    assert "types: [opened, synchronize, reopened, labeled, unlabeled]" in text
    assert re.search(r"permissions:\n  contents: read\n  pull-requests: read\n\n", text)
    assert "pull_request_target" not in text and "write" not in text
    uses = re.findall(r"uses: (\S+)", text)
    assert uses and all(re.fullmatch(r"actions/checkout@[0-9a-f]{40}", u) for u in uses)
    assert "python3 scripts/lane_policy.py" in text


def test_gates_report_has_checks_write_in_gates_job_only() -> None:
    text = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert text.count("checks: write") == 1
    gates_job = text.split("\n  gates:\n", 1)[1]
    assert "checks: write" in gates_job
    assert "name: gates-report" not in text.split("\n  gates:\n", 1)[0]
    assert '"gates-report"' in gates_job and "--rawfile text gates.json" in gates_job
    uses = re.findall(r"uses: (\S+)", text)
    assert all(re.fullmatch(r"[\w-]+/[\w-]+@[0-9a-f]{40}", u) for u in uses), uses
