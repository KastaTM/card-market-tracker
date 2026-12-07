"""Shared fixtures: isolate every test from the developer's environment and .env."""

from __future__ import annotations

import logging
import os
from collections.abc import Iterator
from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def _isolated_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[None]:
    for key in list(os.environ):
        if key.startswith("CMT_"):
            monkeypatch.delenv(key)
    monkeypatch.chdir(tmp_path)  # no .env file is ever picked up from the repo
    yield
    root = logging.getLogger()  # drop handlers bound to closed capture streams
    for handler in [h for h in root.handlers if getattr(h, "_cmt_json_handler", False)]:
        root.removeHandler(handler)
    root.setLevel(logging.WARNING)
