"""P02 AC-10 and P03 AC-05: `cmt market fetch --source tcgdex-market` over a mock transport.

Written from the contracts (`market-tcgdex-market-v1`, ADR-0008 §2 to §6, ADR-0010 §8.4)
and the Owner's mapping decisions of 2026-12-14, not from the adapter. No network: the
`fake` fixture serves set me06; the pricing block is grafted from
`tests/fixtures/market/tcgdex-market/`. Stored prices are read back through the
observation repository (`history`, `prices_of`) or as raw rows (`dump`, `owners`).
"""

from __future__ import annotations

import json
import logging
import sqlite3
from collections.abc import Mapping
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from functools import partial
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

from card_market_tracker import cli
from card_market_tracker.catalog.entities import SealedProduct
from card_market_tracker.catalog.enums import Language, SealedProductType
from card_market_tracker.infrastructure.db.engine import create_db_engine, database_path
from card_market_tracker.infrastructure.db.observations import SqlObservationRepository
from card_market_tracker.infrastructure.db.unit_of_work import SqlUnitOfWork
from card_market_tracker.infrastructure.logging import JsonFormatter
from card_market_tracker.infrastructure.metrics import CATALOG, Counter
from card_market_tracker.infrastructure.sources.tcgdex.market import TcgdexMarketAdapter
from card_market_tracker.observations.market import MarketObservation
from card_market_tracker.observations.prices import PriceType, VatBasis
from card_market_tracker.observations.store import (
    SeriesKey,
    SeriesOwner,
    StoredObservation,
    StoreOutcome,
)
from tests.integration.conftest import FakeTcgdex, _config, write_config

MARKET_FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "market" / "tcgdex-market"
SOURCE = "tcgdex-market"
FETCH = ["market", "fetch", "--source", SOURCE, "--set", "me06"]
IMPORT = ["catalog", "import", "--source", "tcgdex", "--set", "me06"]
OBSERVED_AT = datetime(2026, 12, 14, 12, 29, 57, 818000, tzinfo=UTC)
DAY, NEXT_DAY = "2026-12-14", "2026-12-15"  # the fixture's day and the one after
SAME_DAY_UPDATE, NEXT_UPDATE = "2026-12-14T18:00:00.000Z", "2026-12-15T12:30:00.000Z"
LOW = SeriesKey(SOURCE, PriceType.MARKETPLACE_LOWEST, None)
TREND = SeriesKey(SOURCE, PriceType.MARKETPLACE_TREND, None)
AVG, AVG1, AVG7, AVG30 = (
    SeriesKey(SOURCE, PriceType.MARKETPLACE_AVG_SOLD, window) for window in (None, 1, 7, 30)
)
# What `card-sv03.5-001-en.json` prices: 6 values for the card, 6 for its foil printing.
BASE = {LOW: "0.02", TREND: "0.16", AVG: "0.17", AVG1: "0.18", AVG7: "0.13", AVG30: "0.15"}
FOIL = {LOW: "0.04", TREND: "0.43", AVG: "0.40", AVG1: "0.18", AVG7: "0.43", AVG30: "0.39"}
BOTH_PRINTINGS = {"normal": True, "reverse": True}
Prices = dict[SeriesKey, list[tuple[str, Decimal]]]  # (day, amount), oldest first
MARKET_BUDGETS = """
[sources.tcgdex-market.budgets.scheduled]
max_requests = 500
max_duration_seconds = 900
[sources.tcgdex-market.budgets.manual]
max_requests = 5000
max_duration_seconds = 3600
"""


@pytest.fixture(autouse=True)
def market_config(
    data_dir: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:  # the sources file gains the market source's budgets
    write_config(tmp_path, monkeypatch, _config() + MARKET_BUDGETS)


@pytest.fixture
def adapters(monkeypatch: pytest.MonkeyPatch) -> list[TcgdexMarketAdapter]:
    """Every adapter the CLI builds, so a test can read its counts."""
    built: list[TcgdexMarketAdapter] = []

    class Spy(TcgdexMarketAdapter):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, **kwargs)
            built.append(self)

    monkeypatch.setattr(cli, "TcgdexMarketAdapter", Spy)
    return built


def _fixture(name: str) -> dict[str, Any]:
    loaded = json.loads((MARKET_FIXTURES / name).read_text(encoding="utf-8"))
    assert isinstance(loaded, dict)
    return loaded


def block(updated: str | None = None, **prices: float | None) -> dict[str, Any]:
    """The valid fixture's `pricing`, with another `updated` or other prices. The keyword
    `low_holo` is the field `low-holo`."""
    pricing: dict[str, Any] = _fixture("card-sv03.5-001-en.json")["pricing"]
    if updated is not None:
        pricing["cardmarket"]["updated"] = updated
    for name, value in prices.items():
        field = name.replace("_", "-")
        assert field in pricing["cardmarket"]
        pricing["cardmarket"][field] = value
    return pricing


def price_card(
    fake: FakeTcgdex,
    card_id: str = "me06-001",
    fixture: str = "card-sv03.5-001-en.json",
    variants: dict[str, bool] | None = None,
    pricing: Any = ...,
) -> None:
    """Graft a fixture's `pricing` block (and optionally variants) onto the fake's card."""
    grafted = _fixture(fixture)["pricing"] if pricing is ... else pricing
    for lang in ("en", "es"):
        path = f"/v2/{lang}/cards/{card_id}"
        payload = fake.payload(path)
        payload["pricing"] = grafted
        if variants is not None:
            payload["variants"] = variants
        fake.put(path, payload)


def sql(data: Path, statement: str) -> list[Any]:
    engine = create_db_engine(database_path(data))
    try:
        with engine.begin() as conn:
            result = conn.execute(text(statement))
            return list(result.all()) if result.returns_rows else []
    finally:
        engine.dispose()


def candidates(data: Path) -> list[Any]:
    return sql(
        data,
        "SELECT external_id, reason, status, linked_product_id FROM candidate_product "
        "WHERE source = 'tcgdex-market' ORDER BY external_id",
    )


def product_id(data: Path, external_id: str) -> int:
    (row,) = sql(
        data,
        f"SELECT product_id FROM external_id_mapping WHERE source = 'tcgdex' "
        f"AND external_id = '{external_id}'",
    )
    return int(row[0])


def events(caplog: pytest.LogCaptureFixture, name: str) -> list[dict[str, Any]]:
    return [vars(r) for r in caplog.records if r.getMessage() == name]


def failures(caplog: pytest.LogCaptureFixture) -> list[tuple[str, str]]:
    """The failed units of a run, as (unit, error category)."""
    failed = events(caplog, "collector.unit.failed")
    return [(record["unit"], record["error_category"]) for record in failed]


def metric(name: str) -> float:
    counter = CATALOG[name]
    assert isinstance(counter, Counter)
    return counter.value(source=SOURCE)


def outcomes(adapters: list[TcgdexMarketAdapter]) -> tuple[int, int, int]:
    """Stored, unchanged and conflicting prices of the last run."""
    counts = adapters[-1].counts
    return counts.stored, counts.unchanged, counts.conflicting


def product(data: Path, language: str, card_id: str = "me06-001", flag: str = "normal") -> int:
    return product_id(data, f"card:{card_id}:{language}:{flag}")


def candidate_id(data: Path, external_id: str) -> int:
    (row,) = sql(data, f"SELECT id FROM candidate_product WHERE external_id = '{external_id}'")
    return int(row[0])


def history(data: Path, owner: SeriesOwner) -> dict[SeriesKey, list[StoredObservation]]:
    """What the observation repository returns for an owner, for every key with a price."""
    first, last = date(2026, 1, 1), date(2026, 12, 31)
    engine = create_db_engine(database_path(data))
    try:
        with SqlUnitOfWork(engine).transaction() as repos:
            found = {key: repos.observations.history(owner, key, first, last) for key in BASE}
    finally:
        engine.dispose()
    return {key: rows for key, rows in found.items() if rows}


def prices_of(data: Path, *, product: int | None = None, candidate: int | None = None) -> Prices:
    owner = SeriesOwner(product_id=product, candidate_id=candidate)
    return {
        key: [(row.day.isoformat(), row.money.amount) for row in rows]
        for key, rows in history(data, owner).items()
    }


def expected(prices: Mapping[SeriesKey, str], *days: str) -> Prices:
    """The same prices on each of the days."""
    return {key: [(day, Decimal(amount)) for day in days] for key, amount in prices.items()}


def dump(data: Path) -> tuple[list[Any], list[Any]]:
    """Every stored series and snapshot, every column: equal dumps mean nothing changed."""
    return (
        sql(data, "SELECT * FROM market_series ORDER BY id"),
        sql(data, "SELECT * FROM market_snapshot ORDER BY series_id, day"),
    )


def owners(data: Path) -> dict[tuple[int | None, int | None], int]:
    """Stored rows per (product, candidate), read without the repository."""
    found = sql(
        data,
        "SELECT s.product_id, s.candidate_id, count(*) FROM market_snapshot p "
        "JOIN market_series s ON s.id = p.series_id GROUP BY 1, 2",
    )
    return {(row[0], row[1]): row[2] for row in found}


def break_series(data: Path, change: str, owner: str) -> None:
    """Give an owner's 30-day average series other terms than the source's, so its next
    price does not fit. No code path does this."""
    where = f"{owner} AND price_type = 'MARKETPLACE_AVG_SOLD' AND window_days = 30"
    assert sql(data, f"SELECT count(*) FROM market_series WHERE {where}") == [(1,)]
    sql(data, f"UPDATE market_series SET {change} WHERE {where}")


def remap(data: Path, external_id: str, target: int) -> None:
    """A wrong catalog mapping: the external ID names another product."""
    sql(
        data,
        f"UPDATE external_id_mapping SET product_id = {target} "
        f"WHERE source = 'tcgdex' AND external_id = '{external_id}'",
    )
    assert product_id(data, external_id) == target


def fetch_at(monkeypatch: pytest.MonkeyPatch, moment: datetime) -> None:
    """The adapters the CLI builds from here on read this time."""
    fixed = partial(TcgdexMarketAdapter, clock=lambda: moment)
    monkeypatch.setattr(cli, "TcgdexMarketAdapter", fixed)


def test_market_record_normalizes_to_observation(data_dir: Path, fake: FakeTcgdex) -> None:
    price_card(fake, variants=BOTH_PRINTINGS)
    assert cli.main(IMPORT) == cli.EXIT_OK
    before = datetime.now(UTC)
    assert cli.main(FETCH) == cli.EXIT_OK
    after = datetime.now(UTC)
    base = {product(data_dir, lang, flag="normal") for lang in ("en", "es")}
    foil = {product(data_dir, lang, flag="reverse") for lang in ("en", "es")}
    assert len(base | foil) == 4  # option A: every language's canonical product

    # 6 base + 6 foil prices, each read for the en and the es product; no candidates.
    for single, prices in [(p, BASE) for p in base] + [(p, FOIL) for p in foil]:
        assert prices_of(data_dir, product=single) == expected(prices, DAY)
        for key, rows in history(data_dir, SeriesOwner(product_id=single)).items():
            (row,) = rows
            assert row.key == key and row.key.source == SOURCE and row.language_agnostic
            assert row.owner.candidate_id is None and row.owner.product_id is not None
            assert isinstance(row.money.amount, Decimal) and row.money.currency == "EUR"
            assert row.vat is VatBasis.UNKNOWN
            assert row.observed_at == OBSERVED_AT
            assert row.observed_at.utcoffset() == timedelta(0)
            assert row.fetched_at.utcoffset() == timedelta(0)
            assert before <= row.fetched_at <= after
    assert candidates(data_dir) == []
    assert sql(
        data_dir, "SELECT count(*) FROM external_id_mapping WHERE source = 'tcgdex-market'"
    ) == [(0,)]


def test_unmapped_market_product_becomes_candidate(data_dir: Path, fake: FakeTcgdex) -> None:
    # 1. the catalog never imported the set: SET_NOT_FOUND, the prices name the candidate
    price_card(fake)
    assert cli.main(FETCH) == cli.EXIT_OK
    ((_, reason, status, linked),) = [
        row for row in candidates(data_dir) if row[0] == "card:me06-001:base"
    ]
    assert (reason, status, linked) == ("SET_NOT_FOUND", "OPEN", None)
    base, foil = (candidate_id(data_dir, f"card:me06-001:{name}") for name in ("base", "foil"))
    assert owners(data_dir) == {(None, base): 6, (None, foil): 6}
    for candidate, prices in ((base, BASE), (foil, FOIL)):
        assert prices_of(data_dir, candidate=candidate) == expected(prices, DAY)
        for (row,) in history(data_dir, SeriesOwner(candidate_id=candidate)).values():
            assert row.key.source == SOURCE and row.observed_at == OBSERVED_AT
            assert isinstance(row.money.amount, Decimal) and row.money.currency == "EUR"
            assert row.language_agnostic

    def reset() -> None:  # no code path deletes them: only to start the next case clean
        for table in ("market_snapshot", "market_series", "candidate_product"):
            sql(data_dir, f"DELETE FROM {table}")

    # 2. the set is in the catalog but the card's mapping is gone: NO_MATCH
    assert cli.main(IMPORT) == cli.EXIT_OK
    sql(data_dir, "DELETE FROM external_id_mapping WHERE external_id LIKE 'card:me06-001:%'")
    reset()
    assert cli.main(FETCH) == cli.EXIT_OK
    assert ("card:me06-001:base", "NO_MATCH") in [(r[0], r[1]) for r in candidates(data_dir)]
    assert owners(data_dir)[(None, candidate_id(data_dir, "card:me06-001:base"))] == 6

    # 3. two base flags set: the printing cannot be chosen, AMBIGUOUS
    reset()
    price_card(fake, variants={"normal": True, "holo": True})
    assert cli.main(FETCH) == cli.EXIT_OK
    assert ("card:me06-001:base", "AMBIGUOUS") in [(r[0], r[1]) for r in candidates(data_dir)]
    stored = owners(data_dir)
    assert sum(stored.values()) == 12 and all(single is None for single, _ in stored)


def test_foil_without_reverse_variant_is_a_candidate(data_dir: Path, fake: FakeTcgdex) -> None:
    price_card(fake)  # the card is flagged normal only, but the block prices a foil printing
    assert cli.main(IMPORT) == cli.EXIT_OK
    assert cli.main(FETCH) == cli.EXIT_OK
    assert [(r[0], r[1]) for r in candidates(data_dir)] == [
        ("card:me06-001:foil", "INCOMPLETE_KEY")
    ]
    foil = candidate_id(data_dir, "card:me06-001:foil")
    assert owners(data_dir) == {(product(data_dir, "en"), None): 6, (None, foil): 6}
    for language in ("en", "es"):  # the base price, read for both products
        single = product(data_dir, language)
        assert prices_of(data_dir, product=single) == expected(BASE, DAY)
    assert prices_of(data_dir, candidate=foil) == expected(FOIL, DAY)


def test_market_fetch_empty_fails(
    data_dir: Path, fake: FakeTcgdex, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)
    assert cli.main(IMPORT) == cli.EXIT_OK
    assert cli.main(FETCH) != cli.EXIT_OK  # no card carries a pricing block
    price_card(fake, fixture="all-null-prices.json")  # a block, but every price null
    price_card(fake, "me06-002", pricing=_fixture("no-cardmarket.json").get("pricing", {}))
    caplog.clear()
    assert cli.main(FETCH) != cli.EXIT_OK
    (failed,) = events(caplog, "collector.run.failed")
    assert failed["error_category"] == "EMPTY_RESULT"
    assert candidates(data_dir) == []


def test_market_fetch_is_idempotent(data_dir: Path, fake: FakeTcgdex) -> None:
    price_card(fake, variants=BOTH_PRINTINGS)
    assert cli.main(FETCH) == cli.EXIT_OK
    first, stored = candidates(data_dir), dump(data_dir)
    assert [row[0] for row in first] == ["card:me06-001:base", "card:me06-001:foil"]
    assert len(stored[1]) == 12
    assert cli.main(FETCH) == cli.EXIT_OK
    assert candidates(data_dir) == first  # no duplicates
    assert dump(data_dir) == stored
    mappings = "SELECT count(*) FROM external_id_mapping WHERE source = 'tcgdex-market'"
    assert sql(data_dir, mappings) == [(0,)]

    # A later catalog import links the printings; the next fetch marks the candidates LINKED.
    assert cli.main(IMPORT) == cli.EXIT_OK
    price_card(fake, pricing=block(NEXT_UPDATE))
    assert cli.main(FETCH) == cli.EXIT_OK
    after = candidates(data_dir)
    assert [(r[0], r[2]) for r in after] == [
        ("card:me06-001:base", "LINKED"),
        ("card:me06-001:foil", "LINKED"),
    ]
    assert all(row[3] is not None for row in after)
    assert sql(data_dir, mappings) == [(0,)]
    en = {product(data_dir, "en", flag=flag) for flag in BOTH_PRINTINGS}
    linked_run = {owner: rows for owner, rows in owners(data_dir).items() if owner[1] is None}
    assert linked_run == {(single, None): 6 for single in en}  # its prices: no candidate's
    both_days = dump(data_dir)
    assert len(both_days[1]) == 24
    assert cli.main(FETCH) == cli.EXIT_OK  # and a further run adds nothing
    assert candidates(data_dir) == after
    assert dump(data_dir) == both_days


def test_logs_carry_run_id_counts_and_metric(
    data_dir: Path,
    fake: FakeTcgdex,
    caplog: pytest.LogCaptureFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    price_card(fake, variants=BOTH_PRINTINGS)
    assert cli.main(IMPORT) == cli.EXIT_OK
    capsys.readouterr()
    caplog.set_level(logging.INFO)
    caplog.clear()
    before = metric("products_processed_total")
    assert cli.main(FETCH) == cli.EXIT_OK
    started = events(caplog, "collector.run.started")[-1]
    (completed,) = events(caplog, "collector.run.completed")
    assert completed["run_id"] and completed["run_id"] == started["run_id"]
    assert (completed["source"], completed["outcome"]) == (SOURCE, "SUCCEEDED")
    counts = completed["counts"]
    assert counts["priced_cards"] == 1 and counts["prices"] == 12
    assert counts["unpriced_cards"] == 2 and counts["linked"] == 2
    store = {"stored": 12, "unchanged": 0, "conflicting": 0, "sibling_mismatches": 0}
    assert {name: counts[name] for name in store} == store  # 12 rows, not one per language
    assert "observations" not in counts
    summary = json.loads(capsys.readouterr().out)
    assert summary["status"] == "ok" and "observations" not in summary
    assert {name: summary[name] for name in store} == store
    # one per priced printing (base, foil)
    assert metric("products_processed_total") == before + 2


def test_no_set_and_empty_watchlist_exits_2(data_dir: Path, fake: FakeTcgdex) -> None:
    assert cli.main(["market", "fetch", "--source", SOURCE]) == cli.EXIT_CONFIG
    assert fake.requests == []


def test_watchlist_is_used_without_set(
    data_dir: Path,
    fake: FakeTcgdex,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    watch = MARKET_BUDGETS.replace(
        "[sources.tcgdex-market.budgets.scheduled]",
        '[sources.tcgdex-market]\nwatchlist = ["me06"]\n[sources.tcgdex-market.budgets.scheduled]',
    )
    write_config(tmp_path, monkeypatch, _config() + watch)
    price_card(fake)
    assert cli.main(["market", "fetch", "--source", SOURCE]) == cli.EXIT_OK
    assert sum(owners(data_dir).values()) == 12


def test_missing_manual_budget_exits_2(
    data_dir: Path, fake: FakeTcgdex, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_config(tmp_path, monkeypatch, _config())  # no tcgdex-market table
    assert cli.main(FETCH) == cli.EXIT_CONFIG
    assert fake.requests == []


def test_404_card_is_skipped_and_counted(
    data_dir: Path, fake: FakeTcgdex, adapters: list[TcgdexMarketAdapter]
) -> None:
    price_card(fake)
    del fake.routes["/v2/en/cards/me06-003"]
    assert cli.main(FETCH) == cli.EXIT_OK
    counts = adapters[0].counts
    assert counts.skipped_cards == 1 and counts.priced_cards == 1
    assert counts.cards == 2  # 001 priced, 002 unpriced; 003 is not a "read" card


def test_contract_violation_fails_only_its_card(
    data_dir: Path,
    fake: FakeTcgdex,
    adapters: list[TcgdexMarketAdapter],
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO)
    price_card(fake)  # me06-001 is valid
    bad = _fixture("price-as-string.json")["pricing"]
    price_card(fake, "me06-002", pricing=bad)
    assert cli.main(IMPORT) == cli.EXIT_OK
    caplog.clear()
    assert cli.main(FETCH) == cli.EXIT_UNHEALTHY  # the run ends FAILED
    (failed,) = events(caplog, "collector.run.failed")
    assert failed["outcome"] == "FAILED"
    (adapter,) = adapters
    assert adapter.counts.priced_cards == 1  # the good card was still processed
    assert "price-as-string" not in str(failed)
    assert failures(caplog) == [("card:me06-002", "INVALID_PAYLOAD")]
    foil = candidate_id(data_dir, "card:me06-001:foil")  # every row is the good card's
    assert owners(data_dir) == {(product(data_dir, "en"), None): 6, (None, foil): 6}
    assert sql(data_dir, "SELECT DISTINCT source FROM market_series") == [(SOURCE,)]


def test_an_extra_printing_flag_makes_the_card_ambiguous(data_dir: Path, fake: FakeTcgdex) -> None:
    """`arq` review: Cardmarket may price a first edition with the unlimited card, so a
    card with another printing flagged is never linked (a wrong link merges histories)."""
    variants = {"normal": True, "reverse": True, "firstEdition": True}
    price_card(fake, variants=variants)
    assert cli.main(IMPORT) == cli.EXIT_OK
    assert cli.main(FETCH) == cli.EXIT_OK
    reasons = {(r[0], r[1]) for r in candidates(data_dir)}
    assert reasons == {("card:me06-001:base", "AMBIGUOUS"), ("card:me06-001:foil", "AMBIGUOUS")}
    stored = owners(data_dir)
    assert sum(stored.values()) == 12 and all(single is None for single, _ in stored)


def test_rejected_candidate_gets_no_observation(
    data_dir: Path, fake: FakeTcgdex, adapters: list[TcgdexMarketAdapter]
) -> None:
    price_card(fake, variants=BOTH_PRINTINGS)
    assert cli.main(FETCH) == cli.EXIT_OK  # no catalog yet: two SET_NOT_FOUND candidates
    sql(data_dir, "UPDATE candidate_product SET status = 'REJECTED' WHERE source = 'tcgdex-market'")
    stored = dump(data_dir)
    assert len(stored[1]) == 12  # what was stored while they were OPEN
    assert cli.main(IMPORT) == cli.EXIT_OK  # now the products exist
    price_card(fake, pricing=block(NEXT_UPDATE))  # a new day, so any write would show
    assert cli.main(FETCH) == cli.EXIT_OK
    assert {r[2] for r in candidates(data_dir)} == {"REJECTED"}
    assert len(candidates(data_dir)) == 2  # refreshed, never duplicated
    counts = adapters[-1].counts
    assert (counts.rejected, counts.linked, counts.prices) == (2, 0, 12)
    assert outcomes(adapters) == (0, 0, 0)
    assert dump(data_dir) == stored  # nothing new, and nothing deleted
    for flag in BOTH_PRINTINGS:  # and the rejected history reaches no product
        assert prices_of(data_dir, product=product(data_dir, "en", flag=flag)) == {}


def test_market_fetch_creates_no_catalog_entries(data_dir: Path, fake: FakeTcgdex) -> None:
    assert cli.main(IMPORT) == cli.EXIT_OK
    tables = ("card_set", "product", "external_id_mapping")
    before = [sql(data_dir, f"SELECT count(*) FROM {t}")[0][0] for t in tables]
    price_card(fake)
    assert cli.main(FETCH) == cli.EXIT_OK
    assert [sql(data_dir, f"SELECT count(*) FROM {t}")[0][0] for t in tables] == before


@pytest.mark.parametrize("code", ["..", "me 06", "me/06"])
def test_an_unsafe_set_code_exits_2_before_any_request(
    data_dir: Path, fake: FakeTcgdex, code: str
) -> None:
    assert cli.main(["market", "fetch", "--source", SOURCE, "--set", code]) == cli.EXIT_CONFIG
    assert fake.requests == []


def test_market_client_shares_the_tcgdex_limits() -> None:
    """`sec` review: the market source keeps 1 request/s and the process-wide host limiter."""
    from card_market_tracker.infrastructure.http import HOST_LIMITER

    with cli.source_client(SOURCE) as client:
        policy = client._policy
        assert (policy.source, policy.min_interval_seconds) == (SOURCE, 1.0)
        assert policy.base_url == "https://api.tcgdex.net/v2"
        assert "personal price tracking" in policy.user_agent
        assert client._limiter is HOST_LIMITER


@pytest.mark.parametrize("reason", ["KEY_CONFLICT", "PREVIOUSLY_REJECTED"])
def test_queue_candidate_refuses_matching_only_reasons(reason: str) -> None:
    from card_market_tracker.catalog.enums import CandidateReason
    from card_market_tracker.infrastructure.sources.authorities import CATALOG_AUTHORITIES
    from card_market_tracker.normalization.catalog_service import CatalogService

    with pytest.raises(ValueError, match="not a reason"):
        CatalogService(CATALOG_AUTHORITIES).queue_candidate(
            None,  # type: ignore[arg-type]  # refused before any repository is touched
            source=SOURCE,
            external_id="card:x:base",
            reason=CandidateReason(reason),
            ingestion_record={},
        )


# -- storing (P03 AC-05, ADR-0008) ----------------------------------------------------------


def test_market_fetch_stores_snapshots(
    data_dir: Path,
    fake: FakeTcgdex,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Fetched the morning after: the rows hold the day of `observed_at`, not of the fetch."""
    fetched_at = datetime(2026, 12, 15, 7, 5, tzinfo=UTC)
    price_card(fake, variants=BOTH_PRINTINGS)
    other = {**BASE, TREND: "7.50"}
    price_card(fake, "me06-002", pricing=block(trend=7.5), variants=BOTH_PRINTINGS)
    assert cli.main(IMPORT) == cli.EXIT_OK
    fetch_at(monkeypatch, fetched_at)
    caplog.set_level(logging.INFO)
    caplog.clear()
    assert cli.main(FETCH) == cli.EXIT_OK
    for card, flag, prices in (
        ("me06-001", "normal", BASE),
        ("me06-001", "reverse", FOIL),
        ("me06-002", "normal", other),
        ("me06-002", "reverse", FOIL),
    ):
        single = product(data_dir, "en", card, flag)
        assert prices_of(data_dir, product=single) == expected(prices, DAY)
        assert owners(data_dir)[(single, None)] == 6
        for rows in history(data_dir, SeriesOwner(product_id=single)).values():
            assert [(r.observed_at, r.fetched_at) for r in rows] == [(OBSERVED_AT, fetched_at)]
    assert sum(owners(data_dir).values()) == 24
    (completed,) = events(caplog, "collector.run.completed")
    assert completed["counts"]["stored"] == completed["counts"]["prices"] == 24


def test_market_fetch_rerun_adds_no_rows(
    data_dir: Path, fake: FakeTcgdex, adapters: list[TcgdexMarketAdapter]
) -> None:
    price_card(fake, variants=BOTH_PRINTINGS)
    assert cli.main(IMPORT) == cli.EXIT_OK
    assert cli.main(FETCH) == cli.EXIT_OK
    stored = dump(data_dir)
    assert len(stored[1]) == 12
    # The same payload, then the source re-stamping the same prices later the same day.
    for updated in (None, SAME_DAY_UPDATE):
        price_card(fake, pricing=block(updated))
        assert cli.main(FETCH) == cli.EXIT_OK  # nothing new is still a success
        assert outcomes(adapters) == (0, 12, 0)
        assert dump(data_dir) == stored  # `fetched_at` included


def test_a_changed_price_on_the_same_day_conflicts_and_the_stored_one_stays(
    data_dir: Path,
    fake: FakeTcgdex,
    adapters: list[TcgdexMarketAdapter],
    caplog: pytest.LogCaptureFixture,
) -> None:
    price_card(fake, variants=BOTH_PRINTINGS)
    assert cli.main(IMPORT) == cli.EXIT_OK
    assert cli.main(FETCH) == cli.EXIT_OK
    stored = dump(data_dir)
    price_card(fake, pricing=block(SAME_DAY_UPDATE, trend=0.19, low_holo=0.05))
    caplog.clear()
    assert cli.main(FETCH) == cli.EXIT_OK
    assert outcomes(adapters) == (0, 10, 2)
    assert dump(data_dir) == stored
    assert len(events(caplog, "observation.same_day_conflict")) == 2


def test_a_new_day_is_stored_changed_or_not(
    data_dir: Path, fake: FakeTcgdex, adapters: list[TcgdexMarketAdapter]
) -> None:
    price_card(fake, variants=BOTH_PRINTINGS)
    assert cli.main(IMPORT) == cli.EXIT_OK
    assert cli.main(FETCH) == cli.EXIT_OK
    price_card(fake, pricing=block(NEXT_UPDATE, trend=0.19))
    assert cli.main(FETCH) == cli.EXIT_OK
    assert outcomes(adapters) == (12, 0, 0)
    base = expected(BASE, DAY, NEXT_DAY)
    base[TREND] = [(DAY, Decimal("0.16")), (NEXT_DAY, Decimal("0.19"))]
    assert prices_of(data_dir, product=product(data_dir, "en")) == base
    foil = product(data_dir, "en", flag="reverse")  # no price moved: a row all the same
    assert prices_of(data_dir, product=foil) == expected(FOIL, DAY, NEXT_DAY)
    assert len(dump(data_dir)[0]) == 12  # the same series


def test_failed_card_stores_nothing(
    data_dir: Path,
    fake: FakeTcgdex,
    adapters: list[TcgdexMarketAdapter],
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The card fails on one foil price, in the transaction that links its candidates: the
    links and its other prices are undone with it."""
    for card in ("me06-001", "me06-002"):
        price_card(fake, card, variants=BOTH_PRINTINGS)
    assert cli.main(FETCH) == cli.EXIT_OK  # no catalog yet: four candidates with prices
    foil = candidate_id(data_dir, "card:me06-001:foil")
    break_series(data_dir, "currency = 'USD'", f"candidate_id = {foil}")
    before = {row[0]: row for row in candidates(data_dir)}
    assert cli.main(IMPORT) == cli.EXIT_OK
    for card in ("me06-001", "me06-002"):
        price_card(fake, card, pricing=block(NEXT_UPDATE))
    caplog.clear()
    assert cli.main(FETCH) == cli.EXIT_UNHEALTHY
    assert failures(caplog) == [("card:me06-001", "SCHEMA_CHANGED")]
    after = {row[0]: row for row in candidates(data_dir)}
    for printing, flag in (("base", "normal"), ("foil", "reverse")):
        failed, kept = f"card:me06-001:{printing}", f"card:me06-002:{printing}"
        assert after[failed] == before[failed]
        assert tuple(after[failed][2:]) == ("OPEN", None)
        assert prices_of(data_dir, product=product(data_dir, "en", flag=flag)) == {}
        single = product(data_dir, "en", "me06-002", flag)
        assert tuple(after[kept][2:]) == ("LINKED", single)  # the other card is kept, whole
        assert owners(data_dir)[(single, None)] == 6
    assert sum(owners(data_dir).values()) == 24 + 12
    counts = adapters[-1].counts  # a rolled-back card adds nothing to the counts
    assert (counts.cards, counts.priced_cards, counts.prices) == (2, 1, 12)  # 003: unpriced
    assert counts.linked == 2 and outcomes(adapters) == (12, 0, 0)


@pytest.mark.parametrize("change", ["currency = 'USD'", "vat = 'INCLUDED'"])
def test_a_series_mismatch_fails_only_its_card(
    data_dir: Path, fake: FakeTcgdex, caplog: pytest.LogCaptureFixture, change: str
) -> None:
    """The contract only accepts EUR without a VAT basis, so the difference is set on the
    stored series. Never a conversion and never a second series (ADR-0010 §8.4)."""
    for card in ("me06-001", "me06-002"):
        price_card(fake, card, variants=BOTH_PRINTINGS)
    assert cli.main(IMPORT) == cli.EXIT_OK
    assert cli.main(FETCH) == cli.EXIT_OK
    foil = product(data_dir, "en", flag="reverse")
    break_series(data_dir, change, f"product_id = {foil}")
    series = dump(data_dir)[0]
    for card in ("me06-001", "me06-002"):
        price_card(fake, card, pricing=block(NEXT_UPDATE))
    caplog.clear()
    assert cli.main(FETCH) == cli.EXIT_UNHEALTHY
    assert failures(caplog) == [("card:me06-001", "SCHEMA_CHANGED")]
    (failed,) = events(caplog, "collector.run.failed")
    assert (failed["outcome"], failed["error_category"]) == ("FAILED", "SCHEMA_CHANGED")
    for flag, prices in (("normal", BASE), ("reverse", FOIL)):
        refused = history(data_dir, SeriesOwner(product_id=product(data_dir, "en", flag=flag)))
        assert {row.day.isoformat() for rows in refused.values() for row in rows} == {DAY}
        kept = product(data_dir, "en", "me06-002", flag)
        assert prices_of(data_dir, product=kept) == expected(prices, DAY, NEXT_DAY)
    assert dump(data_dir)[0] == series


@pytest.mark.parametrize(
    ("ahead", "accepted"),
    [(timedelta(minutes=10), True), (timedelta(minutes=10, microseconds=1), False)],
    ids=["exactly-10-minutes", "just-over"],
)
def test_a_price_dated_after_its_fetch_is_refused_beyond_ten_minutes(
    data_dir: Path,
    fake: FakeTcgdex,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    ahead: timedelta,
    accepted: bool,
) -> None:
    price_card(fake)  # no catalog: an accepted card also leaves its candidates
    price_card(fake, "me06-002", pricing=block("2026-12-13T12:30:00.000Z"))
    fetch_at(monkeypatch, OBSERVED_AT - ahead)
    assert cli.main(FETCH) == (cli.EXIT_OK if accepted else cli.EXIT_UNHEALTHY)
    cards = ["me06-001", "me06-002"] if accepted else ["me06-002"]  # the good card either way
    assert [row[0] for row in candidates(data_dir)] == [
        f"card:{card}:{printing}" for card in cards for printing in ("base", "foil")
    ]
    assert sum(owners(data_dir).values()) == 12 * len(cards)
    assert failures(caplog) == ([] if accepted else [("card:me06-001", "INVALID_PAYLOAD")])


def test_money_roundtrip_is_exact(data_dir: Path, fake: FakeTcgdex) -> None:
    """From the JSON number to the stored cents and back, with amounts whose float times 100
    is not a whole number (0.29, 4.35, 1.15) and the contract's absurd one."""
    amounts = {
        LOW: ("0.01", 1),
        TREND: ("0.29", 29),
        AVG: ("4.35", 435),
        AVG1: ("1.1", 110),
        AVG7: ("1.15", 115),
        AVG30: ("9999999.99", 999999999),
    }
    fields = ("low", "trend", "avg", "avg1", "avg7", "avg30")
    values = zip(fields, amounts.values(), strict=True)
    price_card(fake, pricing=block(**{name: json.loads(amount) for name, (amount, _) in values}))
    assert cli.main(IMPORT) == cli.EXIT_OK
    assert cli.main(FETCH) == cli.EXIT_OK
    single = product(data_dir, "en")
    assert prices_of(data_dir, product=single) == {
        key: [(DAY, Decimal(amount))] for key, (amount, _) in amounts.items()
    }
    stored = sql(
        data_dir,
        "SELECT p.amount_minor, typeof(p.amount_minor), s.currency FROM market_snapshot p "
        f"JOIN market_series s ON s.id = p.series_id WHERE s.product_id = {single} ORDER BY 1",
    )
    assert stored == sorted((minor, "integer", "EUR") for _, minor in amounts.values())


def test_language_agnostic_price_is_not_double_counted(
    data_dir: Path, fake: FakeTcgdex, adapters: list[TcgdexMarketAdapter]
) -> None:
    price_card(fake, variants=BOTH_PRINTINGS)
    assert cli.main(IMPORT) == cli.EXIT_OK
    assert cli.main(FETCH) == cli.EXIT_OK
    en = {flag: product(data_dir, "en", flag=flag) for flag in BOTH_PRINTINGS}
    for flag, prices in (("normal", BASE), ("reverse", FOIL)):
        es = product(data_dir, "es", flag=flag)
        assert es != en[flag]
        read = history(data_dir, SeriesOwner(product_id=es))
        assert read == history(data_dir, SeriesOwner(product_id=en[flag]))  # the same rows
        assert all(row.language_agnostic for rows in read.values() for row in rows)
        assert prices_of(data_dir, product=es) == expected(prices, DAY)
    # 12 rows for 12 prices, with the first language's products and nowhere else
    assert owners(data_dir) == {(en["normal"], None): 6, (en["reverse"], None): 6}
    assert adapters[-1].counts.stored == adapters[-1].counts.prices == 12


def test_an_es_product_imported_first_keeps_the_series(data_dir: Path, fake: FakeTcgdex) -> None:
    price_card(fake, variants=BOTH_PRINTINGS)
    listing = fake.routes.pop("/v2/en/sets/me06")  # the set is out in Spanish only
    assert cli.main(IMPORT) == cli.EXIT_OK
    assert cli.main(FETCH) == cli.EXIT_OK
    es = {flag: product(data_dir, "es", flag=flag) for flag in BOTH_PRINTINGS}
    assert owners(data_dir) == {(es["normal"], None): 6, (es["reverse"], None): 6}

    fake.routes["/v2/en/sets/me06"] = listing
    assert cli.main(IMPORT) == cli.EXIT_OK
    price_card(fake, pricing=block(NEXT_UPDATE))
    assert cli.main(FETCH) == cli.EXIT_OK
    assert owners(data_dir) == {(es["normal"], None): 12, (es["reverse"], None): 12}
    for flag, prices in (("normal", BASE), ("reverse", FOIL)):
        en = product(data_dir, "en", flag=flag)
        assert en != es[flag]
        for single in (en, es[flag]):  # the product added later sees the whole history
            assert prices_of(data_dir, product=single) == expected(prices, DAY, NEXT_DAY)


def test_candidate_history_after_link(
    data_dir: Path, fake: FakeTcgdex, adapters: list[TcgdexMarketAdapter]
) -> None:
    price_card(fake, variants=BOTH_PRINTINGS)
    assert cli.main(FETCH) == cli.EXIT_OK  # no catalog yet: the prices go to two candidates
    stored = dump(data_dir)
    base, foil = (candidate_id(data_dir, f"card:me06-001:{name}") for name in ("base", "foil"))
    assert owners(data_dir) == {(None, base): 6, (None, foil): 6}

    # The run that links them compares with their history: the day is not stored twice.
    assert cli.main(IMPORT) == cli.EXIT_OK
    price_card(fake, pricing=block(trend=0.19))
    assert cli.main(FETCH) == cli.EXIT_OK
    assert [row[2] for row in candidates(data_dir)] == ["LINKED", "LINKED"]
    assert (adapters[-1].counts.linked, adapters[-1].counts.candidates) == (2, 0)
    assert outcomes(adapters) == (0, 11, 1)
    assert dump(data_dir) == stored  # and no stored row moved to the product
    for language in ("en", "es"):  # the candidate links one product, both languages read it
        single = product(data_dir, language)
        assert prices_of(data_dir, product=single) == expected(BASE, DAY)

    # The next day goes to the product; the candidate keeps what it had.
    price_card(fake, pricing=block(NEXT_UPDATE))
    assert cli.main(FETCH) == cli.EXIT_OK
    assert outcomes(adapters) == (12, 0, 0)
    for flag, candidate, prices in (("normal", base, BASE), ("reverse", foil, FOIL)):
        assert owners(data_dir)[(None, candidate)] == 6
        assert owners(data_dir)[(product(data_dir, "en", flag=flag), None)] == 6
        for language in ("en", "es"):
            single = product(data_dir, language, flag=flag)
            assert prices_of(data_dir, product=single) == expected(prices, DAY, NEXT_DAY)


def test_a_linked_printing_that_stops_resolving_keeps_its_history(
    data_dir: Path, fake: FakeTcgdex, adapters: list[TcgdexMarketAdapter]
) -> None:
    """A new printing flag makes a linked card `AMBIGUOUS` for one day. Each day has its own
    trend price, so a value read on the wrong day would show."""
    last_day = "2026-12-16"
    price_card(fake, variants=BOTH_PRINTINGS)
    assert cli.main(IMPORT) == cli.EXIT_OK
    assert cli.main(FETCH) == cli.EXIT_OK
    en, es = product(data_dir, "en"), product(data_dir, "es")
    foil = product(data_dir, "en", flag="reverse")
    assert owners(data_dir) == {(en, None): 6, (foil, None): 6}
    first_series, first_rows = dump(data_dir)

    price_card(
        fake, variants={**BOTH_PRINTINGS, "wPromo": True}, pricing=block(NEXT_UPDATE, trend=0.19)
    )
    assert cli.main(FETCH) == cli.EXIT_OK
    assert [tuple(row) for row in candidates(data_dir)] == [
        (f"card:me06-001:{printing}", "AMBIGUOUS", "OPEN", None) for printing in ("base", "foil")
    ]
    assert (adapters[-1].counts.candidates, outcomes(adapters)) == (2, (12, 0, 0))
    waiting = candidate_id(data_dir, "card:me06-001:base")
    next_day = {**BASE, TREND: "0.19"}
    assert prices_of(data_dir, candidate=waiting) == expected(next_day, NEXT_DAY)
    for single in (en, es):  # the product keeps what it had, and only that
        assert prices_of(data_dir, product=single) == expected(BASE, DAY)
    assert dump(data_dir)[0][:12] == first_series
    second_rows = dump(data_dir)[1]
    assert len(second_rows) == 24 and all(row in second_rows for row in first_rows)

    price_card(fake, variants=BOTH_PRINTINGS, pricing=block(f"{last_day}T12:30:00.000Z", trend=0.2))
    assert cli.main(FETCH) == cli.EXIT_OK
    assert [tuple(row[2:]) for row in candidates(data_dir)] == [("LINKED", en), ("LINKED", foil)]
    every_day = expected(BASE, DAY, NEXT_DAY, last_day)
    every_day[TREND] = [
        (DAY, Decimal("0.16")),
        (NEXT_DAY, Decimal("0.19")),
        (last_day, Decimal("0.20")),
    ]
    for single in (en, es):
        assert prices_of(data_dir, product=single) == every_day
    for language in ("en", "es"):
        single = product(data_dir, language, flag="reverse")
        assert prices_of(data_dir, product=single) == expected(FOIL, DAY, NEXT_DAY, last_day)
    foil_waiting = candidate_id(data_dir, "card:me06-001:foil")
    assert owners(data_dir) == {  # the last day joined the product's own series
        (en, None): 12,
        (foil, None): 12,
        (None, waiting): 6,
        (None, foil_waiting): 6,
    }
    rows = dump(data_dir)[1]
    assert all(row in rows for row in second_rows)


def test_a_storage_error_in_the_middle_of_a_card_ends_the_run(
    data_dir: Path,
    fake: FakeTcgdex,
    monkeypatch: pytest.MonkeyPatch,
    adapters: list[TcgdexMarketAdapter],
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Not the card's fault, so the run does not go on. The write that fails is one of the
    second card's foil prices, after its candidates were linked and other prices written."""
    cards = ("me06-001", "me06-002", "me06-003")
    for card in cards:
        price_card(fake, card, variants=BOTH_PRINTINGS)
    assert cli.main(FETCH) == cli.EXIT_OK  # no catalog yet: six candidates with prices
    before = {row[0]: tuple(row) for row in candidates(data_dir)}
    stored = dump(data_dir)[1]
    assert (len(before), len(stored)) == (6, 36)
    assert cli.main(IMPORT) == cli.EXIT_OK
    for card in cards:
        price_card(fake, card, pricing=block(NEXT_UPDATE))
    price_card(fake, "me06-002", pricing=block(NEXT_UPDATE, avg7_holo=9.99))
    append, written = SqlObservationRepository.append, []

    def failing(
        self: SqlObservationRepository, observation: MarketObservation, *args: Any, **kwargs: Any
    ) -> StoreOutcome:
        if observation.amount == Decimal("9.99"):
            raise OperationalError("INSERT", {}, sqlite3.OperationalError("disk I/O error"))
        written.append(observation)
        return append(self, observation, *args, **kwargs)

    monkeypatch.setattr(SqlObservationRepository, "append", failing)
    fake.requests.clear()
    caplog.clear()
    created, processed = metric("observations_created_total"), metric("products_processed_total")
    assert cli.main(FETCH) == cli.EXIT_UNHEALTHY
    assert len(written) > 12  # the second card had written prices when it failed
    (failed,) = events(caplog, "collector.run.failed")
    assert (failed["outcome"], failed["error_category"]) == ("FAILED", "STORAGE_ERROR")
    assert fake.requests == [
        "/v2/en/sets/me06",
        "/v2/en/cards/me06-001",
        "/v2/en/cards/me06-002",
    ]
    after = {row[0]: tuple(row) for row in candidates(data_dir)}
    for printing, flag, prices in (("base", "normal", BASE), ("foil", "reverse", FOIL)):
        kept = product(data_dir, "en", "me06-001", flag)
        assert after[f"card:me06-001:{printing}"][2:] == ("LINKED", kept)
        assert prices_of(data_dir, product=kept) == expected(prices, DAY, NEXT_DAY)
        for card in ("me06-002", "me06-003"):
            assert after[f"card:{card}:{printing}"] == before[f"card:{card}:{printing}"]
            assert prices_of(data_dir, product=product(data_dir, "en", card, flag)) == {}
    rows = dump(data_dir)[1]
    assert len(rows) == 36 + 12 and all(row in rows for row in stored)
    counts = adapters[-1].counts
    assert (counts.cards, counts.priced_cards, counts.prices) == (1, 1, 12)
    assert (counts.linked, counts.candidates, outcomes(adapters)) == (2, 0, (12, 0, 0))
    assert metric("observations_created_total") == created + 12
    assert metric("products_processed_total") == processed + 2


def test_a_printing_mapped_to_a_sealed_product_fails_only_its_card(
    data_dir: Path,
    fake: FakeTcgdex,
    adapters: list[TcgdexMarketAdapter],
    caplog: pytest.LogCaptureFixture,
) -> None:
    for card in ("me06-001", "me06-002"):
        price_card(fake, card, variants=BOTH_PRINTINGS)
    assert cli.main(IMPORT) == cli.EXIT_OK
    ((set_id,),) = sql(data_dir, "SELECT DISTINCT set_id FROM product")
    engine = create_db_engine(database_path(data_dir))
    with SqlUnitOfWork(engine).transaction() as repos:
        box = repos.products.add(
            SealedProduct(
                set_id=set_id,
                language=Language.EN,
                name="Elite Trainer Box",
                product_type=SealedProductType.ELITE_TRAINER_BOX,
                first_seen_at=OBSERVED_AT,
                first_seen_source="curated-sealed",
            )
        )
    engine.dispose()
    assert box.id is not None
    for language in ("en", "es"):  # the foil printing only: the base one is refused with it
        remap(data_dir, f"card:me06-001:{language}:reverse", box.id)
    caplog.clear()
    assert cli.main(FETCH) == cli.EXIT_UNHEALTHY
    assert failures(caplog) == [("card:me06-001", "INVALID_PAYLOAD")]
    assert owners(data_dir) == {
        (product(data_dir, "en", "me06-002", flag), None): 6 for flag in BOTH_PRINTINGS
    }
    assert candidates(data_dir) == []
    assert adapters[-1].counts.linked == 2 and outcomes(adapters) == (12, 0, 0)


def test_sibling_mismatch_is_counted_and_logged_once_per_printing(
    data_dir: Path,
    fake: FakeTcgdex,
    caplog: pytest.LogCaptureFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Both printings of me06-001 map, in Spanish, to the products of me06-003."""
    for card in ("me06-001", "me06-002"):
        price_card(fake, card, variants=BOTH_PRINTINGS)
    price_card(fake, "me06-003", variants=BOTH_PRINTINGS, pricing={})  # no prices of its own
    assert cli.main(IMPORT) == cli.EXIT_OK
    wrong = {flag: product(data_dir, "es", "me06-003", flag) for flag in BOTH_PRINTINGS}
    for flag, target in wrong.items():
        remap(data_dir, f"card:me06-001:es:{flag}", target)
    capsys.readouterr()
    caplog.set_level(logging.INFO)
    caplog.clear()
    assert cli.main(FETCH) == cli.EXIT_OK  # not a failure: the price is stored once
    (completed,) = events(caplog, "collector.run.completed")
    summary = json.loads(capsys.readouterr().out)
    for counts in (completed["counts"], summary):  # me06-002 adds none
        assert (counts["sibling_mismatches"], counts["linked"], counts["stored"]) == (2, 4, 24)
    records = [r for r in caplog.records if r.getMessage() == "observation.sibling_mismatch"]
    assert all(record.levelno == logging.WARNING for record in records)
    lines = [json.loads(JsonFormatter().format(record)) for record in records]
    assert sorted(line["record"] for line in lines) == ["card:me06-001:base", "card:me06-001:foil"]
    for flag, prices in (("normal", BASE), ("reverse", FOIL)):
        single = product(data_dir, "en", flag=flag)
        assert owners(data_dir)[(single, None)] == 6
        assert prices_of(data_dir, product=single) == expected(prices, DAY)
        assert prices_of(data_dir, product=wrong[flag]) == {}  # another card's product


def test_observations_created_total_counts_only_stored_rows(
    data_dir: Path,
    fake: FakeTcgdex,
    adapters: list[TcgdexMarketAdapter],
    caplog: pytest.LogCaptureFixture,
) -> None:
    """One run with a card that mixes the three outcomes, a failed card and a new one."""
    for card in ("me06-001", "me06-002"):
        price_card(fake, card, variants=BOTH_PRINTINGS)
    price_card(fake, "me06-001", pricing=block(avg1=None))  # no such price yet
    price_card(fake, "me06-003", variants=BOTH_PRINTINGS, pricing={})
    assert cli.main(IMPORT) == cli.EXIT_OK
    before = metric("observations_created_total")
    assert cli.main(FETCH) == cli.EXIT_OK
    assert metric("observations_created_total") == before + 23

    price_card(fake, "me06-001", pricing=block(trend=0.19))
    price_card(fake, "me06-002", pricing=block(NEXT_UPDATE))
    foil = product(data_dir, "en", "me06-002", "reverse")
    break_series(data_dir, "vat = 'INCLUDED'", f"product_id = {foil}")
    price_card(fake, "me06-003")
    caplog.clear()
    assert cli.main(FETCH) == cli.EXIT_UNHEALTHY
    assert failures(caplog) == [("card:me06-002", "SCHEMA_CHANGED")]
    assert outcomes(adapters) == (1 + 12, 10, 1)
    assert metric("observations_created_total") == before + 23 + 13
    assert sum(owners(data_dir).values()) == 23 + 13
