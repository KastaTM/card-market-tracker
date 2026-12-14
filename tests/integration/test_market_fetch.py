"""INC-02-06 / P02 AC-10: `cmt market fetch --source tcgdex-market` over a mock transport.

Written from the contract (AC-10, `market-tcgdex-market-v1`) and the Owner's mapping
decisions of 2026-12-14, not from the adapter. No network: the `fake` fixture serves set
me06; the pricing block is grafted from `tests/fixtures/market/tcgdex-market/`.
"""

from __future__ import annotations

import json
import logging
from collections import Counter as Tally
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text

from card_market_tracker import cli
from card_market_tracker.infrastructure.db.engine import create_db_engine, database_path
from card_market_tracker.infrastructure.metrics import CATALOG, Counter
from card_market_tracker.infrastructure.sources.tcgdex.market import TcgdexMarketAdapter
from card_market_tracker.observations.market import MarketObservation
from card_market_tracker.observations.prices import PriceType, VatBasis
from tests.integration.conftest import FakeTcgdex, _config, write_config

MARKET_FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "market" / "tcgdex-market"
SOURCE = "tcgdex-market"
FETCH = ["market", "fetch", "--source", SOURCE, "--set", "me06"]
IMPORT = ["catalog", "import", "--source", "tcgdex", "--set", "me06"]
OBSERVED_AT = datetime(2026, 12, 14, 12, 29, 57, 818000, tzinfo=UTC)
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
    """Every adapter the CLI builds, so a test can read the (unpersisted) observations."""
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


def price_card(
    fake: FakeTcgdex,
    card_id: str = "me06-001",
    fixture: str = "card-sv03.5-001-en.json",
    variants: dict[str, bool] | None = None,
    pricing: Any = ...,
) -> None:
    """Graft a fixture's `pricing` block (and optionally variants) onto the fake's card."""
    block = _fixture(fixture)["pricing"] if pricing is ... else pricing
    for lang in ("en", "es"):
        path = f"/v2/{lang}/cards/{card_id}"
        payload = fake.payload(path)
        payload["pricing"] = block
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


def processed() -> float:
    metric = CATALOG["products_processed_total"]
    assert isinstance(metric, Counter)
    return metric.value(source=SOURCE)


def only(observations: list[MarketObservation], **match: Any) -> list[MarketObservation]:
    return [o for o in observations if all(getattr(o, k) == v for k, v in match.items())]


def test_market_record_normalizes_to_observation(
    data_dir: Path, fake: FakeTcgdex, adapters: list[TcgdexMarketAdapter]
) -> None:
    price_card(fake, variants={"normal": True, "reverse": True})
    assert cli.main(IMPORT) == cli.EXIT_OK
    before = datetime.now(UTC)
    assert cli.main(FETCH) == cli.EXIT_OK
    after = datetime.now(UTC)
    (adapter,) = adapters
    observations = adapter.observations
    base = {product_id(data_dir, f"card:me06-001:{lang}:normal") for lang in ("en", "es")}
    foil = {product_id(data_dir, f"card:me06-001:{lang}:reverse") for lang in ("en", "es")}
    assert len(base | foil) == 4  # option A: every language's canonical product

    # 6 base + 6 foil prices, each observed for the en and the es product: 24, no candidates.
    assert len(observations) == 24
    assert all(o.candidate_id is None and o.product_id is not None for o in observations)
    assert all(o.source == SOURCE and o.language_agnostic for o in observations)
    for o in observations:
        assert isinstance(o.amount, Decimal) and o.currency == "EUR"
        assert o.vat is VatBasis.UNKNOWN
        assert o.observed_at == OBSERVED_AT and o.observed_at.utcoffset() == timedelta(0)
        assert o.fetched_at.utcoffset() == timedelta(0)
        assert before <= o.fetched_at <= after
    for product in base | foil:
        assert len(only(observations, product_id=product)) == 6  # one per price, per product
    for product in base:
        (low,) = only(observations, product_id=product, price_type=PriceType.MARKETPLACE_LOWEST)
        assert low.amount == Decimal("0.02") and low.window_days is None
        (trend,) = only(observations, product_id=product, price_type=PriceType.MARKETPLACE_TREND)
        assert trend.amount == Decimal("0.16")
        windows = {
            o.window_days: o.amount
            for o in only(
                observations, product_id=product, price_type=PriceType.MARKETPLACE_AVG_SOLD
            )
        }
        assert windows == {
            None: Decimal("0.17"),
            1: Decimal("0.18"),
            7: Decimal("0.13"),
            30: Decimal("0.15"),
        }
    for product in foil:  # the -holo keys go to the reverse (foil) product
        (low,) = only(observations, product_id=product, price_type=PriceType.MARKETPLACE_LOWEST)
        assert low.amount == Decimal("0.04")
    assert candidates(data_dir) == []
    assert sql(
        data_dir, "SELECT count(*) FROM external_id_mapping WHERE source = 'tcgdex-market'"
    ) == [(0,)]


def test_unmapped_market_product_becomes_candidate(
    data_dir: Path, fake: FakeTcgdex, adapters: list[TcgdexMarketAdapter]
) -> None:
    # 1. the catalog never imported the set: SET_NOT_FOUND, observation names the candidate
    price_card(fake)
    assert cli.main(FETCH) == cli.EXIT_OK
    ((_, reason, status, linked),) = [
        row for row in candidates(data_dir) if row[0] == "card:me06-001:base"
    ]
    assert (reason, status, linked) == ("SET_NOT_FOUND", "OPEN", None)
    observations = adapters[-1].observations
    assert len(observations) == 12  # 6 base + 6 foil, both to candidates
    assert all(o.product_id is None and o.candidate_id is not None for o in observations)
    assert all(o.source == SOURCE and o.observed_at == OBSERVED_AT for o in observations)
    assert all(isinstance(o.amount, Decimal) and o.currency == "EUR" for o in observations)

    # 2. the set is in the catalog but the card's mapping is gone: NO_MATCH
    assert cli.main(IMPORT) == cli.EXIT_OK
    sql(data_dir, "DELETE FROM external_id_mapping WHERE external_id LIKE 'card:me06-001:%'")
    sql(data_dir, "DELETE FROM candidate_product")
    assert cli.main(FETCH) == cli.EXIT_OK
    assert ("card:me06-001:base", "NO_MATCH") in [(r[0], r[1]) for r in candidates(data_dir)]

    # 3. two base flags set: the printing cannot be chosen, AMBIGUOUS
    sql(data_dir, "DELETE FROM candidate_product")
    price_card(fake, variants={"normal": True, "holo": True})
    assert cli.main(FETCH) == cli.EXIT_OK
    assert ("card:me06-001:base", "AMBIGUOUS") in [(r[0], r[1]) for r in candidates(data_dir)]
    assert all(o.candidate_id is not None for o in adapters[-1].observations)


def test_foil_without_reverse_variant_is_a_candidate(
    data_dir: Path, fake: FakeTcgdex, adapters: list[TcgdexMarketAdapter]
) -> None:
    price_card(fake)  # the card is flagged normal only, but the block prices a foil printing
    assert cli.main(IMPORT) == cli.EXIT_OK
    assert cli.main(FETCH) == cli.EXIT_OK
    assert [(r[0], r[1]) for r in candidates(data_dir)] == [
        ("card:me06-001:foil", "INCOMPLETE_KEY")
    ]
    (adapter,) = adapters
    assert len(only(adapter.observations, candidate_id=None)) == 12  # base, en + es products
    assert len(adapter.observations) == 18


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


def test_market_fetch_is_idempotent(
    data_dir: Path, fake: FakeTcgdex, adapters: list[TcgdexMarketAdapter]
) -> None:
    price_card(fake, variants={"normal": True, "reverse": True})
    assert cli.main(FETCH) == cli.EXIT_OK
    first = candidates(data_dir)
    assert [row[0] for row in first] == ["card:me06-001:base", "card:me06-001:foil"]
    assert cli.main(FETCH) == cli.EXIT_OK
    assert candidates(data_dir) == first  # no duplicates
    mappings = "SELECT count(*) FROM external_id_mapping WHERE source = 'tcgdex-market'"
    assert sql(data_dir, mappings) == [(0,)]
    assert len(adapters[0].observations) == len(adapters[1].observations) == 12

    # A later catalog import links the printings; the next fetch marks the candidates LINKED.
    assert cli.main(IMPORT) == cli.EXIT_OK
    assert cli.main(FETCH) == cli.EXIT_OK
    after = candidates(data_dir)
    assert [(r[0], r[2]) for r in after] == [
        ("card:me06-001:base", "LINKED"),
        ("card:me06-001:foil", "LINKED"),
    ]
    assert all(row[3] is not None for row in after)
    assert sql(data_dir, mappings) == [(0,)]
    assert all(o.candidate_id is None for o in adapters[-1].observations)
    assert cli.main(FETCH) == cli.EXIT_OK  # and a further run adds nothing
    assert candidates(data_dir) == after


def test_logs_carry_run_id_counts_and_metric(
    data_dir: Path,
    fake: FakeTcgdex,
    caplog: pytest.LogCaptureFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    price_card(fake, variants={"normal": True, "reverse": True})
    assert cli.main(IMPORT) == cli.EXIT_OK
    capsys.readouterr()
    caplog.set_level(logging.INFO)
    caplog.clear()
    before = processed()
    assert cli.main(FETCH) == cli.EXIT_OK
    started = events(caplog, "collector.run.started")[-1]
    (completed,) = events(caplog, "collector.run.completed")
    assert completed["run_id"] and completed["run_id"] == started["run_id"]
    assert (completed["source"], completed["outcome"]) == (SOURCE, "SUCCEEDED")
    counts = completed["counts"]
    assert counts["priced_cards"] == 1 and counts["prices"] == 12
    assert counts["unpriced_cards"] == 2 and counts["observations"] == 24
    summary = json.loads(capsys.readouterr().out)
    assert summary["status"] == "ok" and summary["observations"] == 24
    assert processed() == before + 2  # one per priced printing (base, foil)


def test_no_set_and_empty_watchlist_exits_2(data_dir: Path, fake: FakeTcgdex) -> None:
    assert cli.main(["market", "fetch", "--source", SOURCE]) == cli.EXIT_CONFIG
    assert fake.requests == []


def test_watchlist_is_used_without_set(
    data_dir: Path,
    fake: FakeTcgdex,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    adapters: list[TcgdexMarketAdapter],
) -> None:
    watch = MARKET_BUDGETS.replace(
        "[sources.tcgdex-market.budgets.scheduled]",
        '[sources.tcgdex-market]\nwatchlist = ["me06"]\n[sources.tcgdex-market.budgets.scheduled]',
    )
    write_config(tmp_path, monkeypatch, _config() + watch)
    price_card(fake)
    assert cli.main(["market", "fetch", "--source", SOURCE]) == cli.EXIT_OK
    assert adapters[0].observations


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
    assert adapter.observations and "price-as-string" not in str(failed)
    assert Tally(o.source for o in adapter.observations) == {SOURCE: len(adapter.observations)}


def test_an_extra_printing_flag_makes_the_card_ambiguous(
    data_dir: Path, fake: FakeTcgdex, adapters: list[TcgdexMarketAdapter]
) -> None:
    """`arq` review: Cardmarket may price a first edition with the unlimited card, so a
    card with another printing flagged is never linked (a wrong link merges histories)."""
    variants = {"normal": True, "reverse": True, "firstEdition": True}
    price_card(fake, variants=variants)
    assert cli.main(IMPORT) == cli.EXIT_OK
    assert cli.main(FETCH) == cli.EXIT_OK
    reasons = {(r[0], r[1]) for r in candidates(data_dir)}
    assert reasons == {("card:me06-001:base", "AMBIGUOUS"), ("card:me06-001:foil", "AMBIGUOUS")}
    assert all(o.product_id is None for o in adapters[-1].observations)


def test_a_rejected_candidate_stays_rejected_and_gets_no_observation(
    data_dir: Path, fake: FakeTcgdex, adapters: list[TcgdexMarketAdapter]
) -> None:
    price_card(fake)
    assert cli.main(FETCH) == cli.EXIT_OK  # no catalog yet: two SET_NOT_FOUND candidates
    sql(data_dir, "UPDATE candidate_product SET status = 'REJECTED' WHERE source = 'tcgdex-market'")
    assert cli.main(IMPORT) == cli.EXIT_OK  # now the products exist
    assert cli.main(FETCH) == cli.EXIT_OK
    assert {r[2] for r in candidates(data_dir)} == {"REJECTED"}
    assert len(candidates(data_dir)) == 2  # refreshed, never duplicated
    adapter = adapters[-1]
    assert (adapter.counts.rejected, adapter.counts.linked) == (2, 0)
    assert adapter.observations == []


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
