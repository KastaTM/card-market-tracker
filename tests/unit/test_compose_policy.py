"""AC-12: container policy (non-root, no ports, restart, limits, pinned bases)."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
DOCKERFILE = (ROOT / "Dockerfile").read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def service() -> dict[str, Any]:
    docker = shutil.which("docker")
    if docker is None:
        if os.environ.get("GITHUB_ACTIONS"):
            pytest.fail("docker CLI missing in CI: AC-12 evidence would be lost")
        pytest.skip("docker CLI not installed locally (always present in CI)")
    # --no-env-resolution / --no-interpolate: never load .env values into the output,
    # so a failing assert can't print secrets.
    command = [docker, "compose", "-f", str(ROOT / "docker-compose.yml"), "config"]
    result = subprocess.run(
        [*command, "--no-env-resolution", "--no-interpolate", "--format", "json"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    config: dict[str, Any] = json.loads(result.stdout)
    assert list(config["services"]) == ["cmt"]
    return config["services"]["cmt"]  # type: ignore[no-any-return]


def test_restart_policy(service: dict[str, Any]) -> None:
    assert service["restart"] == "unless-stopped"


def test_resource_limits(service: dict[str, Any]) -> None:
    match = re.fullmatch(r"(\d+)([bkmg]?)", str(service["mem_limit"]).lower())
    assert match and int(match.group(1)) > 0, service["mem_limit"]
    assert float(service["cpus"]) > 0


def test_no_published_ports(service: dict[str, Any]) -> None:
    assert not service.get("ports")


def test_runs_as_non_root_and_hardened(service: dict[str, Any]) -> None:
    uid = service["user"].split(":")[0]
    assert uid.isdigit() and int(uid) != 0
    assert service["read_only"] is True
    assert service["init"] is True  # PID 1 forwards SIGTERM
    assert service["cap_drop"] == ["ALL"]
    assert "no-new-privileges:true" in service["security_opt"]


def test_data_volume(service: dict[str, Any]) -> None:
    targets = {v["target"] for v in service["volumes"]}
    assert "/data" in targets


def test_base_images_pinned_by_digest() -> None:
    images = re.findall(r"^FROM\s+(\S+)", DOCKERFILE, flags=re.MULTILINE)
    copied = re.findall(r"COPY\s+--from=(\S+)", DOCKERFILE)
    external = [i for i in images + copied if "/" in i or ":" in i]
    assert external, "expected external images"
    for image in external:
        assert re.search(r"@sha256:[0-9a-f]{64}$", image), image


def test_final_user_is_non_root() -> None:
    users = re.findall(r"^USER\s+(\S+)", DOCKERFILE, flags=re.MULTILINE)
    uid = users[-1].split(":")[0]
    assert uid.isdigit() and int(uid) != 0


def test_cmd_is_the_scheduler() -> None:
    """P02 AC-11, closes TD-005: the container runs `cmt run`, not `sleep infinity`."""
    assert re.search(r'^CMD \["cmt", "run"\]$', DOCKERFILE, re.MULTILINE)
    assert "sleep" not in DOCKERFILE


def test_stop_grace_period_above_shutdown_grace(service: dict[str, Any]) -> None:
    """ADR-0006: compose waits longer than `cmt run` does for its runs."""
    assert service["stop_grace_period"] == "45s"


def test_ci_smoke_starts_the_scheduler() -> None:
    workflow = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    for needle in (
        '"event": "scheduler.ready"',
        "docker exec cmt-run cmt healthcheck",
        '"event": "scheduler.stopped"',
        "docker stop",
        "--network none",
        "--memory 256m --cpus 0.5",
    ):
        assert needle in workflow, needle


def test_healthcheck_uses_cmt() -> None:
    assert re.search(r'^HEALTHCHECK .*CMD \["cmt", "healthcheck"\]', DOCKERFILE, re.MULTILINE)


def test_no_exposed_ports() -> None:
    assert not re.search(r"^EXPOSE\b", DOCKERFILE, flags=re.MULTILINE)


def test_dockerignore_excludes_secrets_and_git() -> None:
    lines = (ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()
    assert lines[0] == "*"  # allow-list: everything is excluded unless re-included
    reincluded = [ln for ln in lines if ln.startswith("!")]
    assert not [ln for ln in reincluded if ".env" in ln or ".git" in ln or "_legacy" in ln]


def test_ci_builds_and_smoke_tests_both_architectures() -> None:
    workflow = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    needles = (
        "linux/amd64",
        "linux/arm64",
        "ubuntu-24.04-arm",
        "cmt healthcheck",
        "id -u",
        "--read-only",
    )
    for needle in needles:
        assert needle in workflow, needle
    assert "docker push" not in workflow and "push: true" not in workflow
