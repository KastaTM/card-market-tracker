"""INC-02-04: `cmt catalog import --source tcgdex` on the adapter framework (AC-08, TD-010/013).

In-process CLI over a mock transport: health gates, the manual budget from the sources
file, retries, the SIGINT handler, and the set name kept from the first language.
"""

from __future__ import annotations

import itertools
import json
import logging
import signal
import threading
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import text

from card_market_tracker import cli
from card_market_tracker.infrastructure.db import migrate
from card_market_tracker.infrastructure.db.engine import create_db_engine, database_path
from card_market_tracker.infrastructure.db.source_health import SqlSourceHealthStore
from card_market_tracker.infrastructure.http import SourceClient
from card_market_tracker.infrastructure.sources.framework import stop_on_signals
from card_market_tracker.infrastructure.sources.health import (
    DisabledReason,
    HealthState,
    SourceHealth,
)
from card_market_tracker.infrastructure.sources.tcgdex.importer import tcgdex_policy

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "catalog" / "tcgdex"
IMPORT = ["catalog", "import", "--source", "tcgdex", "--set", "me06"]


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


def health(data: Path) -> SourceHealth:
    engine = create_db_engine(database_path(data))
    try:
        return SqlSourceHealthStore(engine).get("tcgdex")
    finally:
        engine.dispose()


def save_health(data: Path, change: Callable[[SourceHealth], SourceHealth]) -> None:
    engine = create_db_engine(database_path(data))
    try:
        store = SqlSourceHealthStore(engine)
        store.save(replace(change(store.get("tcgdex")), updated_at=datetime.now(UTC)))
    finally:
        engine.dispose()


def query(data: Path, sql: str) -> list[Any]:
    engine = create_db_engine(database_path(data))
    try:
        with engine.connect() as conn:
            return list(conn.execute(text(sql)).all())
    finally:
        engine.dispose()


def events(caplog: pytest.LogCaptureFixture, name: str) -> list[dict[str, Any]]:
    return [vars(r) for r in caplog.records if r.getMessage() == name]


def test_import_runs_on_the_framework_and_records_health(
    data_dir: Path,
    fake: FakeTcgdex,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO)
    assert cli.main(IMPORT) == cli.EXIT_OK
    summary = json.loads(capsys.readouterr().out)
    assert (summary["status"], summary["sets"], summary["created"]) == ("ok", 1, 6)
    state = health(data_dir)
    assert state.state is HealthState.HEALTHY
    assert state.last_success_at is not None and state.last_started_at is not None
    (completed,) = events(caplog, "collector.run.completed")
    assert (completed["source"], completed["outcome"]) == ("tcgdex", "SUCCEEDED")
    assert completed["counts"]["created"] == 6  # nested: `created` is a LogRecord attribute
    assert events(caplog, "catalog.import.completed")  # the P01 event stays


def test_disabled_source_makes_no_request(
    data_dir: Path, fake: FakeTcgdex, caplog: pytest.LogCaptureFixture
) -> None:
    save_health(
        data_dir,
        lambda h: replace(h, state=HealthState.DISABLED, disabled_reason=DisabledReason.OWNER),
    )
    caplog.set_level(logging.INFO)
    assert cli.main(IMPORT) == cli.EXIT_UNHEALTHY
    assert fake.requests == []
    (failed,) = events(caplog, "catalog.import.failed")
    assert failed["outcome"] == "SKIPPED_DISABLED"
    assert "cmt sources enable tcgdex" in failed["hint"]
    assert health(data_dir).state is HealthState.DISABLED


def test_deferred_source_exits_1_rate_limited_without_request(
    data_dir: Path, fake: FakeTcgdex, caplog: pytest.LogCaptureFixture
) -> None:
    later = datetime.now(UTC) + timedelta(hours=1)
    save_health(data_dir, lambda h: replace(h, next_allowed_at=later))
    caplog.set_level(logging.INFO)
    assert cli.main(IMPORT) == cli.EXIT_UNHEALTHY
    assert fake.requests == []
    (failed,) = events(caplog, "catalog.import.failed")
    assert (failed["outcome"], failed["error_category"]) == ("FAILED", "RATE_LIMITED")
    assert health(data_dir).next_allowed_at == later


@pytest.mark.parametrize(
    "content",
    [
        "not toml [",
        "[sources.other.budgets.manual]\nmax_requests = 1\nmax_duration_seconds = 1\n"
        "[sources.other.budgets.scheduled]\nmax_requests = 1\nmax_duration_seconds = 1\n",
    ],
    ids=["invalid-file", "no-tcgdex-table"],
)
def test_bad_sources_file_exits_2_before_any_request(
    data_dir: Path,
    fake: FakeTcgdex,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    content: str,
) -> None:
    write_config(tmp_path, monkeypatch, content)
    caplog.set_level(logging.INFO)
    assert cli.main(IMPORT) == cli.EXIT_CONFIG
    assert fake.requests == []
    (invalid,) = events(caplog, "config.invalid")
    assert invalid["error_category"] == "CONFIG_ERROR"


def test_missing_sources_file_exits_2(
    data_dir: Path, fake: FakeTcgdex, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CMT_SOURCES_FILE", str(tmp_path / "absent.toml"))
    assert cli.main(IMPORT) == cli.EXIT_CONFIG
    assert fake.requests == []


def test_manual_budget_from_the_sources_file_caps_the_run(
    data_dir: Path,
    fake: FakeTcgdex,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    write_config(tmp_path, monkeypatch, _config(max_requests=3))
    caplog.set_level(logging.INFO)
    assert cli.main(IMPORT) == cli.EXIT_UNHEALTHY
    assert len(fake.requests) == 3
    (failed,) = events(caplog, "catalog.import.failed")
    assert failed["error_category"] == "BUDGET_EXCEEDED"
    assert query(data_dir, "SELECT count(*) FROM product")[0][0] == 0  # the set rolled back
    assert health(data_dir).last_failure_category == "BUDGET_EXCEEDED"


def test_server_error_is_retried_with_backoff(
    data_dir: Path, fake: FakeTcgdex, capsys: pytest.CaptureFixture[str]
) -> None:
    path = "/v2/es/sets/me06"
    detail = fake.payload(path)
    fake.put(path, {"error": "busy"}, status=503, headers={"Retry-After": "0"})

    def recover(requested: str) -> None:
        if requested == path:
            fake.put(path, detail)

    fake.on_request = recover  # runs after the 503 was served: the retry gets the detail
    assert cli.main(IMPORT) == cli.EXIT_OK
    assert fake.requests.count(path) == 2
    assert json.loads(capsys.readouterr().out)["created"] == 6


@pytest.mark.parametrize("number", [signal.SIGINT, signal.SIGTERM], ids=["SIGINT", "SIGTERM"])
def test_signal_aborts_the_run_and_restores_the_handler(
    data_dir: Path, fake: FakeTcgdex, caplog: pytest.LogCaptureFixture, number: signal.Signals
) -> None:
    before = signal.getsignal(number)

    def interrupt(requested: str) -> None:
        if requested.startswith("/v2/en/cards/"):
            fake.on_request = lambda _path: None
            signal.raise_signal(number)

    fake.on_request = interrupt
    caplog.set_level(logging.INFO)
    assert cli.main(IMPORT) == cli.EXIT_UNHEALTHY
    assert events(caplog, "collector.run.aborted")
    (failed,) = events(caplog, "catalog.import.failed")
    assert failed["outcome"] == "ABORTED_SHUTDOWN"
    assert query(data_dir, "SELECT count(*) FROM product")[0][0] == 0
    assert health(data_dir).last_finished_at is not None
    assert signal.getsignal(number) is before


def test_failed_set_logs_its_id_and_the_cause(
    data_dir: Path,
    fake: FakeTcgdex,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    card_path = next(p for p in fake.routes if p.startswith("/v2/es/cards/"))
    fake.put(card_path, {**fake.payload(card_path), "variants": {"normal": "UNTRUSTED-INPUT"}})
    caplog.set_level(logging.INFO)
    assert cli.main(IMPORT) == cli.EXIT_UNHEALTHY
    (failed,) = events(caplog, "catalog.import.failed")
    assert (failed["error_category"], failed["set_id"]) == ("INVALID_PAYLOAD", "me06")
    assert failed["error"] not in ("", "me06")  # the contract error, not the unit name
    assert "UNTRUSTED-INPUT" not in failed["error"]
    assert capsys.readouterr().out == ""
    assert health(data_dir).last_failure_category == "INVALID_PAYLOAD"


def test_es_only_set_takes_the_en_name_once_en_appears(
    data_dir: Path, fake: FakeTcgdex, capsys: pytest.CaptureFixture[str]
) -> None:
    """Owner rule (2026-12-12): the first language present in a run, `en` else `es`,
    names the set."""
    en_detail = fake.payload("/v2/en/sets/me06")
    del fake.routes["/v2/en/sets/me06"]
    assert cli.main(IMPORT) == cli.EXIT_OK
    es_name = fake.payload("/v2/es/sets/me06")["name"]
    assert query(data_dir, "SELECT name FROM card_set WHERE code = 'me06'") == [(es_name,)]

    fake.put("/v2/en/sets/me06", en_detail)
    assert cli.main(IMPORT) == cli.EXIT_OK
    assert query(data_dir, "SELECT name FROM card_set WHERE code = 'me06'") == [
        (en_detail["name"],)
    ]


def test_rerun_keeps_the_first_language_set_name_and_updates_renamed_cards(
    data_dir: Path, fake: FakeTcgdex, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(IMPORT) == cli.EXIT_OK
    en_name = fake.payload("/v2/en/sets/me06")["name"]
    sets = query(data_dir, "SELECT name, updated_at FROM card_set WHERE code = 'me06'")
    assert [name for name, _ in sets] == [en_name]

    card_path = next(p for p in fake.routes if p.startswith("/v2/en/cards/"))
    card = fake.payload(card_path)
    fake.put(card_path, {**card, "name": "Corrected name"})
    assert cli.main(IMPORT) == cli.EXIT_OK
    assert json.loads(capsys.readouterr().out.splitlines()[-1])["created"] == 0

    assert query(data_dir, "SELECT name, updated_at FROM card_set WHERE code = 'me06'") == sets
    renamed = query(
        data_dir,
        "SELECT updated_at > first_seen_at FROM product WHERE name = 'Corrected name'",
    )
    assert renamed == [(1,)]
    unchanged = query(data_dir, "SELECT count(*) FROM product WHERE updated_at > first_seen_at")
    assert unchanged[0][0] == 1  # only the renamed card moved


def test_migration_0005_backfills_and_downgrades(tmp_path: Path) -> None:
    engine = create_db_engine(tmp_path / "cmt.sqlite3")
    try:
        migrate.upgrade(engine, "0004")
        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO card_set (game_id, print_line, code, name, first_seen_at,"
                    " first_seen_source) SELECT id, 'INTERNATIONAL', 'me06', 'Set',"
                    " '2026-12-01T00:00:00.000000Z', 'tcgdex' FROM game WHERE code = 'pokemon'"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO product (kind, set_id, language, name, first_seen_at,"
                    " first_seen_source, number, printed_number, variant) SELECT 'SINGLE', id,"
                    " 'en', 'Card', '2026-12-02T00:00:00.000000Z', 'tcgdex', '1', '001',"
                    " 'NORMAL' FROM card_set WHERE code = 'me06'"
                )
            )
        migrate.upgrade(engine)
        with engine.connect() as conn:
            for table in ("card_set", "product"):
                rows = conn.execute(text(f"SELECT updated_at = first_seen_at FROM {table}")).all()
                assert rows and all(row == (1,) for row in rows), table
        migrate.downgrade(engine, "0004")
        with engine.connect() as conn:
            for table in ("card_set", "product"):
                columns = {row[1] for row in conn.execute(text(f"PRAGMA table_info({table})"))}
                assert "updated_at" not in columns
    finally:
        engine.dispose()


def test_stop_on_signals_outside_the_main_thread_installs_nothing() -> None:
    before = signal.getsignal(signal.SIGINT)
    seen: list[object] = []

    def body() -> None:
        with stop_on_signals(threading.Event()):
            seen.append(signal.getsignal(signal.SIGINT))

    worker = threading.Thread(target=body)
    worker.start()
    worker.join()
    assert seen == [before]
