"""Shared fixtures: isolate every test from the developer's environment and .env."""

from __future__ import annotations

import logging
import os
import socket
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


class NetworkAccessError(RuntimeError):
    """A test tried to reach the network (contract AC-12: tests never do)."""


def _refuse(*_args: object, **_kwargs: object) -> None:
    raise NetworkAccessError("network access is not allowed in tests")


@pytest.fixture(autouse=True)
def _no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(socket, "getaddrinfo", _refuse)
    monkeypatch.setattr(socket, "create_connection", _refuse)
    monkeypatch.setattr(socket.socket, "connect", _refuse)
    monkeypatch.setattr(socket.socket, "connect_ex", _refuse)
