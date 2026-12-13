"""AC-13: `cmt catalog import` as a separate process, on fixtures via a mock transport."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "catalog" / "tcgdex"
# The child runs in a temp dir; ADR-0006 resolves the sources file against the working
# directory, so point it at the repo's file (INC-02-04, Owner 2026-12-12).
SOURCES_FILE = Path(__file__).resolve().parents[2] / "config" / "sources.toml"

# Runs in the child: no network at all, then the real CLI with a mock transport.
DRIVER = """
import json, socket, sys
from pathlib import Path

def refuse(*a, **k):
    raise RuntimeError("network access in a test subprocess")

socket.getaddrinfo = refuse
socket.create_connection = refuse
socket.socket.connect = refuse

import httpx
import card_market_tracker.cli as cli
from card_market_tracker.infrastructure.http import SourceClient
from card_market_tracker.infrastructure.sources.tcgdex.importer import tcgdex_policy

fixtures = Path(sys.argv[1])
routes = {}
for lang in ("en", "es"):
    detail = json.loads((fixtures / f"set-me06-{lang}.json").read_text(encoding="utf-8"))
    detail["cardCount"]["total"] = len(detail["cards"])
    routes[f"/v2/{lang}/sets/me06"] = detail
    for card in detail["cards"]:
        routes[f"/v2/{lang}/cards/{card['id']}"] = {
            "id": card["id"], "localId": card["localId"], "name": card["name"],
            "set": {"id": "me06", "name": detail["name"]}, "variants": {"normal": True},
        }
if len(sys.argv) > 2 and sys.argv[2] == "--break-card":
    del sys.argv[2]
    routes["/v2/es/cards/me06-002"]["variants"] = {"normal": "UNTRUSTED-INPUT"}

def handler(request):
    payload = routes.get(request.url.path)
    if payload is None:
        return httpx.Response(404)
    return httpx.Response(200, content=json.dumps(payload).encode())

cli.source_client = lambda source: SourceClient(
    tcgdex_policy("card-market-tracker/test"),
    transport=httpx.MockTransport(handler),
    resolver=lambda host: ["104.18.0.10"],
    sleep=lambda s: None,
)
sys.exit(cli.main(sys.argv[2:]))
"""


def _run(args: list[str], data_dir: Path) -> subprocess.CompletedProcess[str]:
    clean = {k: v for k, v in os.environ.items() if not k.startswith("CMT_")}
    return subprocess.run(
        [sys.executable, *args],
        env={**clean, "CMT_DATA_DIR": str(data_dir), "CMT_SOURCES_FILE": str(SOURCES_FILE)},
        cwd=data_dir,
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )


def _import(data_dir: Path, *extra: str) -> subprocess.CompletedProcess[str]:
    driver = data_dir / "driver.py"
    driver.write_text(DRIVER, encoding="utf-8")
    args = [str(driver), str(FIXTURES), *extra, "catalog", "import", "--source", "tcgdex"]
    return _run([*args, "--set", "me06"], data_dir)


def test_cli_catalog_import_subprocess(tmp_path: Path) -> None:
    upgrade = _run(["-m", "card_market_tracker.cli", "db", "upgrade"], tmp_path)
    assert upgrade.returncode == 0, upgrade.stderr

    first = _import(tmp_path)
    assert first.returncode == 0, first.stderr
    summary = json.loads(first.stdout)
    assert (summary["status"], summary["sets"], summary["created"]) == ("ok", 1, 6)
    logs = [json.loads(line) for line in first.stderr.splitlines()]
    done = next(r for r in logs if r["event"] == "catalog.import.completed")
    assert done["counts"]["created"] == 6 and done["duration_seconds"] >= 0
    assert len({r["run_id"] for r in logs}) == 1

    second = _import(tmp_path)
    assert second.returncode == 0, second.stderr
    assert (json.loads(second.stdout)["created"], json.loads(second.stdout)["linked"]) == (0, 6)


def test_cli_catalog_import_needs_a_migrated_database(tmp_path: Path) -> None:
    result = _run(
        ["-m", "card_market_tracker.cli", "catalog", "import", "--source", "tcgdex"], tmp_path
    )
    assert result.returncode == 1
    failure = json.loads(result.stderr.splitlines()[-1])
    assert failure["event"] == "catalog.import.failed"
    assert failure["error_category"] == "STORAGE_ERROR"


def test_cli_catalog_import_invalid_payload_subprocess(tmp_path: Path) -> None:
    assert _run(["-m", "card_market_tracker.cli", "db", "upgrade"], tmp_path).returncode == 0
    result = _import(tmp_path, "--break-card")
    assert result.returncode == 1
    logs = [json.loads(line) for line in result.stderr.splitlines()]
    failure = next(r for r in logs if r["event"] == "catalog.import.failed")
    assert (failure["error_category"], failure["set_id"]) == ("INVALID_PAYLOAD", "me06")
    assert "UNTRUSTED-INPUT" not in result.stderr
    assert any(r["event"] == "catalog.import.stopped" for r in logs)
    assert result.stdout == ""


CURATED = Path(__file__).resolve().parents[2] / "data" / "catalog" / "sealed"


def _sealed(data_dir: Path, *extra: str) -> subprocess.CompletedProcess[str]:
    cli = ["-m", "card_market_tracker.cli", "catalog", "import", "--source", "curated-sealed"]
    return _run([*cli, *extra], data_dir)


def test_cli_curated_sealed_import_subprocess(tmp_path: Path) -> None:
    assert _run(["-m", "card_market_tracker.cli", "db", "upgrade"], tmp_path).returncode == 0
    shutil.copytree(CURATED, tmp_path / "catalog" / "sealed")
    result = _sealed(tmp_path)
    assert result.returncode == 0, result.stderr
    summary = json.loads(result.stdout)
    # No TCGdex sets in this database: every entry waits as a SET_NOT_FOUND candidate.
    assert (summary["source"], summary["created"]) == ("curated-sealed", 0)
    assert summary["candidates"] == summary["fetched"] >= 10


def test_cli_curated_sealed_without_files_fails(tmp_path: Path) -> None:
    assert _run(["-m", "card_market_tracker.cli", "db", "upgrade"], tmp_path).returncode == 0
    result = _sealed(tmp_path)
    assert result.returncode == 1
    failure = json.loads(result.stderr.splitlines()[-1])
    assert failure["error_category"] == "EMPTY_RESULT"


def test_cli_curated_sealed_rejects_set_option(tmp_path: Path) -> None:
    result = _sealed(tmp_path, "--set", "me01")
    assert result.returncode == 2
    assert "--set applies only to --source tcgdex" in result.stderr
