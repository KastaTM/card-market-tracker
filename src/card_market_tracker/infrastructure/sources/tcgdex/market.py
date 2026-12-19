"""TCGdex card pricing on the adapter framework (P02 AC-10, ADR-0005).

`cmt market fetch --source tcgdex-market` reads each card of a set once (prices are
the same in every language, so one language is enough), validates the pricing block
(`market-tcgdex-market-v1`), maps each priced printing to canonical products and stores
its prices as daily snapshots (ADR-0008), in one transaction per card. Each price is
checked against its recent history first; an anomalous one is stored with its flag.

Mapping (Owner decisions, 2026-12-14):
- **Identity:** the price comes inside the TCGdex card, so it reuses the TCGdex
  catalog's own mapping `card:<id>:<language>:<flag>` (source `tcgdex`), read only. No
  mapping is created for `tcgdex-market`: a market source never creates catalog
  entries, and a copy would add nothing (ADR-0007, market facets).
- **Language (option A):** one price counts for every language's canonical product the
  catalog holds. It is stored once, marked `language_agnostic` (ADR-0008 §4).
- **Printing:** `base` is the card's own printing, the one of `normal`/`holo` flagged
  `true`; `foil` is `reverse`. No or several candidates → `INCOMPLETE_KEY` / `AMBIGUOUS`.
- **No product:** the printing goes to the review queue under `tcgdex-market`,
  external ID `card:<id>:<printing>`, as `SET_NOT_FOUND` (the catalog has not imported
  the set) or `NO_MATCH`, and its prices are stored against that candidate. A later run
  that links it marks the candidate `LINKED`, and its history follows (ADR-0008 §5).

One card is one unit with the `continue` policy: a bad card is counted and the run
goes on (and ends `FAILED`). A run that finds no price at all is `EMPTY_RESULT`. The
listing of a set is a unit too, so an unknown set does not end the run.

**Daily guard** (ADR-0010 section 2, OD-07): within one data folder, the source answers for
each card at most once per fetch day, the UTC date of the request. A card is marked in
`source_unit_state` once the source has answered, whatever happens after; a set is marked
when every card it lists is, or when its listing failed. Marked units are skipped.
"""

from __future__ import annotations

import logging
from collections import Counter as Tally
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any, cast

from card_market_tracker.catalog.enums import CandidateReason, CandidateStatus, EntityType
from card_market_tracker.catalog.money import Money
from card_market_tracker.catalog.repositories import CatalogRepositories
from card_market_tracker.infrastructure.http import SourceRequestError
from card_market_tracker.infrastructure.logging import ErrorCategory
from card_market_tracker.infrastructure.sources.catalog_import import (
    CatalogImportError,
    catalog_counter,
)
from card_market_tracker.infrastructure.sources.framework import (
    RunContext,
    RunResult,
    UnitFailurePolicy,
)
from card_market_tracker.infrastructure.sources.tcgdex.contract import (
    Card,
    EmptyResult,
    InvalidPayload,
    TcgdexLanguage,
    id_path_segment,
    parse_card,
    parse_set,
)
from card_market_tracker.infrastructure.sources.tcgdex.mapper import SOURCE as CATALOG_SOURCE
from card_market_tracker.infrastructure.sources.tcgdex.mapper import set_external_id
from card_market_tracker.infrastructure.sources.tcgdex.pricing import (
    MarketPrice,
    Printing,
    parse_card_prices,
)
from card_market_tracker.normalization.catalog_service import CatalogService
from card_market_tracker.observations.anomaly import LOOKBACK_DAYS, check_anomaly
from card_market_tracker.observations.market import MarketObservation
from card_market_tracker.observations.store import (
    MarketRepositories,
    MarketUnitOfWork,
    NotASingleError,
    SeriesKey,
    SeriesMismatchError,
    SeriesOwner,
    StoreOutcome,
)

log = logging.getLogger(__name__)
MARKET_SOURCE = "tcgdex-market"
LANGUAGES: tuple[TcgdexLanguage, ...] = ("en", "es")  # the catalog's languages (OD-01)
NOT_FOUND = 404
# A price dated later than this after the fetch is invalid: it would hold a day that has
# not happened, and stored days are never corrected (ADR-0008 §2).
MAX_CLOCK_AHEAD = timedelta(minutes=10)


@dataclass
class MarketCounts:
    cards: int = 0  # card payloads read
    priced_cards: int = 0  # with at least one EUR price
    unpriced_cards: int = 0  # no Cardmarket block, or every price null/0
    skipped_cards: int = 0  # listed by the set, 404 on fetch
    prices: int = 0  # validated price records
    linked: int = 0  # printings linked to at least one canonical product
    candidates: int = 0  # printings sent to (or refreshed in) the review queue
    rejected: int = 0  # printings whose candidate a person rejected: no observation
    sibling_mismatches: int = 0  # printings whose products are not one card (ADR-0008 §4)
    stored: int = 0  # prices written as a new day of their series
    unchanged: int = 0  # that day already held the same amount
    conflicting: int = 0  # that day held another amount, which stays
    flagged: int = 0  # stored prices flagged `ANOMALOUS_INPUT` (ADR-0008 §7)
    lasting_moves: int = 0  # stored prices accepted as a lasting move
    guarded_sets: int = 0  # already fetched today: no request
    guarded_cards: int = 0  # in a set fetched only in part today: no request


def _utc_now() -> datetime:
    return datetime.now(UTC)


class DailyMarks:
    """What the source has already answered for, by fetch day (ADR-0010 section 2)."""

    def __init__(self, marks: dict[str, str]) -> None:
        self._marks = marks

    def done(self, unit: str, day: date) -> bool:
        """Marked for `day`, or for the next one: the clock went back, or a run crossed
        midnight. A later mark comes from a clock that ran far ahead and is ignored."""
        return self._marks.get(unit) in (day.isoformat(), (day + timedelta(days=1)).isoformat())

    def add(self, unit: str, day: date) -> None:
        self._marks[unit] = day.isoformat()

    def warn_future(self, day: date) -> None:
        limit = (day + timedelta(days=1)).isoformat()
        ahead = sorted(unit for unit, marked in self._marks.items() if marked > limit)
        if ahead:
            log.warning(
                "market.guard.future_mark",
                extra={"source": MARKET_SOURCE, "units": len(ahead), "first_unit": ahead[0]},
            )


def missing_sets(marks: dict[str, str], set_ids: Iterable[str], day: date) -> list[str]:
    """The sets not done on the fetch day `day`: the completion check of the scheduler and
    of `cmt market fetch`."""
    daily = DailyMarks(marks)
    daily.warn_future(day)
    return [set_id for set_id in set_ids if not daily.done(f"set:{set_id}", day)]


@dataclass
class _CardChanges:
    """What one card adds to the counts, and the warnings about what it stored. Applied only
    after its transaction commits, so a rolled-back card leaves neither."""

    tally: Tally[str]
    warnings: list[tuple[str, dict[str, object]]]


# Categories of a failed request that did get an answer: the request is not repeated today.
_ANSWERED = frozenset({ErrorCategory.EMPTY_RESULT, ErrorCategory.INVALID_PAYLOAD})
KNOWN_FLAGS = frozenset({"normal", "holo", "reverse"})
FLAGS_OF: dict[Printing, tuple[str, ...]] = {"base": ("normal", "holo"), "foil": ("reverse",)}


def resolve_flag(card: Card, printing: Printing) -> str | CandidateReason:
    """The TCGdex variant flag of a priced printing, or why it cannot be resolved.

    A card with any other printing flagged (`firstEdition`, `wPromo`, an unknown flag) is
    `AMBIGUOUS`: Cardmarket may price those printings together, and a wrong link would
    merge price histories (`arq`, PR review)."""
    flags = {flag for flag, present in (card.variants or {}).items() if present}
    if flags - KNOWN_FLAGS:
        return CandidateReason.AMBIGUOUS
    if printing == "foil":
        return "reverse" if "reverse" in flags else CandidateReason.INCOMPLETE_KEY
    base = flags & {"normal", "holo"}
    if len(base) == 1:
        return base.pop()
    return CandidateReason.AMBIGUOUS if base else CandidateReason.INCOMPLETE_KEY


class TcgdexMarketAdapter:
    source_id = MARKET_SOURCE
    on_unit_failure = UnitFailurePolicy.CONTINUE

    def __init__(
        self,
        service: CatalogService,
        *,
        set_ids: tuple[str, ...],
        clock: Callable[[], datetime] = _utc_now,
    ) -> None:
        if not set_ids:
            raise ValueError("a market fetch needs at least one set")
        self._service, self._set_ids, self._clock = service, set_ids, clock
        self.counts = MarketCounts()

    def run(self, ctx: RunContext) -> RunResult:
        if ctx.client is None or ctx.uow is None:
            raise TypeError("the market adapter needs the run's client and unit of work")
        self._client, self._uow = ctx.client, cast(MarketUnitOfWork, ctx.uow)
        ctx.progress = self._result
        with self._uow.transaction() as repos:
            self._marks = DailyMarks(repos.unit_state.fingerprints(MARKET_SOURCE))
        self._marks.warn_future(self._today())
        for set_id in self._set_ids:
            self._set(ctx, set_id)
        return self._result()

    def _result(self) -> RunResult:
        counts = self.counts
        # Zero prices in a run that asked for cards is EMPTY_RESULT. What the guard skipped was
        # seen earlier today, so a resume with nothing left to ask for is not.
        seen = counts.priced_cards + counts.guarded_cards
        if counts.cards + counts.skipped_cards == 0:
            seen += counts.guarded_sets
        return RunResult(
            items_seen=seen,
            units_done=counts.cards + counts.skipped_cards,
            units_skipped=counts.guarded_sets + counts.guarded_cards,
            counts=asdict(counts),
        )

    def _today(self) -> date:
        return self._clock().astimezone(UTC).date()

    def _set(self, ctx: RunContext, set_id: str) -> None:
        unit, day = f"set:{set_id}", self._today()
        if self._marks.done(unit, day):
            self.counts.guarded_sets += 1
            return
        listed: tuple[TcgdexLanguage, list[str]] | None = None
        with ctx.unit(unit):
            ctx.check_stop()
            try:
                listed = self._cards_of(set_id)
            except CatalogImportError as error:
                if error.category in _ANSWERED:  # the same answer all day
                    self._mark(unit, self._asked_on())
                raise
        if listed is None:
            return
        language, card_ids = listed
        for card_id in card_ids:
            if self._marks.done(f"card:{card_id}", self._today()):
                self.counts.guarded_cards += 1
                continue
            with ctx.unit(f"card:{card_id}"):
                ctx.check_stop()
                self._card(set_id, language, card_id)
        # Reached only when the source has answered for every card. A run that crossed midnight
        # completes the day it started in; the new day still asks for that day's cards.
        self._mark(unit, day)

    def _asked_on(self) -> date:
        """The fetch day of the answer just received: when its request went out, after any
        retry or wait, which may have crossed midnight."""
        sent = self._client.last_sent_at
        return self._today() if sent is None else sent.astimezone(UTC).date()

    def _mark(self, unit: str, day: date) -> None:
        with self._uow.transaction() as repos:
            repos.unit_state.record(MARKET_SOURCE, unit, day.isoformat(), self._clock())
        self._marks.add(unit, day)

    def _get(self, path: str) -> bytes | None:
        try:
            return self._client.get(path)
        except SourceRequestError as error:
            if error.status == NOT_FOUND:
                return None
            raise CatalogImportError(error.category, str(error)) from error

    def _cards_of(self, set_id: str) -> tuple[TcgdexLanguage, list[str]]:
        """The first catalog language that lists the set with cards: prices are the same
        in every language, so each card is read once."""
        for language in LANGUAGES:
            body = self._get(f"/{language}/sets/{id_path_segment(set_id)}")
            if body is None:
                continue
            try:
                detail = parse_set(body, allow_empty=True)
            except InvalidPayload as error:
                raise CatalogImportError(ErrorCategory.INVALID_PAYLOAD, str(error)) from error
            if detail.id != set_id:
                raise CatalogImportError(
                    ErrorCategory.INVALID_PAYLOAD, f"asked for set {set_id!r}, got {detail.id!r}"
                )
            if detail.cards:
                return language, [summary.id for summary in detail.cards]
        raise CatalogImportError(
            ErrorCategory.EMPTY_RESULT, f"set {set_id!r} not found or has no cards", set_id=set_id
        )

    def _card(self, set_id: str, language: TcgdexLanguage, card_id: str) -> None:
        unit = f"card:{card_id}"
        try:
            body = self._get(f"/{language}/cards/{id_path_segment(card_id)}")
        except CatalogImportError as error:
            if error.category in _ANSWERED:  # e.g. a body above the size limit
                self._mark(unit, self._asked_on())
            raise  # else no answer came: a resume may ask again
        day = self._asked_on()
        if body is None:
            self._mark(unit, day)
            log.warning(
                "market.card.not_found", extra={"source": MARKET_SOURCE, "card_id": card_id}
            )
            self.counts.skipped_cards += 1
            return
        try:
            self._process(set_id, body, unit, day)
        except Exception:
            # The card's own transaction has rolled back. Asking again today would get the same
            # answer, so it is marked even if the run ends here. If the mark cannot be written,
            # that storage error ends the run: at most one card per attempt is asked for twice.
            self._mark(unit, day)
            raise
        self._marks.add(unit, day)

    def _process(self, set_id: str, body: bytes, unit: str, day: date) -> None:
        """Validate one answer and store its prices and its mark, in one transaction."""
        try:
            card, prices = parse_card(body), parse_card_prices(body)
        except (InvalidPayload, EmptyResult) as error:
            raise CatalogImportError(
                ErrorCategory.INVALID_PAYLOAD, str(error), set_id=set_id
            ) from error
        if card.set.id != set_id:
            raise CatalogImportError(
                ErrorCategory.INVALID_PAYLOAD,
                f"card {card.id!r} belongs to set {card.set.id!r}, not {set_id!r}",
                set_id=set_id,
            )
        fetched_at = self._clock()
        if not prices:
            self._mark(unit, day)
            self.counts.cards += 1
            self.counts.unpriced_cards += 1
            return
        if prices[0].observed_at > fetched_at + MAX_CLOCK_AHEAD:  # one timestamp per card
            raise CatalogImportError(
                ErrorCategory.INVALID_PAYLOAD,
                f"card {card.id!r}: prices dated {prices[0].observed_at.isoformat()}, after "
                f"their fetch at {fetched_at.isoformat()}",
                set_id=set_id,
            )
        printings = sorted({price.printing for price in prices})
        changes = _CardChanges(Tally(), [])
        try:
            with self._uow.transaction() as repos:
                for printing in printings:
                    group = [price for price in prices if price.printing == printing]
                    self._apply(repos, changes, card, set_id, printing, group, fetched_at)
                repos.unit_state.record(MARKET_SOURCE, unit, day.isoformat(), fetched_at)
        # Caught outside the transaction, so the whole card is already rolled back.
        except SeriesMismatchError as error:  # ADR-0010 §8.4
            raise CatalogImportError(
                ErrorCategory.SCHEMA_CHANGED, f"card {card.id!r}: {error}", set_id=set_id
            ) from error
        except NotASingleError as error:  # a wrong catalog mapping, not a reason to stop
            raise CatalogImportError(
                ErrorCategory.INVALID_PAYLOAD, f"card {card.id!r}: {error}", set_id=set_id
            ) from error
        tally, counts = changes.tally, self.counts
        counts.cards += 1
        counts.priced_cards += 1
        counts.prices += len(prices)
        for name, amount in tally.items():
            setattr(counts, name, getattr(counts, name) + amount)
        catalog_counter("products_processed_total").inc(len(printings), source=MARKET_SOURCE)
        if tally[StoreOutcome.STORED]:
            catalog_counter("observations_created_total").inc(
                tally[StoreOutcome.STORED], source=MARKET_SOURCE
            )
        if tally["flagged"]:
            catalog_counter("anomalies_flagged_total").inc(tally["flagged"], source=MARKET_SOURCE)
        for event, extra in changes.warnings:
            log.warning(event, extra=extra)

    def _apply(
        self,
        repos: MarketRepositories,
        changes: _CardChanges,
        card: Card,
        set_id: str,
        printing: Printing,
        prices: list[MarketPrice],
        fetched_at: datetime,
    ) -> None:
        """Resolve one printing and store its prices, noting the outcome in `changes`."""
        external_id = f"card:{card.id}:{printing}"
        latest = repos.candidates.find_latest(MARKET_SOURCE, external_id)
        if latest is not None and latest.status is CandidateStatus.REJECTED:
            # A person's decision stands (ADR-0004 step 4): no link, no observation.
            self._service.queue_candidate(
                repos,
                source=MARKET_SOURCE,
                external_id=external_id,
                reason=latest.reason,
                ingestion_record=latest.record,
            )
            changes.tally["rejected"] += 1
            return
        flag = resolve_flag(card, printing)
        products = [] if isinstance(flag, CandidateReason) else self._products(repos, card, flag)
        if products:
            # One candidate links one product (ADR-0003): the first language's. Linked before
            # storing, so a day the candidate already holds is not stored twice (ADR-0008 §5).
            self._service.link_open_candidate(
                repos, source=MARKET_SOURCE, external_id=external_id, product_id=products[0]
            )
            keys = {price: _key(price) for price in prices}
            anchors = repos.observations.anchors(products, keys.values(), record=external_id)
            changes.tally["linked"] += 1
            if anchors.mismatched:
                changes.tally["sibling_mismatches"] += 1
            _store(
                repos,
                changes,
                [
                    _observation(price, fetched_at, product_id=anchors.by_key[key])
                    for price, key in keys.items()
                ],
            )
            return
        reason = flag if isinstance(flag, CandidateReason) else self._why_unmatched(repos, set_id)
        # No OPEN candidate yet: this run creates one, so the warning comes once.
        if latest is None or latest.status is CandidateStatus.LINKED:
            linked = None if latest is None else latest.linked_product_id
            self._note_if_unlinked(repos, changes, card, printing, prices, reason, linked)
        record: dict[str, Any] = {
            "card_id": card.id,
            "set_id": set_id,
            "local_id": card.localId,
            "printing": printing,
            "variants": card.variants,
            "id_product": prices[0].id_product,
        }
        result = self._service.queue_candidate(
            repos,
            source=MARKET_SOURCE,
            external_id=external_id,
            reason=reason,
            ingestion_record=record,
        )
        changes.tally["candidates"] += 1
        _store(
            repos,
            changes,
            [_observation(price, fetched_at, candidate_id=result.candidate_id) for price in prices],
        )

    def _note_if_unlinked(
        self,
        repos: MarketRepositories,
        changes: _CardChanges,
        card: Card,
        printing: Printing,
        prices: list[MarketPrice],
        reason: CandidateReason,
        linked_product: int | None,
    ) -> None:
        """Warn when an unresolved printing has prices on a product (Owner, 2026-12-18).

        The product is the one its last candidate was linked to, or one the catalog maps
        for a flag this printing can have. A printing linked without a candidate whose
        mapping is gone as well leaves no trace to find, so it is not reported."""
        products = [] if linked_product is None else [linked_product]
        for flag in FLAGS_OF[printing]:
            products += self._products(repos, card, flag)
        day = prices[0].observed_at.date()
        for product in dict.fromkeys(products):
            owner = SeriesOwner(product_id=product)
            if any(repos.observations.history(owner, _key(p), date.min, day) for p in prices):
                note: dict[str, object] = {
                    "source": MARKET_SOURCE,
                    "record": f"card:{card.id}:{printing}",
                    "reason": reason,
                    "product_id": product,
                }
                changes.warnings.append(("market.printing.unlinked", note))
                return

    @staticmethod
    def _products(repos: CatalogRepositories, card: Card, flag: str) -> list[int]:
        """Every language's canonical product of this printing, through the catalog's mapping."""
        found = []
        for language in LANGUAGES:
            mapping = repos.mappings.find(CATALOG_SOURCE, f"card:{card.id}:{language}:{flag}")
            if mapping is not None and mapping.entity_type is EntityType.PRODUCT:
                found.append(mapping.canonical_id)
        return found

    @staticmethod
    def _why_unmatched(repos: CatalogRepositories, set_id: str) -> CandidateReason:
        known = any(
            repos.mappings.find(CATALOG_SOURCE, set_external_id(set_id, language)) is not None
            for language in LANGUAGES
        )
        return CandidateReason.NO_MATCH if known else CandidateReason.SET_NOT_FOUND


def _key(price: MarketPrice) -> SeriesKey:
    return SeriesKey(MARKET_SOURCE, price.price_type, price.window_days)


def _store(
    repos: MarketRepositories, changes: _CardChanges, observations: list[MarketObservation]
) -> None:
    """Check and store each price: the only place that writes one, for products and
    candidates alike. A verdict is counted only if its price was stored, so a rerun does
    not count it again."""
    for observation in observations:
        day = observation.observed_at.date()
        owner = SeriesOwner(
            product_id=observation.product_id, candidate_id=observation.candidate_id
        )
        key = SeriesKey(observation.source, observation.price_type, observation.window_days)
        history = repos.observations.history(
            owner, key, day - timedelta(days=LOOKBACK_DAYS), day - timedelta(days=1)
        )
        money = Money(observation.amount, observation.currency)
        verdict = check_anomaly(money, day, history)
        outcome = repos.observations.append(observation, verdict)
        changes.tally[outcome] += 1
        if outcome is not StoreOutcome.STORED:
            continue
        if verdict.reason is not None:
            changes.tally["flagged"] += 1
        elif verdict.lasting_move:
            changes.tally["lasting_moves"] += 1
            # The rule cannot tell a real move from a source error that lasts (ADR-0008 §7).
            note: dict[str, object] = {
                "source": key.source,
                "product_id": owner.product_id,
                "candidate_id": owner.candidate_id,
                "price_type": key.price_type,
                "window_days": key.window_days,
                "day": day.isoformat(),
                "amount_minor": money.to_minor_units(),
                "reference_minor": verdict.reference_minor,
            }
            changes.warnings.append(("observation.lasting_move", note))


def _observation(
    price: MarketPrice,
    fetched_at: datetime,
    *,
    product_id: int | None = None,
    candidate_id: int | None = None,
) -> MarketObservation:
    return MarketObservation(
        source=MARKET_SOURCE,
        product_id=product_id,
        candidate_id=candidate_id,
        price_type=price.price_type,
        window_days=price.window_days,
        amount=price.amount,
        currency=price.currency,
        vat=price.vat,
        observed_at=price.observed_at,
        fetched_at=fetched_at.astimezone(UTC),
        language_agnostic=True,
    )
