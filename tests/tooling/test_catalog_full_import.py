"""The full-import driver: resumable, records failures and keeps going (no network)."""

from __future__ import annotations

import json
import subprocess
from collections.abc import Sequence
from pathlib import Path

from catalog_full_import import full_import


class FakeCmt:
    def __init__(self, failing: set[str]) -> None:
        self.failing = failing
        self.calls: list[list[str]] = []

    def __call__(
        self, args: Sequence[str], env: dict[str, str]
    ) -> subprocess.CompletedProcess[str]:
        self.calls.append(list(args))
        assert env["CMT_DATA_DIR"]
        set_id = args[-1]
        code = 1 if set_id in self.failing else 0
        return subprocess.CompletedProcess(
            list(args), code, stdout='{"status": "ok"}\n', stderr='{"event": "x"}\n'
        )


def test_failures_are_recorded_and_the_run_goes_on(tmp_path: Path) -> None:
    cmt = FakeCmt({"b"})
    failed = full_import(tmp_path, ["a", "b", "c"], runner=cmt, echo=lambda _s: None)
    assert failed == 1
    assert cmt.calls[0] == ["db", "upgrade"]
    assert [c[-1] for c in cmt.calls[1:]] == ["a", "b", "c"]
    assert (tmp_path / "full-import-done.txt").read_text().split() == ["a", "c"]
    record = json.loads((tmp_path / "full-import-failed.jsonl").read_text())
    assert (record["set_id"], record["exit"]) == ("b", 1)


def test_a_second_run_resumes(tmp_path: Path) -> None:
    full_import(tmp_path, ["a", "b"], runner=FakeCmt({"b"}), echo=lambda _s: None)
    retry = FakeCmt(set())
    assert full_import(tmp_path, ["a", "b"], runner=retry, echo=lambda _s: None) == 0
    assert [c[-1] for c in retry.calls[1:]] == ["b"]
