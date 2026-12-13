"""Shared TCGdex fixtures for the integration tests: a fake TCGdex behind a mock
transport (`fake`) and a migrated data dir with a sources file (`data_dir`)."""

from __future__ import annotations

import itertools
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest

from card_market_tracker import cli
from card_market_tracker.infrastructure.db import migrate
from card_market_tracker.infrastructure.db.engine import create_db_engine, database_path
from card_market_tracker.infrastructure.http import SourceClient
from card_market_tracker.infrastructure.sources.tcgdex.importer import tcgdex_policy

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "catalog" / "tcgdex"


def _config(max_requests: int = 50000) -> str:
    return f"""
[sources.tcgdex.budgets.scheduled]
max_requests = 2000
max_duration_seconds = 2700
[sources.tcgdex.budgets.manual]
max_requests = {max_requests}
max_duration_seconds = 50400
"""


class FakeTcgdex:
    """Set me06 in en and es from the contract fixtures; one printing per card."""

    def __init__(self) -> None:
        self.routes: dict[str, tuple[int, dict[str, str], bytes]] = {}
        self.requests: list[str] = []
        self.on_request: Callable[[str], None] = lambda _path: None
        for lang in ("en", "es"):
            detail = json.loads((FIXTURES / f"set-me06-{lang}.json").read_text(encoding="utf-8"))
            detail["cardCount"]["total"] = len(detail["cards"])
            self.put(f"/v2/{lang}/sets/me06", detail)
            for card in detail["cards"]:
                self.put(
                    f"/v2/{lang}/cards/{card['id']}",
                    {
                        "id": card["id"],
                        "localId": card["localId"],
                        "name": card["name"],
                        "set": {"id": "me06", "name": detail["name"]},
                        "variants": {"normal": True},
                    },
                )

    def put(
        self, path: str, payload: Any, status: int = 200, headers: dict[str, str] | None = None
    ) -> None:
        self.routes[path] = (status, headers or {}, json.dumps(payload).encode())

    def payload(self, path: str) -> Any:
        return json.loads(self.routes[path][2])

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        self.requests.append(path)
        status, headers, body = self.routes.get(path, (404, {}, b'{"error": "not found"}'))
        self.on_request(path)
        return httpx.Response(status, headers=headers, content=body)


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> FakeTcgdex:
    fake = FakeTcgdex()
    ticks = itertools.count()  # 1 s per reading: the 1 req/s limiter does not wait

    def client(_source: str) -> SourceClient:
        return SourceClient(
            tcgdex_policy("card-market-tracker/test"),
            transport=httpx.MockTransport(fake.handler),
            resolver=lambda _host: ["104.18.0.10"],
            clock=lambda: float(next(ticks)),
            sleep=lambda _s: None,
        )

    monkeypatch.setattr(cli, "source_client", client)
    return fake


@pytest.fixture
def data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    data = tmp_path / "data"
    data.mkdir()
    monkeypatch.setenv("CMT_DATA_DIR", str(data))
    write_config(tmp_path, monkeypatch, _config())
    engine = create_db_engine(database_path(data))
    migrate.upgrade(engine)
    engine.dispose()
    return data


def write_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, content: str) -> None:
    config = tmp_path / "sources.toml"
    config.write_text(content, encoding="utf-8")
    monkeypatch.setenv("CMT_SOURCES_FILE", str(config))
