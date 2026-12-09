"""Full TCGdex catalog import into `<repo>/data/` (Owner request, 2026-12-09).

Runs `cmt db upgrade`, then `cmt catalog import --source tcgdex --set <id>` once
per set of the `en` and `es` set lists. One process per set, so a failing set is
recorded and the run goes on. Resumable: finished sets are listed in
`data/full-import-done.txt` and skipped next time.

    uv run python scripts/catalog_full_import.py           # run or resume
    uv run python scripts/catalog_full_import.py --list    # count the sets only

Files in `data/` (ignored by git): `cmt.sqlite3`, `full-import-done.txt`,
`full-import-failed.jsonl`, `full-import.log.jsonl` (every CLI log line) and
`full-import-progress.txt` (last progress line).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path

DATA = Path(__file__).resolve().parents[1] / "data"
USER_AGENT = "card-market-tracker (personal catalog sync)"

Runner = Callable[[Sequence[str], dict[str, str]], subprocess.CompletedProcess[str]]


def list_set_ids() -> list[str]:
    from card_market_tracker.infrastructure.http import SourceClient
    from card_market_tracker.infrastructure.sources.tcgdex.contract import parse_set_list
    from card_market_tracker.infrastructure.sources.tcgdex.importer import (
        LANGUAGES,
        tcgdex_policy,
    )

    ids: list[str] = []
    with SourceClient(tcgdex_policy(USER_AGENT)) as client:
        for language in LANGUAGES:
            for summary in parse_set_list(client.get(f"/{language}/sets")):
                if summary.id not in ids:
                    ids.append(summary.id)
    return ids


def run_cmt(args: Sequence[str], env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "card_market_tracker.cli", *args],
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )


def full_import(
    data: Path,
    ids: Sequence[str],
    runner: Runner = run_cmt,
    clock: Callable[[], float] = time.monotonic,
    echo: Callable[[str], None] = print,
) -> int:
    """Import every set not yet done; returns the number of failed sets."""
    data.mkdir(exist_ok=True)
    env = {**os.environ, "CMT_DATA_DIR": str(data)}
    upgrade = runner(["db", "upgrade"], env)
    if upgrade.returncode != 0:
        echo(f"db upgrade failed: {upgrade.stderr.strip()}")
        return len(ids)
    done_file = data / "full-import-done.txt"
    done = set(done_file.read_text(encoding="utf-8").split()) if done_file.exists() else set()
    todo = [i for i in ids if i not in done]
    echo(f"{len(ids)} sets, {len(ids) - len(todo)} already done, {len(todo)} to import")
    failures = 0
    started = clock()
    for n, set_id in enumerate(todo, 1):
        result = runner(["catalog", "import", "--source", "tcgdex", "--set", set_id], env)
        with (data / "full-import.log.jsonl").open("a", encoding="utf-8") as log:
            log.write(result.stderr)
        if result.returncode == 0:
            with done_file.open("a", encoding="utf-8") as out:
                out.write(set_id + "\n")
            outcome = result.stdout.strip()
        else:
            failures += 1
            last = (result.stderr.strip().splitlines() or [""])[-1]
            record = {
                "set_id": set_id,
                "exit": result.returncode,
                "last_log": last,
                "at": datetime.now(UTC).isoformat(),
            }
            with (data / "full-import-failed.jsonl").open("a", encoding="utf-8") as out:
                out.write(json.dumps(record, ensure_ascii=False) + "\n")
            outcome = f"FAILED (exit {result.returncode})"
        hours = (clock() - started) / 3600
        line = f"[{n}/{len(todo)}] {set_id}: {outcome} | {hours:.2f} h, {failures} failed"
        echo(line)
        (data / "full-import-progress.txt").write_text(line + "\n", encoding="utf-8")
    echo(f"finished: {len(todo) - failures} ok, {failures} failed")
    return failures


def main(argv: Sequence[str]) -> int:
    ids = list_set_ids()
    if "--list" in argv:
        print(f"{len(ids)} sets")
        return 0
    return 1 if full_import(DATA, ids, echo=lambda s: print(s, flush=True)) else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
