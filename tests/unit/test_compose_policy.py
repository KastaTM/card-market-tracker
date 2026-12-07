"""AC-12: container policy (non-root, no ports, restart, limits, pinned bases)."""

from __future__ import annotations

import json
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
        pytest.skip("docker CLI not installed (always present in CI)")
    result = subprocess.run(
        [docker, "compose", "-f", str(ROOT / "docker-compose.yml"), "config", "--format", "json"],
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
    assert int(service["mem_limit"]) > 0
    assert float(service["cpus"]) > 0


def test_no_published_ports(service: dict[str, Any]) -> None:
    assert not service.get("ports")


def test_runs_as_non_root_and_hardened(service: dict[str, Any]) -> None:
    uid = service["user"].split(":")[0]
    assert uid.isdigit() and int(uid) != 0
    assert service["read_only"] is True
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
    for needle in ("linux/amd64", "linux/arm64", "ubuntu-24.04-arm", "cmt healthcheck", "id -u"):
        assert needle in workflow, needle
    assert "docker push" not in workflow and "push: true" not in workflow
